"""発行・購読の状態と定期実行。ネットワーク待ちの間は Node のロックを取らない。"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import stat
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from urllib.parse import quote

import catalog_transfer as transfer
from catalog_dht import (DHTClient, Pointer, REANNOUNCE_SECONDS, magnet, parse_magnet,
                         public_key, sign_pointer, verify_pointer)
from catalog_store import build_catalog

POLL_SECONDS = 1800
MAX_SUBSCRIPTIONS = 128


def publisher_id(value: str) -> str:
    value = value.strip()
    if value.startswith("magnet:"):
        value, salt = parse_magnet(value)
        if salt:
            raise ValueError("この目録では salt を省略した発行者リンクを指定してください。")
    magnet(value)  # 32 バイトの公開鍵に限定
    return value.lower()


def _secret(path, *, create):
    flags = getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        before = path.lstat()
    except FileNotFoundError:
        if not create:
            raise ValueError("発行鍵が見つかりません。バックアップから復元してください。") from None
        with os.fdopen(os.open(path, flags | os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
            f.write(secrets.token_bytes(32))
            before = os.fstat(f.fileno())
    if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("発行鍵には通常ファイルが必要です。")
    with os.fdopen(os.open(path, flags | os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)), "rb") as f:
        actual = os.fstat(f.fileno())
        if (not os.path.samestat(before, actual) or actual.st_nlink != 1
                or os.name == "posix" and (actual.st_mode & 0o077 or actual.st_uid != os.geteuid())):
            raise ValueError("発行鍵の所有者とアクセス権を確認してください。")
        seed = f.read(33)
    if len(seed) != 32:
        raise ValueError("発行鍵の形式が正しくありません。")
    return seed


@dataclass
class _Job:
    due: float
    state: str
    failures: int = 0
    error: str = ""
    pointer: Pointer | None = None

    def retry(self, message):
        self.state, self.error = "retry", message
        self.failures += 1
        self.due = time.monotonic() + min(POLL_SECONDS, 60 * 2 ** min(5, self.failures - 1))

    def success(self, state, delay):
        self.state, self.error, self.failures = state, "", 0
        self.due = time.monotonic() + delay


@dataclass
class _Replica:
    job: _Job
    seed: object = None
    announced_at: str | None = None

    def stop(self):
        handle, self.seed = self.seed, None
        if handle is not None:
            handle.__exit__(None, None, None)


class CatalogService:
    def __init__(self, node):
        self.node = node
        self.store = node.catalog_store
        self.dht = DHTClient(public=node.public)
        self.cv = threading.Condition()
        self.network = "public" if node.public else "local"
        self.starters = []
        self.jobs = {s["pubkey"]: self._new_job() for s in self.store.subscriptions()}
        self.db = sqlite3.connect(node.root / "catalog-publication.sqlite3", check_same_thread=False)
        self.db.execute("""CREATE TABLE IF NOT EXISTS publication(
            id INTEGER PRIMARY KEY CHECK (id=1), pointer TEXT NOT NULL, raw BLOB NOT NULL, active INTEGER NOT NULL)""")
        self.seed = self.pointer = self.announce = None
        self.has_relations = False
        self.restore_error = ""
        row = self.db.execute("SELECT pointer,raw,active FROM publication").fetchone()
        if row:
            pointer = Pointer(**json.loads(row[0]))
            self.pointer = verify_pointer(pointer, publisher=pointer.publisher)
            try:
                self.has_relations = bool(json.loads(row[1]).get("relations"))
            except (ValueError, AttributeError, RecursionError):
                self.has_relations = False
            if row[2]:
                try:
                    if transfer.make_torrent(row[1])[0] != self.pointer.infohash:
                        raise ValueError("保存済みの目録と署名が一致しません。")
                    self.seed = transfer.seed(node, row[1])
                    self.seed.__enter__()
                    self.announce = self._new_job()
                except (ValueError, OSError, RuntimeError):
                    self.seed = None
                    self.restore_error = "目録の配信を再開できません。保存先と容量を確認してください。"
        self.replicas = {}
        with self.cv:
            for key in self.store.policies(self.network):
                self._restore_replica(key)
        self.worker = threading.Thread(target=self._worker, name="p2pxiv-catalog", daemon=True)
        self.worker.start()

    def _new_job(self):
        return _Job(0, "queued") if self.node.public else _Job(float("inf"), "local")

    def status(self):
        with self.cv:
            subs = self.store.subscriptions()
            sources = self.store.sources()
            for item in subs:
                job = self.jobs[item["pubkey"]]
                replica = self.replicas.get(item["pubkey"])
                item.update(state=job.state, error=job.error, source=sources.get(item["pubkey"], ""),
                            replicate=replica is not None, seeding=bool(replica and replica.seed),
                            replica_state=replica.job.state if replica else "stopped",
                            replica_error=replica.job.error if replica else "",
                            replica_announced_at=replica.announced_at if replica else None)
            p = self.pointer
            known = set(self.jobs)
            if p:
                known.add(p.publisher)
            return dict(network=self.network, explicit_peers=len(getattr(self.node, "peers", ())),
                        starters=[s for s in self.starters if s["pubkey"] not in known],
                        publisher=p.publisher if p else "", magnet=p.magnet if p else "",
                        seq=p.seq if p else None, infohash=p.infohash if p else "",
                        publishing=self.seed is not None, has_relations=self.has_relations,
                        publication_state=self.announce.state if self.announce else "stopped",
                        publication_error=self.announce.error if self.announce else self.restore_error,
                        subscriptions=subs, recommendations=self.store.recommendations())

    def subscribe(self, pubkey, label=""):
        key = publisher_id(pubkey)
        with self.cv:
            if key not in self.jobs and len(self.jobs) >= MAX_SUBSCRIPTIONS:
                raise ValueError("購読先は128件までです。")
            if self.pointer and self.pointer.publisher == key:
                raise ValueError("自身の公開鍵は購読できません。")
            if not label and key in self.jobs:
                return self.status()
            self.store.subscribe(key, label)
            self.jobs.setdefault(key, self._new_job())
            self.cv.notify_all()
            return self.status()

    def unsubscribe(self, pubkey):
        key = publisher_id(pubkey)
        with self.cv:
            self.store.unsubscribe(key)
            self.jobs.pop(key, None)
            self._stop_replica(key)
            self.cv.notify_all()
            return self.status()

    def _verified_snapshot(self, key):
        row = self.store.snapshot(key)
        if row is None:
            return None, None
        seq, infohash, signature, raw, digest = row
        pointer = verify_pointer(Pointer(key, "", seq, infohash, signature), publisher=key)
        if hashlib.sha256(raw).hexdigest() != digest or transfer.make_torrent(raw)[0] != infohash:
            raise ValueError("目録の複製を検証できません。")
        return pointer, raw

    def _stop_replica(self, key):
        replica = self.replicas.pop(key, None)
        if replica:
            replica.stop()

    def _restore_replica(self, key):
        try:
            pointer, raw = self._verified_snapshot(key)
            self._set_replica(key, pointer, raw)
        except (OSError, RuntimeError, ValueError):
            self._replica_failure(key)

    def _replica_failure(self, key):
        self._stop_replica(key)
        job = _Job(float("inf"), "error", error="目録の複製を開始できません。保存先と空き容量を確認してください。")
        self.replicas[key] = _Replica(job)

    def _set_replica(self, key, pointer, raw):
        # 署名を作り直さず発行者の参照をそのまま使う。PDF のハンドルは作成しない。
        if pointer is None:
            self.replicas[key] = _Replica(_Job(float("inf"), "queued"))
            return
        current = self.replicas.get(key)
        job = self._new_job()
        job.pointer = pointer
        if current and current.seed and current.job.pointer.infohash == pointer.infohash:
            self.replicas[key] = _Replica(job, current.seed)
        else:
            handle = transfer.seed(self.node, raw)
            handle.__enter__()
            self.replicas[key] = _Replica(job, handle)
            if current:
                current.stop()
        self.cv.notify_all()

    def replicate(self, pubkey, enabled, network):
        key = publisher_id(pubkey)
        if network != self.network or type(enabled) is not bool:
            raise ValueError("複製の配布範囲を確認してください。")
        with self.cv:
            if key not in self.jobs:
                raise ValueError("先に発行者を購読してください。")
            self.store.set_policy(key, network, enabled)
            if not enabled:
                self._stop_replica(key)
            elif key not in self.replicas or self.replicas[key].seed is None:
                self._restore_replica(key)
            self.cv.notify_all()
            return self.status()

    def sync(self, pubkey, pointer=None):
        key = publisher_id(pubkey)
        with self.cv:
            if key not in self.jobs:
                raise ValueError("先に発行者を購読してください。")
            job = self.jobs[key]
            if job.state == "syncing":
                return self.status()
            if pointer is not None:
                job.pointer = verify_pointer(pointer, publisher=key)
            elif not self.node.public and job.pointer is None:
                raise ValueError("端末内モードでは署名付きの参照情報と --peer が必要です。")
            if job.state != "retry" or job.due <= time.monotonic() or pointer is not None:
                job.due, job.state, job.error = 0, "queued", ""
                self.cv.notify_all()
            return self.status()

    def search(self, q="", limit=50, offset=0):
        self.node.index_local()
        return self.store.search(q, limit, offset)

    def acquire(self, pubkey, paper_id):
        """検索結果から指定された一件を登録。接続・本体取得は別途指示を受けてから。"""
        with self.cv:
            item = self.store.get(paper_id, publisher_id(pubkey))
            prefix = "btih:" if len(paper_id) == 40 else "btmh:1220"
            uri = "magnet:?xt=urn:" + prefix + paper_id + "&dn=" + quote(item["title"], safe="")
            with self.node.lock:
                if paper_id in self.node.handles:
                    raise ValueError("同じTorrentがすでに登録されています。")
                return self.node.add(uri, start=False)

    def publish(self, ids, recommendations, network, relations=None):
        if network != ("public" if self.node.public else "local"):
            raise ValueError("配布範囲が変わりました。一覧を更新してください。")
        with self.cv:
            with self.node.lock:
                items = [self.node.get(key) for key in ids]
                if any(p["sample"] or not p["has_torrent"] or not self.node._pdf_file(p["id"]) for p in items):
                    raise ValueError("サンプルを除く PDF の書誌を選んでください。")
            if any(key not in self.jobs for key in recommendations):
                raise ValueError("紹介先は購読中の公開鍵から選んでください。")
            sk = _secret(self.node.root / "catalog.key", create=self.pointer is None)
            pk = public_key(sk)
            if self.pointer and pk != self.pointer.publisher:
                raise ValueError("既存の発行者と異なる鍵です。")
            if pk in self.jobs:
                raise ValueError("自身の公開鍵は購読から外してください。")
            raw = build_catalog(pk, items, recommendations, relations=relations)
            ih, _ = transfer.make_torrent(raw)
            if self.seed and self.pointer.infohash == ih:
                return self.status()
            seq = 1 if self.pointer is None else self.pointer.seq + (ih != self.pointer.infohash)
            pointer = sign_pointer(sk, ih, seq)
            with self.node.lock:
                self.node._ensure_space(2 * len(raw))
            candidate = transfer.seed(self.node, raw)
            candidate.__enter__()
            try:
                with self.db:
                    self.db.execute("INSERT OR REPLACE INTO publication VALUES (1,?,?,1)",
                                    (json.dumps(asdict(pointer)), raw))
            except BaseException:
                candidate.__exit__(None, None, None)
                raise
            old = self.seed
            self.seed, self.pointer, self.announce = candidate, pointer, self._new_job()
            self.has_relations = bool(relations)
            self.restore_error = ""
            self.cv.notify_all()
            if old:
                old.__exit__(None, None, None)
            return self.status()

    def stop(self):
        with self.cv:
            with self.db:
                self.db.execute("UPDATE publication SET active=0")
            self._drop_seed()
            self.restore_error = ""
            self.cv.notify_all()
            return self.status()

    def _drop_seed(self):
        old = self.seed
        self.announce = self.seed = None
        if old:
            old.__exit__(None, None, None)

    def _receive(self, key, job):
        def cancelled():
            with self.cv:
                return self.node.stopping.is_set() or self.jobs.get(key) is not job

        source = "manual" if job.pointer else "dht"
        pointer = job.pointer or self.dht.fetch(key)
        if pointer is None:
            raise LookupError("署名付きの更新が見つかりません。")
        pointer = verify_pointer(pointer, publisher=key)
        with self.cv:
            if cancelled():
                return
            known = next(item for item in self.store.subscriptions() if item["pubkey"] == key)
            if known["seq"] is not None:
                if pointer.seq < known["seq"] or (pointer.seq == known["seq"] and pointer.infohash != known["infohash"]):
                    raise ValueError("更新の版番号が一致しません。")
            try:
                old_pointer, previous = self._verified_snapshot(key)
            except ValueError:
                old_pointer, previous = None, None
            if old_pointer == pointer:
                if key in self.replicas and not self.replicas[key].seed:
                    self._restore_replica(key)
                return
        if old_pointer and old_pointer.infohash == pointer.infohash:
            raw = previous
        elif previous is not None:
            raw = transfer.download(self.node, pointer.infohash, cancelled, previous=previous)
        else:
            raw = transfer.download(self.node, pointer.infohash, cancelled)
        if transfer.make_torrent(raw)[0] != pointer.infohash:
            raise ValueError("目録の識別子が一致しません。")
        with self.cv:
            if not cancelled():
                with self.node.lock:
                    self.node._ensure_space(len(raw))
                self.store.install(key, pointer.seq, pointer.infohash, raw, signature=pointer.signature, source=source)
                if key in self.replicas:
                    try:
                        self._set_replica(key, pointer, raw)
                    except (ValueError, RuntimeError, OSError):
                        self._replica_failure(key)

    def _worker(self):
        while not self.node.stopping.is_set():
            with self.cv:
                if self.node.stopping.is_set():
                    break
                now = time.monotonic()
                replica = None
                relays = [(r.job.due, k) for k, r in self.replicas.items() if r.seed is not None]
                if self.announce and self.announce.due <= now:
                    key, job, pointer = None, self.announce, self.pointer
                elif relays and min(relays)[0] <= now:
                    replica = self.replicas[min(relays)[1]]
                    key, job, pointer = None, replica.job, replica.job.pointer
                else:
                    due = [(j.due, k) for k, j in self.jobs.items() if j.due <= now]
                    if not due:
                        times = [j.due for j in self.jobs.values()]
                        times.extend(due_at for due_at, _ in relays)
                        if self.announce:
                            times.append(self.announce.due)
                        wake = min(times, default=float("inf"))
                        self.cv.wait(None if wake == float("inf") else max(0, wake - now))
                        continue
                    key = min(due)[1]
                    job = self.jobs[key]
                job.state = "syncing"
            try:
                if key is None:
                    if not self.dht.publish(pointer):
                        raise OSError("告知先がありません。")
                else:
                    self._receive(key, job)
            except Exception as error:
                # 閲覧中の版は維持し、ネットワークやファイルの生のエラーを公開しない。
                with self.cv:
                    message = ("目録の署名・版番号・形式または容量を確認してください。"
                               if isinstance(error, ValueError) else "目録の通信に失敗しました。再試行します。")
                    job.retry(message)
                    if job.pointer is not None and not self.node.public:
                        job.state = "error"
                        job.error = "目録を取り込めません。署名付きの参照情報と端末内の配布元を確認してください。"
                        job.due = float("inf")
                    if key is not None:
                        job.pointer = None
            else:
                with self.cv:
                    if key is None:
                        if replica is not None:
                            replica.announced_at = datetime.now(timezone.utc).isoformat()
                        job.success("announced", REANNOUNCE_SECONDS)
                    else:
                        job.pointer = None
                        job.success("ready", POLL_SECONDS if self.node.public else float("inf"))

    def close(self):
        with self.cv:
            self.cv.notify_all()
        self.worker.join()
        with self.cv:
            self._drop_seed()
            for key in list(self.replicas):
                self._stop_replica(key)
            self.db.close()
