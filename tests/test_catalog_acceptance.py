"""公開網の代わりに応答を制御し、実際の署名・DB・定期処理を検収する。"""
import secrets
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from types import SimpleNamespace

import pytest

import catalog_service as service
from catalog_dht import public_key, sign_pointer, verify_pointer
from catalog_store import CatalogStore, build_catalog
from catalog_transfer import make_torrent


PAPER = {"id": "1" * 40, "title": "観測記録", "has_torrent": True, "sample": False}


class OfflineNetwork:
    """DHT と Torrent の境界でのみ応答を置き換える。ソケットは開かない。"""

    def __init__(self):
        self.key = secrets.token_bytes(32)
        self.publisher = public_key(self.key)
        self.other = public_key(secrets.token_bytes(32))
        self.clock = 100
        self.lookups = []
        self.downloads = []
        self.announcements = []
        self.seeding = set()
        self.version(1)

    def version(self, seq, title=PAPER["title"]):
        self.raw = build_catalog(self.publisher, [dict(PAPER, title=title)], [self.other])
        self.pointer = sign_pointer(self.key, make_torrent(self.raw)[0], seq)

    def fetch(self, pubkey):
        self.lookups.append(pubkey)
        return self.pointer

    def publish(self, pointer):
        self.announcements.append(verify_pointer(pointer, publisher=pointer.publisher))
        return 1

    @contextmanager
    def seed(self, node, raw):
        key = make_torrent(raw)[0]
        self.seeding.add(key)
        try:
            yield key
        finally:
            self.seeding.remove(key)

    def download(self, node, key, cancelled, *, previous=None):
        self.downloads.append(key)
        return self.raw

    def advance(self, app, seconds):
        with app.cv:
            self.clock += seconds
            app.cv.notify_all()


@pytest.fixture
def network(monkeypatch):
    fake = OfflineNetwork()
    monkeypatch.setattr(service, "DHTClient", lambda *, public: fake)
    monkeypatch.setattr(service.transfer, "download", fake.download)
    monkeypatch.setattr(service.transfer, "seed", fake.seed)
    monkeypatch.setattr(service, "time", SimpleNamespace(monotonic=lambda: fake.clock))
    return fake


@contextmanager
def catalog(root, *, local=False):
    with closing(CatalogStore(root / "catalog.sqlite3")) as store:
        stub = SimpleNamespace(
            public=not local, root=root, catalog_store=store, lock=threading.RLock(),
            stopping=threading.Event(), index_local=lambda: None,
            get=lambda key: PAPER, _pdf_file=lambda key: True, _ensure_space=lambda size: None,
        )
        app = service.CatalogService(stub)
        try:
            yield app
        finally:
            stub.stopping.set()
            app.close()


def wait_until(condition):
    # 定期処理の時刻は仮想。スレッドの切り替えだけ実時間で待つ。
    end = time.monotonic() + 3
    while not condition():
        if time.monotonic() >= end:
            pytest.fail("目録の処理が待機時間内に完了しませんでした。")
        time.sleep(0.005)


def test_poll_skips_same_edition_and_keeps_search_local(tmp_path, network):
    with catalog(tmp_path) as app:
        app.subscribe(network.pointer.magnet, "観測所")
        wait_until(lambda: app.status()["subscriptions"][0]["state"] == "ready")
        assert app.status()["recommendations"][0]["pubkey"] == network.other
        assert app.search("観測")["items"][0]["title"] == PAPER["title"]
        assert network.lookups == [network.publisher]
        assert network.downloads == [network.pointer.infohash]
        network.advance(app, 1800)
        wait_until(lambda: len(network.lookups) == 2 and app.status()["subscriptions"][0]["state"] == "ready")
        assert network.downloads == [network.pointer.infohash]
        network.version(2, "大気の記録")
        network.advance(app, 1800)
        wait_until(lambda: app.status()["subscriptions"][0]["seq"] == 2)
        assert app.search("大気")["total"] == 1 and app.search("観測")["total"] == 0
        assert len(network.downloads) == 2 and network.lookups == [network.publisher] * 3


@pytest.mark.parametrize("failure", ["missing", "old", "conflict", "wrong_file"])
def test_failed_update_preserves_previous_and_retries(tmp_path, network, failure):
    with catalog(tmp_path) as app:
        app.subscribe(network.publisher)
        wait_until(lambda: app.status()["subscriptions"][0]["state"] == "ready")
        if failure == "missing":
            network.pointer = None
        elif failure == "old":
            network.version(0, "旧版")
        elif failure == "conflict":
            network.version(1, "別の版")
        else:
            network.version(2, "未着の新版")
            network.raw = build_catalog(network.publisher, [])
        app.sync(network.publisher)
        wait_until(lambda: app.status()["subscriptions"][0]["state"] == "retry")
        assert app.status()["subscriptions"][0]["seq"] == 1
        assert app.search("観測")["total"] == 1
        assert len(network.downloads) == (2 if failure == "wrong_file" else 1)
        assert app.sync(network.publisher)["subscriptions"][0]["state"] == "retry"
        assert len(network.lookups) == 2
        network.version(2, "訂正版")
        network.advance(app, 60)
        # DB への反映とジョブの成功通知は別々に行われる。
        def updated():
            sub = app.status()["subscriptions"][0]
            return sub["seq"] == 2 and sub["state"] == "ready"

        wait_until(updated)
        assert not app.status()["subscriptions"][0]["error"]
        assert app.search("訂正版")["total"] == 1


def test_cancel_inflight_download_never_installs_it(tmp_path, network, monkeypatch):
    started = threading.Event()
    finish = threading.Event()
    ignored = threading.Event()

    def blocked(node, key, cancelled):
        started.set()
        finish.wait(3)
        if cancelled():
            ignored.set()
        return network.raw

    monkeypatch.setattr(service.transfer, "download", blocked)
    with catalog(tmp_path) as app:
        app.subscribe(network.publisher)
        try:
            assert started.wait(3)
            assert app.sync(network.publisher)["subscriptions"][0]["state"] == "syncing"
            assert app.unsubscribe(network.publisher)["subscriptions"] == []
        finally:
            finish.set()
        assert ignored.wait(3)
    with catalog(tmp_path, local=True) as app:
        assert not app.status()["subscriptions"]
        assert app.subscribe(network.publisher)["subscriptions"][0]["seq"] is None
        assert not app.search()["items"] and len(network.lookups) == 1


def test_reannounce_restart_and_stop(tmp_path, network):
    with catalog(tmp_path) as app:
        first = app.publish([PAPER["id"]], [], "public")
        wait_until(lambda: app.status()["publication_state"] == "announced")
        assert network.seeding == {first["infohash"]}
        assert app.publish([PAPER["id"]], [], "public")["seq"] == first["seq"]
        network.advance(app, 3600)
        wait_until(lambda: len(network.announcements) == 2)
        assert network.announcements[0] == network.announcements[1]
        new = app.publish([], [], "public")
        wait_until(lambda: app.status()["publication_state"] == "announced")
        assert new["seq"] == first["seq"] + 1
        assert network.seeding == {new["infohash"]} and new["infohash"] != first["infohash"]
    assert not network.seeding
    with catalog(tmp_path) as app:
        wait_until(lambda: app.status()["publication_state"] == "announced")
        assert app.status()["publisher"] == first["publisher"]
        assert network.announcements[2] == network.announcements[3]
        assert not app.stop()["publishing"] and not network.seeding
    with catalog(tmp_path) as app:
        assert not app.status()["publishing"] and len(network.announcements) == 4


def test_offline_mode_never_uses_dht(tmp_path, network):
    with catalog(tmp_path, local=True) as app:
        app.publish([PAPER["id"]], [], "local")
        app.subscribe(network.publisher)
        with pytest.raises(ValueError):
            app.sync(network.publisher)
        app.sync(network.publisher, network.pointer)
        wait_until(lambda: app.status()["subscriptions"][0]["state"] == "ready")
        assert app.search("観測")["total"] == 1
    assert not network.lookups and not network.announcements


def test_replication_preserves_signature_and_follows_editions(tmp_path, network):
    key = network.publisher
    with catalog(tmp_path) as app:
        app.subscribe(key)
        wait_until(lambda: app.status()["subscriptions"][0]["seq"] == 1)
        assert not network.announcements and not network.seeding
        first = network.pointer
        app.replicate(key, True, "public")
        wait_until(lambda: network.announcements == [first])
        assert network.seeding == {first.infohash}
        old = network.raw
        network.version(2, "改訂版")
        new, network.raw = network.raw, old
        app.sync(key)
        wait_until(lambda: app.status()["subscriptions"][0]["state"] == "retry")
        assert app.store.snapshot(key)["raw"] == old
        assert network.seeding == {first.infohash}
        network.raw = new
        network.advance(app, 60)
        wait_until(lambda: len(network.announcements) == 2)
        assert network.seeding == {network.pointer.infohash}
        assert network.announcements == [first, network.pointer]
        network.advance(app, 3600)
        wait_until(lambda: len(network.announcements) == 3)
        assert network.announcements[-1] == network.pointer
        app.replicate(key, False, "public")
        assert not network.seeding
    with catalog(tmp_path) as app:
        wait_until(lambda: app.status()["subscriptions"][0]["state"] == "ready")
        assert not network.seeding and len(network.announcements) == 3


def test_local_replication_rejects_damaged_snapshot_and_recovers(tmp_path, network):
    key = network.publisher
    with catalog(tmp_path, local=True) as app:
        app.subscribe(key)
        app.replicate(key, True, "local")
        app.sync(key, network.pointer)
        wait_until(lambda: app.status()["subscriptions"][0]["seeding"])
        app.store.db.execute("UPDATE catalog_snapshot SET signature=?", ("00" * 64,))
    with catalog(tmp_path, local=True) as app:
        assert app.status()["subscriptions"][0]["replica_state"] == "error"
        assert not network.seeding and app.search("観測")["total"] == 1
        app.sync(key, network.pointer)
        wait_until(lambda: app.status()["subscriptions"][0]["seeding"])
        app.unsubscribe(key)
    assert not network.seeding and not network.announcements and not network.lookups


def test_replica_network_scope_does_not_expand(tmp_path, network):
    with catalog(tmp_path, local=True) as app:
        app.subscribe(network.publisher)
        app.replicate(network.publisher, True, "local")
        app.sync(network.publisher, network.pointer)
        wait_until(lambda: app.status()["subscriptions"][0]["seeding"])
    with catalog(tmp_path) as app:
        wait_until(lambda: app.status()["subscriptions"][0]["state"] == "ready")
        assert not app.status()["subscriptions"][0]["replicate"]
        assert not network.seeding and not network.announcements


def test_publication_db_failure_releases_candidate_and_keeps_seed(tmp_path, network):
    with catalog(tmp_path) as app:
        first = app.publish([PAPER["id"]], [], "public")
        wait_until(lambda: app.status()["publication_state"] == "announced")
        with closing(sqlite3.connect(tmp_path / "catalog-publication.sqlite3")) as db, db:
            db.execute("""CREATE TRIGGER fail_write BEFORE INSERT ON publication
                          BEGIN SELECT RAISE(ABORT, 'write failed'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="write failed"):
            app.publish([], [], "public")
        assert network.seeding == {first["infohash"]}
        assert app.status()["infohash"] == first["infohash"]
        network.advance(app, 3600)
        wait_until(lambda: len(network.announcements) == 2)
        assert network.announcements[0] == network.announcements[1]
    with catalog(tmp_path) as app:
        assert app.status()["infohash"] == first["infohash"]
        assert network.seeding == {first["infohash"]}


def test_replaced_seed_cleanup_failure_does_not_delay_announcement(tmp_path, network, monkeypatch):
    first_closed = False

    @contextmanager
    def seed(node, raw):
        nonlocal first_closed
        with network.seed(node, raw) as key:
            yield key
        if not first_closed:
            first_closed = True
            raise OSError("cleanup failed")

    monkeypatch.setattr(service.transfer, "seed", seed)
    with catalog(tmp_path) as app:
        app.publish([PAPER["id"]], [], "public")
        wait_until(lambda: app.status()["publication_state"] == "announced")
        with pytest.raises(OSError, match="cleanup failed"):
            app.publish([], [], "public")
        wait_until(lambda: len(network.announcements) == 2)
        assert network.announcements[-1].seq == 2
        assert network.seeding == {network.announcements[-1].infohash}
