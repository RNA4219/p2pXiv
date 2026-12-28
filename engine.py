"""Web と MCP の共通操作。SQLite は目録、ファイルの交換は libtorrent が担う。"""
from __future__ import annotations

import ipaddress
import json
import os
import shutil
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import libtorrent as lt

from catalog_store import CatalogStore
from catalog_service import CatalogService
from metainfo import (MAX_META, archive_digest, audit_web_seeds, check_files, create_pdf, identifier, read_magnet,
                      read_torrent, sha256, trackers)

FLAGS = lt.torrent_flags
LOW_SPACE = "保存先の空き容量が不足しています。他の受信を一時停止するか、空き容量を増やしてください。"
NO_SPACE_INFO = "保存先の空き容量を確認できません。"
ARCHIVE_ERRORS = {
    "missing": "保存したZIPが見つかりません。",
    "mismatch": "ZIPのSHA-256が一致しません。配布を停止しました。",
    "unreadable": "ZIPを読み取れません。保存先を確認してください。",
}


def _check_archive(path, expected, size):
    """ZIPを展開せず、照合中にファイルが変わった場合も成功扱いしない。"""
    try:
        before = path.lstat()
        if path.is_symlink() or not path.is_file():
            return "unreadable"
        if before.st_size != size or sha256(path) != expected:
            return "mismatch"
        after = path.lstat()
        if not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns or after.st_size != size:
            return "unreadable"
        return "verified"
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "unreadable"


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
        # 端末内では情報取得後の再開を、明示ピアへの再接続周期に合わせる。
        settings.update(outgoing_interfaces=bind, dht_bootstrap_nodes="", min_reconnect_time=5)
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
        self.db.execute("""CREATE TABLE IF NOT EXISTS archive_checks (
            id TEXT PRIMARY KEY, saved_at TEXT, checked_at TEXT NOT NULL, result TEXT NOT NULL)""")
        self.archives = {}
        self.archive_jobs = {}
        self.archive_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="p2pxiv-zip")
        self.session = make_session(port, public)
        self.handles = {}
        self.files = {}
        self.links = {}
        self.next_connect = {}
        # 情報だけを取得する間は DB の active を 0 のままにし、再起動でも本体を受信しない。
        self.metadata_requests = set()
        self.pending_payload = set()
        self.catalog_reserved = 0
        self._catalog_revision = 0
        self._catalog_indexed = -1
        self.catalog_store = CatalogStore(self.root / "catalog.sqlite3")
        self.stopping = threading.Event()
        for row in self.db.execute("SELECT * FROM papers"):
            self._restore(row)
        for key, archive in self.archives.items():
            if self._row(key)["verified"] or archive["checked_at"]:
                self._queue_archive(key)
        self._guard_space()
        for row in self.db.execute("SELECT id FROM papers WHERE active=1 AND error=''"):
            if row["id"] not in self.archive_jobs:
                self.handles[row["id"]].resume()
        self.catalogs = CatalogService(self)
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
        expected = ""
        params = lt.add_torrent_params()
        if row["torrent"]:
            ti, files, meta = read_torrent(row["torrent"])
            # 元の .torrent は保存したまま、セッションに渡す Web Seed を毎回選び直す。
            ti.set_web_seeds([])
            if row["uri"] is None:
                seeds = audit_web_seeds(row["torrent"], ti)
                expected = archive_digest(seeds, ti.name())
                if self.public:
                    params.url_seeds = seeds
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
        if expected:
            check = self.db.execute("SELECT * FROM archive_checks WHERE id=?", (key,)).fetchone()
            self.archives[key] = dict(expected=expected, saved_at=check["saved_at"] if check else None,
                                      checked_at=check["checked_at"] if check else None,
                                      result=check["result"] if check else "pending")

    def _queue_archive(self, key):
        if key in self.archive_jobs:
            return
        archive = self.archives[key]
        file = self.files[key][0]
        self.handles[key].pause()
        archive["result"] = "checking"
        self.archive_jobs[key] = self.archive_pool.submit(
            self._read_archive, key, file["name"], archive["expected"], file["size"])

    def _read_archive(self, key, name, expected, size):
        try:
            path = self._path(key, name)
        except (OSError, ValueError, RuntimeError):
            return "unreadable"
        return _check_archive(path, expected, size)

    def _finish_archives(self):
        for key, job in list(self.archive_jobs.items()):
            if not job.done():
                continue
            result = "unreadable" if job.exception() else job.result()
            archive = self.archives[key]
            now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            ok = result == "verified"
            saved = archive["saved_at"] or (now if ok else None)
            # 照合記録と配布可否を同じトランザクションで確定する。
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                self.db.execute("INSERT OR REPLACE INTO archive_checks VALUES (?,?,?,?)",
                                (key, saved, now, result))
                if ok:
                    self.db.execute("UPDATE papers SET verified=1,digest=?,error='' WHERE id=?",
                                    (archive["expected"], key))
                else:
                    self.db.execute("UPDATE papers SET verified=0,active=0,digest='',error=? WHERE id=?",
                                    (ARCHIVE_ERRORS[result], key))
            archive.update(result=result, saved_at=saved, checked_at=now)
            self._catalog_revision += 1
            del self.archive_jobs[key]
            if ok and self._row(key)["active"]:
                self.handles[key].resume()

    def recheck_archive(self, key):
        with self.lock:
            row = self._row(key)
            archive = self.archives.get(key)
            if not archive or (not row["verified"] and not archive["checked_at"]):
                raise ValueError("転送状態が変わりました。一覧を更新してください。")
            self._queue_archive(key)
            return self.get(key)

    def _free_bytes(self):
        try:
            return shutil.disk_usage(self.root / "objects").free
        except OSError:
            return None

    def _remaining(self, key, status):
        if not self.files[key]:
            return None
        if status.is_seeding:
            return 0
        return max(0, sum(f["size"] for f in self.files[key]) - status.total_wanted_done)

    def _downloads(self, states=None):
        # 呼び出し元で lock を保持。ファイル情報未取得のマグネットは確定時に再判定する。
        rows = self.db.execute("SELECT id FROM papers WHERE active=1 AND verified=0 ORDER BY created DESC, id")
        result = {}
        for (key,) in rows:
            status = states[key] if states is not None else self.handles[key].status()
            result[key] = self._remaining(key, status)
        return result

    def _ensure_space(self, required, key=None):
        if not required:
            return
        free = self._free_bytes()
        if free is None:
            raise ValueError(NO_SPACE_INFO)
        reserved = sum(size or 0 for other, size in self._downloads().items() if other != key)
        if required + reserved + self.catalog_reserved > free:
            raise ValueError(LOW_SPACE)

    def _guard_space(self):
        downloads = self._downloads()
        needed = sum(size or 0 for size in downloads.values())
        if not needed:
            return
        free = self._free_bytes()
        # 他のアプリなどで空きが減ったときも、収まるまで新しい受信から停止する。
        for key, size in downloads.items():
            if not size or (free is not None and needed + self.catalog_reserved <= free):
                continue
            self.handles[key].pause()
            self.db.execute("UPDATE papers SET active=0,error=? WHERE id=?",
                            (NO_SPACE_INFO if free is None else LOW_SPACE, key))
            needed -= size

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
        if start:
            self.handles[key].resume()
        self._catalog_revision += 1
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
                self._ensure_space(files[0]["size"])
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
        files = []
        if isinstance(source, bytes):
            ti, files, meta = read_torrent(source)
            key, raw, uri = identifier(ti.info_hashes()), source, None
        else:
            params, meta = read_magnet(source)
            key, raw, uri = identifier(params.info_hashes), None, source
        with self.lock:
            if key in self.handles:
                raise ValueError("同じTorrentがすでに登録されています。")
            if raw and start:
                self._ensure_space(sum(f["size"] for f in files))
            return self._register(key, meta, raw, uri, start)

    def request_metadata(self, key):
        with self.lock:
            row = self._row(key)
            if row["torrent"] or row["active"]:
                raise ValueError("転送状態が変わりました。一覧を更新してください。")
            self.db.execute("UPDATE papers SET error='' WHERE id=?", (key,))
            self.metadata_requests.add(key)
            self.next_connect.pop(key, None)
            self.handles[key].resume()
            return self.get(key)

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
        self._catalog_revision += 1
        # 本体の受信を許可する前に、Web での再確認と空き容量の判定を済ませる。
        self.pending_payload.add(key)
        if key in self.metadata_requests:
            self.metadata_requests.discard(key)
            handle.pause()
            return
        self._ensure_space(sum(f["size"] for f in files), key)
        self._allow_payload(key, handle)

    def _allow_payload(self, key, handle):
        if key in self.pending_payload:
            handle.prioritize_files([4] * handle.torrent_file().num_files())
            handle.unset_flags(FLAGS.default_dont_download | FLAGS.upload_mode)
            self.pending_payload.discard(key)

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
            if key in self.archives:
                self._queue_archive(key)
                return
            pdf = self._pdf_file(key)
            digest = sha256(self._path(key, pdf["name"])) if pdf else ""
            self.db.execute("UPDATE papers SET verified=1,digest=? WHERE id=?", (digest, key))
            self._catalog_revision += 1

    def _watch(self):
        next_space_check = 0
        while not self.stopping.wait(0.35):
            with self.lock:
                self.session.pop_alerts()
                self._finish_archives()
                if time.monotonic() >= next_space_check:
                    self._guard_space()
                    next_space_check = time.monotonic() + 5
                rows = self.db.execute(
                    "SELECT id, active, verified, torrent IS NOT NULL AS torrent FROM papers "
                    "WHERE active=1 OR (torrent IS NULL AND ?)", (bool(self.metadata_requests),)
                ).fetchall()
                for row in rows:
                    key = row["id"]
                    if key in self.archive_jobs:
                        continue
                    if not row["active"] and key not in self.metadata_requests:
                        continue
                    handle = self.handles[key]
                    try:
                        self._tick(key, handle, row)
                    except Exception as exc:
                        handle.pause()
                        self.metadata_requests.discard(key)
                        message = str(exc) if isinstance(exc, ValueError) else "転送処理に失敗しました。"
                        self.db.execute("UPDATE papers SET active=0,error=? WHERE id=?", (message, key))

    def _view(self, row):
        key = row["id"]
        stat = self.handles[key].status()
        if key in self.archive_jobs:
            state = "checking"
        elif row["error"]:
            state = "error"
        elif key in self.metadata_requests:
            state = "metadata"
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
                    progress=1.0 if row["verified"] else stat.progress if self.files[key] and key not in self.pending_payload else 0.0,
                    remaining=0 if row["verified"] else self._remaining(key, stat),
                    metadata_only=key in self.metadata_requests,
                    size=sum(f["size"] for f in self.files[key]), peers=stat.num_peers,
                    down=stat.download_payload_rate, up=stat.upload_payload_rate,
                    archive=dict(self.archives[key]) if key in self.archives else None,
                    sha256="" if key in self.archive_jobs else row["digest"], magnet=self.links[key], has_pdf=available,
                    has_torrent=bool(row["torrent"]), error=row["error"],
                    sample=bool(row["sample"]), files=self.files[key])

    def get(self, id):
        with self.lock:
            return self._view(self._row(id))

    def index_local(self):
        """書誌が変わった場合にだけ検索用の投影を更新する。Torrent 本体は読まない。"""
        with self.lock:
            if self._catalog_revision == self._catalog_indexed:
                return
            rows = self.db.execute("SELECT id,meta,digest FROM papers")
            self.catalog_store.replace_local(
                dict(json.loads(meta), id=key, sha256=digest if key not in self.archive_jobs else "",
                     size=sum(f["size"] for f in self.files[key]))
                for key, meta, digest in rows
            )
            self._catalog_indexed = self._catalog_revision

    def search(self, q=""):
        with self.lock:
            if not q.strip():
                return [self._view(r) for r in self.db.execute("SELECT * FROM papers ORDER BY created DESC")]
            self.index_local()
            matches = self.catalog_store.search_local_ids(q)
            rows = []
            for start in range(0, len(matches), 500):
                page = matches[start:start + 500]
                marks = ",".join("?" for _ in page)
                rows.extend(self.db.execute(f"SELECT * FROM papers WHERE id IN ({marks})", page))
            return [self._view(r) for r in sorted(rows, key=lambda r: r["created"], reverse=True)]

    def status(self):
        with self.lock:
            states = {key: h.status() for key, h in self.handles.items()}
            downloads = self._downloads(states)
            free = self._free_bytes()
            reserved = self.catalog_reserved + sum(size or 0 for size in downloads.values())
            storage = dict(free=free, reserved=reserved, available=None if free is None else max(0, free - reserved),
                           unknown=len(self.metadata_requests) + sum(size is None for size in downloads.values()))
            return dict(network="public" if self.public else "local", port=self.session.listen_port(),
                        storage=storage, peers=sum(s.num_peers for s in states.values()),
                        down=sum(s.download_payload_rate for s in states.values()),
                        up=sum(s.upload_payload_rate for s in states.values()))

    def action(self, id, action):
        if action not in ("start", "pause"):
            raise ValueError("開始または一時停止を選択してください。")
        with self.lock:
            row = self._row(id)
            handle = self.handles[id]
            if action == "start":
                if id in self.metadata_requests or id in self.archive_jobs:
                    raise ValueError("転送状態が変わりました。一覧を更新してください。")
                if id in self.archives and self.archives[id]["result"] in ARCHIVE_ERRORS:
                    raise ValueError(ARCHIVE_ERRORS[self.archives[id]["result"]])
                if not row["verified"]:
                    self._ensure_space(self._remaining(id, handle.status()), id)
                self._allow_payload(id, handle)
                if id in self.archives and row["verified"]:
                    self._queue_archive(id)
                else:
                    handle.resume()
                self.next_connect.pop(id, None)
            else:
                self.metadata_requests.discard(id)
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
                self._catalog_revision += 1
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
        self.catalogs.close()
        self.worker.join()
        self.archive_pool.shutdown(wait=True, cancel_futures=True)
        with self.lock:
            self.session.pause()
            self.handles.clear()
            self.session = None
            self.catalog_store.close()
            self.db.close()
