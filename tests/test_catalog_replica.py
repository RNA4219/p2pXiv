"""公開網を一切使わず、3ノードと保存先DHTの喪失を再現する。"""
import json
import secrets
import time
from contextlib import closing, contextmanager
from pathlib import Path

import libtorrent as lt
import pytest
from fastapi.testclient import TestClient

import catalog_dht as dht
import catalog_service as service
import engine
from api import create_app
from catalog_invite import candidates

LOCAL = "127.0.0.1"
SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "01-torrent-delivery.pdf"
ORIGIN = "http://localhost:8800"
WRITE = {"X-P2PXiv": "1", "Origin": ORIGIN}


def wait_until(condition, seconds=28):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return
        time.sleep(0.10)
    pytest.fail("端末内での転送または再告知に失敗しました。")


@contextmanager
def isolated_dht(monkeypatch):
    """保存先には libtorrent の実装を使用し、外部アドレスと DNS を遮断する。"""
    session = lt.session(dict(
        listen_interfaces=LOCAL + ":0", outgoing_interfaces=LOCAL, dht_bootstrap_nodes="",
        enable_dht=True, enable_lsd=False, enable_upnp=False, enable_natpmp=False,
        listen_system_port_fallback=False, max_retry_port_bind=0,
    ))
    try:
        wait_until(lambda: session.is_dht_running() and session.listen_port(), 5)
        address = (LOCAL, session.listen_port())
        with monkeypatch.context() as patch:
            patch.setattr(dht, "_routable", lambda endpoint: endpoint == address)
            patch.setattr(dht.DHTClient, "_bootstrap", lambda self: ())
            first = dht.DHTClient(public=True)
            with first._socket() as sock:
                pong = list(first._query(sock, b"ping", [(address, None, {})], time.monotonic() + 1))
            assert len(pong) == 1

            def make_dht(*, public):
                assert public
                client = dht.DHTClient(public=True)
                client._cache = (dht._Contact(address, pong[0][1][b"id"], b"", None),)
                return client

            patch.setattr(service, "DHTClient", make_dht)
            yield make_dht(public=True)
    finally:
        session.apply_settings(dict(enable_dht=False))


def test_survive_publisher_and_dht_loss(tmp_path, monkeypatch):
    # DHTの入出力以外は必ず端末内モードのセッションで、指定された相手だけと通信する。
    actual = engine.make_session
    monkeypatch.setattr(engine, "make_session", lambda port, public: actual(port, False))
    with isolated_dht(monkeypatch):
        with closing(engine.Node(tmp_path / "publisher", public=True)) as a:
            paper = a.publish(SAMPLE, {"title": "中継の検収"}, start=True)
            key = a.catalogs.publish([paper["id"]], [], "public")["publisher"]
            first = a.catalogs.pointer
            wait_until(lambda: a.catalogs.status()["publication_state"] == "announced")
            with closing(engine.Node(tmp_path / "relay", public=True,
                                     peers=[(LOCAL, a.status()["port"])])) as b:
                b.catalogs.subscribe(key)
                sub = lambda: b.catalogs.status()["subscriptions"][0]
                wait_until(lambda: sub()["state"] == "ready")
                assert not sub()["seeding"] and not b.handles
                assert sub()["source"] == "dht"
                with pytest.raises(ValueError):
                    b.catalogs.replicate(key, True, "local")
                b.catalogs.replicate(key, True, "public")
                wait_until(lambda: sub()["replica_state"] == "announced")
                assert sub()["seeding"] and sub()["replica_announced_at"]
                assert not (b.root / "catalog.key").exists() and not b.handles
                # PDF は別の操作で取得し、検証後に複製する。
                assert b.catalogs.acquire(key, paper["id"], first.seq, first.infohash)["status"] == "paused"
                b.action(paper["id"], "start")
                wait_until(lambda: b.get(paper["id"])["has_pdf"])
                assert b.pdf(paper["id"]).read_bytes() == SAMPLE.read_bytes()

    # ここで発行元と最初のDHTは終了済み。保存先を新設し、中継者だけを再起動する。
    with isolated_dht(monkeypatch) as probe:
        assert probe.fetch(key) is None
        with closing(engine.Node(tmp_path / "relay", public=True)) as b:
            assert b.catalogs.status()["subscriptions"][0]["seeding"]
            wait_until(lambda: b.catalogs.status()["subscriptions"][0]["replica_state"] == "announced")
            assert probe.fetch(key) == first
            with closing(engine.Node(tmp_path / "new", public=True,
                                     peers=[(LOCAL, b.status()["port"])])) as c:
                c.catalogs.subscribe(key)
                wait_until(lambda: c.catalogs.status()["subscriptions"][0]["seq"] == first.seq)
                assert c.catalogs.search("中継")["total"] == 1 and not c.handles
                assert c.catalogs.status()["subscriptions"][0]["infohash"] == first.infohash
                c.catalogs.acquire(key, paper["id"], first.seq, first.infohash)
                c.action(paper["id"], "start")
                wait_until(lambda: c.get(paper["id"])["has_pdf"])
                assert c.pdf(paper["id"]).read_bytes() == SAMPLE.read_bytes()
            b.catalogs.unsubscribe(key)
            assert not b.catalog_store.policies("public") and b.catalog_store.snapshot(key) is None
            assert not b.catalogs.subscribe(key)["subscriptions"][0]["replicate"]


def test_invite_and_consent_api(tmp_path):
    with closing(engine.Node(tmp_path / "publisher")) as node, TestClient(
        create_app(node, secrets.token_hex()), base_url=ORIGIN, client=(LOCAL, 52000)
    ) as web:
        assert web.get("/api/catalog/invitation").status_code == 404
        key = node.catalogs.publish([], [], "local")["publisher"]
        assert node.catalogs.status()["has_relations"] is False
        result = web.get("/api/catalog/invitation", params={"label": "テスト機関"}).json()
        assert result == {"schema": "p2pxiv-publisher-v1", "pubkey": key, "label": "テスト機関"}
        path = tmp_path / "invite.json"
        path.write_text(json.dumps(result), encoding="utf-8")
        assert candidates([path, path]) == [dict(pubkey=key, label="テスト機関")]
        path.write_text(json.dumps({**result, "other": "unrelated"}))
        with pytest.raises(ValueError):
            candidates([path])
        other = dht.public_key(secrets.token_bytes(32))
        node.catalogs.starters = [dict(pubkey=k, label="test") for k in (key, other)]
        status = web.get("/api/catalog").json()
        assert status["starters"] == [dict(pubkey=other, label="test")] and not status["subscriptions"]
        body = {"pubkey": other, "enabled": True, "network": "local"}
        url = "/api/catalog/replicate"
        assert web.post(url, json=body, headers=WRITE).status_code == 400
        node.catalogs.subscribe(other)
        assert web.post(url, json=body).status_code == 403
        assert web.post(url, json=dict(body, enabled=1), headers=WRITE).status_code == 400
        status = web.post(url, json=body, headers=WRITE).json()
        assert not status["starters"] and status["subscriptions"][0]["replicate"]
        assert not status["subscriptions"][0]["seeding"]
        status = web.post(url, json=dict(body, enabled=False), headers=WRITE).json()
        assert not status["subscriptions"][0]["replicate"]
