"""購読・発行の操作と同期を調停する。通信は状態ロックの外で1件ずつ実行する。"""

import threading
import time
from datetime import datetime, timezone
from urllib.parse import quote

import catalog_transfer as transfer
from catalog_dht import DHTClient, magnet, parse_magnet, verify_pointer
from catalog_jobs import Announcement, Subscription, next_job
from catalog_seeding import Publication, Replica, replica_status, verified_snapshot

MAX_SUBSCRIPTIONS = 128


def publisher_id(value: str) -> str:
    value = value.strip()
    if value.startswith("magnet:"):
        value, salt = parse_magnet(value)
        if salt:
            raise ValueError("この目録では salt を省略した発行者リンクを指定してください。")
    magnet(value)  # 32 バイトの公開鍵に限定
    return value.lower()


class CatalogService:
    def __init__(self, node):
        self.node = node
        self.store = node.catalog_store
        self.dht = DHTClient(public=node.public)
        self.cv = threading.Condition()
        self.network = "public" if node.public else "local"
        self.starters = []
        self.jobs = {s["pubkey"]: Subscription(s["pubkey"], node.public) for s in self.store.subscriptions()}
        self.publication = Publication(node)
        self.replicas: dict[str, Replica] = {}
        for key in self.store.policies(self.network):
            replica = self.replicas[key] = Replica()
            replica.restore(node, key)
        self.worker = threading.Thread(target=self._worker, name="p2pxiv-catalog", daemon=True)
        self.worker.start()

    @property
    def pointer(self):
        return self.publication.pointer

    def status(self):
        with self.cv:
            subs = self.store.subscriptions()
            sources = self.store.sources()
            for item in subs:
                key = item["pubkey"]
                job = self.jobs[key]
                item.update(state=job.state, error=job.error, source=sources.get(key, ""),
                            **replica_status(self.replicas.get(key)))
            known = set(self.jobs)
            if self.pointer:
                known.add(self.pointer.publisher)
            return dict(network=self.network, explicit_peers=len(getattr(self.node, "peers", ())),
                        starters=[s for s in self.starters if s["pubkey"] not in known],
                        **self.publication.status(), subscriptions=subs,
                        recommendations=self.store.recommendations())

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
            self.jobs.setdefault(key, Subscription(key, self.node.public))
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

    def _stop_replica(self, key):
        replica = self.replicas.pop(key, None)
        if replica:
            replica.close()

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
            else:
                replica = self.replicas.setdefault(key, Replica())
                if replica.announcement is None:
                    replica.restore(self.node, key)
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
            checked = verify_pointer(pointer, publisher=key) if pointer is not None else None
            job.request(time.monotonic(), checked)
            self.cv.notify_all()
            return self.status()

    def search(self, q="", limit=50, offset=0):
        self.node.index_local()
        return self.store.search(q, limit, offset)

    def acquire(self, pubkey, paper_id, catalog_seq, catalog_infohash):
        """検索で選んだ目録の版からのみ登録する。接続・本体取得は別操作。"""
        with self.cv:
            # 同期処理もこのロックで目録を差し替える。照合から登録まで同じ書誌を使う。
            item = self.store.get(paper_id, publisher_id(pubkey))
            if (type(catalog_seq) is not int or catalog_seq != item["catalog_seq"]
                    or catalog_infohash != item["catalog_infohash"]):
                raise RuntimeError("目録が更新されました。再検索して書誌とライセンスを確認してください。")
            prefix = "btih:" if len(paper_id) == 40 else "btmh:1220"
            uri = "magnet:?xt=urn:" + prefix + paper_id + "&dn=" + quote(item["title"], safe="")
            return self.node.add(uri, start=False, catalog_item=item)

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
            try:
                self.publication.publish(items, recommendations, relations, self.jobs.keys())
            finally:
                # 旧版の解放に失敗しても、確定した新版の初回告知を待たせない。
                self.cv.notify_all()
            return self.status()

    def stop(self):
        with self.cv:
            self.publication.stop()
            self.cv.notify_all()
            return self.status()

    def _baseline(self, key, pointer):
        """先に保存済みの版番号を照合する。元データ破損時も巻き戻しを許さない。"""
        known = next(item for item in self.store.subscriptions() if item["pubkey"] == key)
        if known["seq"] is not None:
            if pointer.seq < known["seq"] or (pointer.seq == known["seq"] and pointer.infohash != known["infohash"]):
                raise ValueError("更新の版番号が一致しません。")
        try:
            return verified_snapshot(self.store, key)
        except ValueError:
            return None, None

    def _receive(self, job: Subscription):
        key = job.key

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
            old_pointer, previous = self._baseline(key, pointer)
            if old_pointer == pointer:
                replica = self.replicas.get(key)
                if replica and replica.announcement is None:
                    replica.replace(self.node, pointer, previous)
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
            if cancelled():
                return
            with self.node.lock:
                self.node._ensure_space(len(raw))
            self.store.install(key, pointer.seq, pointer.infohash, raw, signature=pointer.signature, source=source)
            if key in self.replicas:
                self.replicas[key].replace(self.node, pointer, raw)

    def _take_job(self):
        with self.cv:
            while not self.node.stopping.is_set():
                relays = (r.announcement for r in self.replicas.values() if r.announcement)
                job, delay = next_job(time.monotonic(), self.publication.announcement, relays, self.jobs.values())
                if job:
                    job.state = "syncing"
                    return job
                self.cv.wait(delay)
            return None

    def _worker(self):
        while (job := self._take_job()) is not None:
            try:
                if isinstance(job, Subscription):
                    self._receive(job)
                elif not self.dht.publish(job.pointer):
                    raise OSError("告知先がありません。")
            except Exception as error:
                with self.cv:
                    job.fail(time.monotonic(), error)
            else:
                with self.cv:
                    if isinstance(job, Announcement):
                        job.success(time.monotonic(), datetime.now(timezone.utc).isoformat())
                    else:
                        job.success(time.monotonic())

    def close(self):
        with self.cv:
            self.cv.notify_all()
        self.worker.join()
        with self.cv:
            self.publication.close()
            for key in list(self.replicas):
                self._stop_replica(key)
