"""Web と MCP の共通操作。SQLite は目録、ファイルの交換は libtorrent が担う。"""
from __future__ import annotations

import ipaddress
import json
import os
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import libtorrent as lt

from metainfo import (MAX_META, audit_web_seeds, check_files, create_pdf, identifier, read_magnet,
                      read_torrent, sha256, trackers)

FLAGS = lt.torrent_flags


def make_session(port, public):
    bind = "0.0.0.0" if public else "127.0.0.1"
    settings = {
        "listen_interfaces": f"{bind}:{port}", "listen_system_port_fallback": False,
        "max_retry_port_bind": 0, "enable_dht": public, "enable_lsd": False,
        "enable_upnp": False, "enable_natpmp": False, "ssrf_mitigation": True,
        "enable_incoming_utp": public, "enable_outgoing_utp": public,
        "allow_multiple_connections_per_ip": not public,
        "max_metadata_size": MAX_META, "connections_limit": 100,
        "user_agent": "p2pXiv/0.1",
    }
    if not public:
        settings.update(outgoing_interfaces=bind, dht_bootstrap_nodes="")
    session = lt.session(settings)
    rules = lt.ip_filter()
    if not public:
        rules.add_rule("0.0.0.0", "255.255.255.255", 1)
        rules.add_rule("::", "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff", 1)
        rules.add_rule(bind, bind, 0)
    else:
        for cidr in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
                     "169.254.0.0/16", "0.0.0.0/8", "::1/128", "fe80::/10", "fc00::/7"):
            network = ipaddress.ip_network(cidr)
            rules.add_rule(str(network.network_address), str(network.broadcast_address), 1)
    session.set_ip_filter(rules)
    return session


def clean_magnet(hashes, name):
    xt = []
    if hashes.has_v1():
        xt.append("xt=urn:btih:" + str(hashes.v1))
    if hashes.has_v2():
        xt.append("xt=urn:btmh:1220" + str(hashes.v2))
    return "magnet:?" + "&".join(xt) + "&dn=" + quote(name, safe="")


class Node:
    def __init__(self, root: Path, port=0, public=False, peers=()):
        self.root = Path(root).resolve()
        for d in ("", "inbox", "outbox", "objects"):
            (self.root / d).mkdir(mode=0o700, parents=True, exist_ok=True)
        self.public = public
        self.peers = tuple(peers)
        for host, number in self.peers:
            if not 0 < number < 65536 or (not public and host != "127.0.0.1"):
                raise ValueError("ローカルモードでは同じ端末のピアを指定してください。")
            ipaddress.ip_address(host)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.root / "library.sqlite3", check_same_thread=False,
                                  isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("""CREATE TABLE IF NOT EXISTS papers (
            id TEXT PRIMARY KEY, meta TEXT NOT NULL, created TEXT NOT NULL,
            torrent BLOB, uri TEXT, active INTEGER NOT NULL,
            sample INTEGER NOT NULL, digest TEXT NOT NULL DEFAULT '',
            verified INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '')""")
        self.session = make_session(port, public)
        self.handles = {}
        self.files = {}
        self.links = {}
        self.next_connect = {}
        self.stopping = threading.Event()
        for row in self.db.execute("SELECT * FROM papers"):
            self._restore(row)
        self.worker = threading.Thread(target=self._watch, daemon=True, name="p2pxiv-torrent")
        self.worker.start()

    def _row(self, key):
        row = self.db.execute("SELECT * FROM papers WHERE id=?", (key,)).fetchone()
        if row is None:
            raise KeyError("論文が見つかりません。")
        return row

    def _directory(self, key):
        directory = self.root / "objects" / key
        if directory.resolve() != directory:
            raise ValueError("保存先を確認できません。")
        return directory

    def _path(self, key, name):
        directory = self._directory(key)
        p = directory / name
        if not p.resolve().is_relative_to(directory) or p.is_symlink():
            raise ValueError("ファイルが保存領域の外にあります。")
        return p

    def _restore(self, row):
        key = row["id"]
        params = lt.add_torrent_params()
        if row["torrent"]:
            ti, files, meta = read_torrent(row["torrent"])
            # 元の .torrent は保存したまま、セッションに渡す Web Seed を毎回選び直す。
            ti.set_web_seeds([])
            if self.public and row["uri"] is None:
                params.url_seeds = audit_web_seeds(row["torrent"], ti)
            params.ti = ti
            hashes = ti.info_hashes()
            if key not in (str(hashes.v1), str(hashes.v2)):
                raise ValueError("Torrentの識別子が一致しません。")
            self.files[key] = files
            name = ti.name()
            if self.public:
                params.trackers = trackers(t.url for t in ti.trackers())
        else:
            parsed, meta = read_magnet(row["uri"])
            hashes = params.info_hashes = parsed.info_hashes
            name = params.name = meta["title"]
            self.files[key] = []
            if self.public:
                params.trackers = trackers(parsed.trackers)
        self.links[key] = clean_magnet(hashes, name)
        self._directory(key).mkdir(exist_ok=True)
        params.save_path = str(self._directory(key))
        # 明示設定した配布先だけを使い、magnet の ws や任意ピアも引き継がない。
        params.flags = ((params.flags | FLAGS.override_web_seeds | FLAGS.override_trackers
                         | FLAGS.disable_lsd | FLAGS.paused) & ~FLAGS.auto_managed)
        if not self.public:
            params.flags |= FLAGS.disable_dht | FLAGS.disable_pex
        if not row["torrent"]:
            params.flags |= FLAGS.upload_mode | FLAGS.default_dont_download
        try:
            handle = self.session.add_torrent(params)
        except Exception:
            raise ValueError("Torrentを読み込めません。登録済みか確認してください。") from None
        self.handles[key] = handle
        if row["active"] and not row["error"]:
            handle.resume()

    def _register(self, key, meta, raw, uri, start, sample=False, digest=""):
        created = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        self.db.execute("""INSERT INTO papers
            (id,meta,created,torrent,uri,active,sample,digest,verified)
            VALUES(?,?,?,?,?,?,?,?,?)""", (key, json.dumps(meta, ensure_ascii=False), created,
                                           raw, uri, int(start), int(sample), digest, int(bool(digest))))
        try:
            self._restore(self._row(key))
        except Exception:
            self.db.execute("DELETE FROM papers WHERE id=?", (key,))
            raise
        return self.get(key)

    def publish(self, path, meta, start=False, *, sample=False):
        path = Path(path)
        raw, digest = create_pdf(path, meta)
        ti, files, normalized = read_torrent(raw)
        key = identifier(ti.info_hashes())
        with self.lock:
            if key in self.handles:
                raise ValueError("同じTorrentがすでに登録されています。")
            target = self._path(key, files[0]["name"])
            target.parent.mkdir(exist_ok=True)
            if target.exists():
                if sha256(target) != digest:
                    raise ValueError("保存済みのデータと一致しません。")
            else:
                temp = target.with_name(".importing")
                try:
                    with temp.open("xb") as dst, path.open("rb") as src:
                        shutil.copyfileobj(src, dst)
                    if sha256(temp) != digest:
                        raise ValueError("読み込み中にPDFが変更されました。")
                    os.replace(temp, target)
                finally:
                    temp.unlink(missing_ok=True)
            return self._register(key, normalized, raw, None, start, sample, digest)

    def add(self, source, start=False):
        if isinstance(source, bytes):
            ti, _, meta = read_torrent(source)
            key, raw, uri = identifier(ti.info_hashes()), source, None
        else:
            params, meta = read_magnet(source)
            key, raw, uri = identifier(params.info_hashes), None, source
        with self.lock:
            if key in self.handles:
                raise ValueError("同じTorrentがすでに登録されています。")
            return self._register(key, meta, raw, uri, start)

    def _accept_metadata(self, key, handle):
        ti = handle.torrent_file()
        if not ti:
            return
        files = check_files(ti)
        # magnet は info だけを送る。任意の書誌情報は要求しない。
        raw = lt.bencode(lt.create_torrent(ti).generate())
        rebuilt, _, meta = read_torrent(raw)
        hashes = rebuilt.info_hashes()
        if key not in (str(hashes.v1), str(hashes.v2)):
            raise ValueError("受信したメタデータの識別子が一致しません。")
        self.db.execute("UPDATE papers SET torrent=?,meta=? WHERE id=?",
                        (raw, json.dumps(meta, ensure_ascii=False), key))
        self.files[key] = files
        self.links[key] = clean_magnet(hashes, ti.name())
        handle.prioritize_files([4] * ti.num_files())
        handle.unset_flags(FLAGS.default_dont_download | FLAGS.upload_mode)

    def _pdf_file(self, key):
        return next((f for f in self.files[key] if f["name"].lower().endswith(".pdf")), None)

    def _tick(self, key, handle, row):
        stat = handle.status()
        if stat.errc.value():
            raise ValueError("転送に失敗しました。保存先と空き容量を確認してください。")
        if not row["torrent"] and stat.has_metadata:
            self._accept_metadata(key, handle)
            return
        if not stat.is_seeding and self.peers and time.monotonic() >= self.next_connect.get(key, 0):
            for address in self.peers:
                handle.connect_peer(address)
            self.next_connect[key] = time.monotonic() + 5
        if stat.is_seeding and not row["verified"] and self.files[key]:
            pdf = self._pdf_file(key)
            digest = sha256(self._path(key, pdf["name"])) if pdf else ""
            self.db.execute("UPDATE papers SET verified=1,digest=? WHERE id=?", (digest, key))

    def _watch(self):
        while not self.stopping.wait(0.35):
            with self.lock:
                self.session.pop_alerts()
                rows = self.db.execute("SELECT id, verified, torrent IS NOT NULL AS torrent FROM papers WHERE active=1").fetchall()
                for row in rows:
                    key = row["id"]
                    handle = self.handles[key]
                    try:
                        self._tick(key, handle, row)
                    except Exception as exc:
                        handle.pause()
                        message = str(exc) if isinstance(exc, ValueError) else "転送処理に失敗しました。"
                        self.db.execute("UPDATE papers SET active=0,error=? WHERE id=?", (message, key))

    def _view(self, row):
        key = row["id"]
        stat = self.handles[key].status()
        if row["error"]:
            state = "error"
        elif not row["active"]:
            state = "paused"
        elif not self.files[key]:
            state = "metadata"
        elif stat.is_seeding and row["verified"]:
            state = "seeding"
        elif stat.is_seeding or stat.state in (lt.torrent_status.checking_files,
                                                lt.torrent_status.checking_resume_data):
            state = "checking"
        else:
            state = "downloading"
        pdf = self._pdf_file(key)
        available = False
        if pdf and row["verified"]:
            p = self._path(key, pdf["name"])
            available = p.is_file() and p.stat().st_size == pdf["size"]
        return dict(json.loads(row["meta"]), id=key, created=row["created"], status=state,
                    progress=1.0 if row["verified"] else stat.progress if self.files[key] else 0.0,
                    size=sum(f["size"] for f in self.files[key]), peers=stat.num_peers,
                    down=stat.download_payload_rate, up=stat.upload_payload_rate,
                    sha256=row["digest"], magnet=self.links[key], has_pdf=available,
                    has_torrent=bool(row["torrent"]), error=row["error"],
                    sample=bool(row["sample"]), files=self.files[key])

    def get(self, id):
        with self.lock:
            return self._view(self._row(id))

    def search(self, q=""):
        with self.lock:
            term = q.casefold().strip()
            return [self._view(r) for r in self.db.execute("SELECT * FROM papers ORDER BY created DESC")
                    if not term or term in r["id"] or any(term in v.casefold()
                       for v in json.loads(r["meta"]).values())]

    def status(self):
        with self.lock:
            states = [h.status() for h in self.handles.values()]
            return dict(network="public" if self.public else "local", port=self.session.listen_port(),
                        peers=sum(s.num_peers for s in states),
                        down=sum(s.download_payload_rate for s in states),
                        up=sum(s.upload_payload_rate for s in states))

    def action(self, id, action):
        if action not in ("start", "pause"):
            raise ValueError("開始または一時停止を選択してください。")
        with self.lock:
            self._row(id)
            handle = self.handles[id]
            if action == "start":
                handle.resume()
                self.next_connect.pop(id, None)
            else:
                handle.pause()
            self.db.execute("UPDATE papers SET active=?,error='' WHERE id=?", (int(action == "start"), id))
            return self.get(id)

    def pdf(self, id):
        with self.lock:
            paper = self.get(id)
            if not paper["has_pdf"]:
                raise ValueError("確認済みのPDFがありません。")
            path = self._path(id, self._pdf_file(id)["name"])
            with path.open("rb") as fp:
                if not fp.read(5) == b"%PDF-":
                    raise ValueError("ファイルの内容がPDFではありません。")
            if sha256(path) != paper["sha256"]:
                self.action(id, "pause")
                self.db.execute("UPDATE papers SET verified=0,digest='',error=? WHERE id=?",
                                ("PDFが変更されています。再確認してください。", id))
                self.handles[id].force_recheck()
                raise ValueError("保存済みのPDFと一致しません。")
            return path

    def torrent(self, id):
        with self.lock:
            raw = self._row(id)["torrent"]
            if not raw:
                raise ValueError("Torrentの情報を取得してから保存してください。")
            return bytes(raw)

    def close(self):
        if self.stopping.is_set():
            return
        self.stopping.set()
        self.worker.join()
        with self.lock:
            self.session.pause()
            self.handles.clear()
            self.session = None
            self.db.close()
