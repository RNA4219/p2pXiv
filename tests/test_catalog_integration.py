"""端末内の2ノードで、目録だけの転送から論文選択までを検証する。"""
import secrets
import time
from contextlib import closing
from pathlib import Path

import libtorrent as lt
import pytest
from fastapi.testclient import TestClient

import catalog_dht as dht
from api import create_app
from engine import Node
from catalog_store import build_catalog
from catalog_transfer import make_torrent, check_info
from metainfo import create_pdf, identifier, read_torrent

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "01-torrent-delivery.pdf"
HOST = "http://127.0.0.1:8912"
WRITE = {"X-P2PXiv": "1", "Origin": HOST}
BASE = "/api/catalog"


def client(node, token, **kwargs):
    return TestClient(create_app(node, token, **kwargs), base_url=HOST, client=("127.0.0.1", 52000))


def rpc(web, token, name, **arguments):
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream"}
    res = web.post("/mcp", headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}
    })
    assert res.status_code == 200
    return res.json()["result"]


def selection(item):
    return {field: item[field] for field in ("pubkey", "id", "catalog_seq", "catalog_infohash")}


@pytest.mark.parametrize("via", ["web", "mcp"])
def test_acquire_requires_the_reviewed_catalog_version(tmp_path, via):
    token = secrets.token_hex()
    publisher, paper_id = "b" * 64, "1" * 40
    paper = dict(id=paper_id, title="同じ論文", license="CC BY 4.0", size=1, sha256="f" * 64)
    with closing(Node(tmp_path)) as node, client(node, token) as web:
        node.catalogs.subscribe(publisher)

        def install(seq, papers):
            raw = build_catalog(publisher, papers)
            node.catalog_store.install(publisher, seq, make_torrent(raw)[0], raw)

        def search():
            if via == "web":
                result = web.get(BASE + "/search").json()
            else:
                result = rpc(web, token, "search_catalog")["structuredContent"]
            return result["items"][0]

        def acquire(payload, expected):
            if via == "web":
                response = web.post(BASE + "/acquire", json=payload, headers=WRITE)
                assert response.status_code == expected
                if expected == 409:
                    assert "再検索" in response.json()["detail"]
                return response.json()
            result = rpc(web, token, "acquire_paper", **payload)
            assert result["isError"] == (expected != 200)
            if expected == 409:
                assert "再検索" in result["content"][0]["text"]
            return result.get("structuredContent")

        install(7, [paper])
        reviewed = search()
        assert reviewed["catalog_seq"] == 7 and reviewed["license"] == "CC BY 4.0"
        chosen = selection(reviewed)
        install(8, [dict(paper, license="All rights reserved")])
        acquire(chosen, 409)
        acquire(dict(chosen, catalog_seq=8), 409)  # 版番号だけを新しくしても不可
        current = selection(search())
        acquire(dict(current, catalog_seq=7), 409)
        for missing in ("catalog_seq", "catalog_infohash"):
            acquire({k: v for k, v in current.items() if k != missing}, 400)
        acquire(dict(pubkey=publisher, id=paper_id), 400)
        install(9, [])
        acquire(current, 404)
        assert node.search() == [] and not node.handles

        install(10, [dict(paper, license="All rights reserved")])
        chosen = selection(search())
        saved = acquire(chosen, 200)
        assert saved["status"] == "paused" and saved["license"] == "All rights reserved"
        assert saved["catalog_source"]["seq"] == 10
        assert saved["catalog_source"]["infohash"] == chosen["catalog_infohash"]


def wait_for(func, timeout=28):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if func():
            return
        time.sleep(.12)
    pytest.fail("端末内のテスト転送が時間内に終わりませんでした。")


def test_signed_pointer_with_libtorrent_dht(monkeypatch):
    """libtorrent の保存ノードに同一版の再告知と更新を送り、別クライアントで読む。"""
    host = "127.0.0.1"
    # 外部のルーター・DNS・ピアは不要。署名の検証と保存は libtorrent 自身が処理する。
    monkeypatch.setattr(dht, "_routable", lambda endpoint: endpoint == address)
    monkeypatch.setattr(dht.DHTClient, "_bootstrap", lambda self: ())
    session = lt.session(dict(
        listen_interfaces=f"{host}:0", outgoing_interfaces=host, dht_bootstrap_nodes="",
        enable_dht=True, enable_lsd=False, enable_upnp=False, enable_natpmp=False,
        listen_system_port_fallback=False, max_retry_port_bind=0,
    ))
    try:
        wait_for(lambda: session.is_dht_running() and session.listen_port(), timeout=5)
        address = (host, session.listen_port())
        writer, reader = dht.DHTClient(public=True), dht.DHTClient(public=True)
        with writer._socket() as sock:
            pong = list(writer._query(sock, b"ping", [(address, None, {})], time.monotonic() + 1))
        assert len(pong) == 1
        writer._cache = reader._cache = (dht._Contact(address, pong[0][1][b"id"], b"", None),)
        seed = secrets.token_bytes(32)
        first = dht.sign_pointer(seed, make_torrent(b"first")[0], 1)
        second = dht.sign_pointer(seed, make_torrent(b"second")[0], 2)
        assert writer.publish(first) == 1
        assert reader.fetch(first.publisher) == first
        assert writer.publish(first) == 1
        assert writer.publish(second) == 1
        assert reader.fetch(first.publisher, previous=first) == second
    finally:
        session.apply_settings(dict(enable_dht=False))


def test_catalog_transfer_web_and_mcp(tmp_path):
    token = secrets.token_hex()
    with closing(Node(tmp_path / "publisher")) as a, client(a, token) as web:
        paper = a.publish(SAMPLE, {"title": "署名付き目録の結合試験", "doi": "10.1234/abc"}, True)
        other = a.publish(SAMPLE.with_name("02-file-checksums.pdf"), {"title": "未選択の資料"})
        wait_for(lambda: a.status()["port"] and a.get(paper["id"])["status"] == "seeding")
        peer = a.status()["port"]
        body = {"ids": [paper["id"]], "network": "local",
                "relations": [{"id": paper["id"], "version": 2, "previous": "1" * 40,
                               "cites": ["2" * 40], "reviews": [{"kind": "verification", "text": "検収用の記録"}]}]}
        assert web.post(BASE + "/publish", json=body).status_code == 403
        assert web.post(BASE + "/publish", json={**body, "network": "public"}, headers=WRITE).status_code == 400
        assert not (a.root / "catalog.key").exists()
        pub = web.post(BASE + "/publish", json=body, headers=WRITE).json()
        key = pub["publisher"]
        assert pub["seq"] == 1 and pub["publishing"] and pub["has_relations"]
        assert web.post(BASE + "/publish", json=body, headers=WRITE).json()["seq"] == 1
        pointer = web.get(BASE + "/pointer").json()
        assert set(pointer) == {"publisher", "seq", "infohash", "signature", "salt"}
        with closing(Node(tmp_path / "reader", peers=[("127.0.0.1", peer)])) as b, client(b, token) as reader:
            assert reader.post(BASE + "/subscribe", json={"pubkey": pub["magnet"], "label": "試験"}, headers=WRITE).status_code == 200
            bad = dict(pointer, signature="00" * 64)
            assert reader.post(BASE + "/sync", json={"pubkey": key, "pointer": bad}, headers=WRITE).status_code == 400
            assert reader.post(BASE + "/sync", json={"pubkey": key, "pointer": pointer}, headers=WRITE).status_code == 200
            def ready():
                sub = b.catalogs.status()["subscriptions"][0]
                assert not sub["error"], sub
                return sub["seq"] == 1
            wait_for(ready)
            assert b.search() == [] and not b.handles and not b.catalog_reserved
            result = reader.get(BASE + "/search", params={"q": "目録 結合試験"}).json()
            assert result["total"] == 1 and result["items"][0]["id"] == paper["id"]
            assert rpc(reader, token, "search_catalog", q="10.1234/abc")["structuredContent"]["total"] == 1
            info = reader.get(BASE + "/relations/" + paper["id"]).json()
            assert rpc(reader, token, "paper_relations", id=paper["id"])["structuredContent"] == info
            assert info["versions"] == [{"pubkey": key, "version": 2, "previous": "1" * 40}]
            assert info["reviews"] == [{"pubkey": key, "kind": "verification", "text": "検収用の記録"}]
            assert reader.get(BASE + "/relations/" + "2" * 40).json()["cited_by"] == [{"pubkey": key, "id": paper["id"]}]
            chosen = selection(result["items"][0])
            assert reader.post(BASE + "/acquire", json=dict(chosen, id=other["id"]), headers=WRITE).status_code == 404
            item = rpc(reader, token, "acquire_paper", **chosen)["structuredContent"]
            assert item["status"] == "paused" and not item["has_pdf"]
            assert item["catalog_source"] == dict(pubkey=key, label="試験", seq=1, infohash=pub["infohash"])
            assert not item["sha256"] and item["size"] == 0
            assert rpc(reader, token, "start_transfer", id=item["id"])["structuredContent"]["status"] == "metadata"
            wait_for(lambda: b.get(item["id"])["has_pdf"])
            assert b.pdf(item["id"]).read_bytes() == SAMPLE.read_bytes()
            assert b.catalogs.search()["total"] == 1
            assert reader.post(BASE + "/unsubscribe", json={"pubkey": key}, headers=WRITE).json()["subscriptions"] == []
            assert b.catalogs.search()["items"][0]["sources"] == ["local"]
            [saved] = b.search("10.1234/abc")
            assert saved["title"] == paper["title"] and saved["catalog_source"] == item["catalog_source"]
            assert saved["sha256"] == paper["sha256"]
            assert not reader.get(BASE + "/relations/" + paper["id"]).json()["reviews"]


def test_catalog_book_survives_metadata_unsubscribe_and_restart(tmp_path):
    pdf = tmp_path / "paper001.pdf"
    pdf.write_bytes(SAMPLE.read_bytes())
    ti = read_torrent(create_pdf(pdf, {})[0])[0]
    key = identifier(ti.info_hashes())
    fields = dict(title="圧縮の検証実験", authors="Alpha Nakamura", doi="10.1234/alphabet",
                  abstract="実験の要旨", license="CC BY 4.0", category="情報科学")
    publisher, other = "b" * 64, "a" * 64
    folder = tmp_path / "reader"
    with closing(Node(folder)) as node, client(node, secrets.token_hex()) as web:
        for pub, book in [(other, dict(fields, title="別の書誌", authors="別の著者")), (publisher, fields)]:
            node.catalogs.subscribe(pub, "取得時の購読名")
            raw = build_catalog(pub, [dict(book, id=key, sha256="f" * 64, size=1)])
            ih = make_torrent(raw)[0]
            node.catalog_store.install(pub, 7, ih, raw)
        source = dict(pubkey=publisher, label="取得時の購読名", seq=7, infohash=ih)
        variants = web.get(BASE + "/search").json()["items"][0]["variants"]
        chosen = selection(next(v for v in variants if v["pubkey"] == publisher))
        acquired = web.post(BASE + "/acquire", json=chosen, headers=WRITE).json()
        assert fields.items() <= acquired.items() and acquired["catalog_source"] == source
        assert acquired["status"] == "paused" and not acquired["sha256"] and acquired["size"] == 0
        assert "variants" not in acquired and "sources" not in acquired
        node.catalogs.unsubscribe(publisher)
        node.catalogs.unsubscribe(other)
        node.request_metadata(key)
        node.handles[key].set_metadata(ti.info_section())
        wait_for(lambda: node.get(key)["has_torrent"])
        preview = node.get(key)
        assert preview["files"][0]["name"] == pdf.name and preview["size"] == pdf.stat().st_size
        assert preview["status"] == "paused" and not preview["has_pdf"] and not preview["sha256"]
        assert fields.items() <= preview.items() and preview["catalog_source"] == source
        assert b"catalog_source" not in node.torrent(key)
        assert b"catalog_source" not in build_catalog(other, [preview])

    with closing(Node(folder)) as node, client(node, secrets.token_hex()) as web:
        assert not node.catalogs.status()["subscriptions"]
        for query in (fields["authors"], fields["doi"]):
            [saved] = web.get("/api/papers", params={"q": query}).json()["items"]
            assert fields.items() <= saved.items() and saved["catalog_source"] == source
            assert node.catalogs.search(query)["items"][0]["sources"] == ["local"]
        assert not node.search("別の著者")


def test_catalog_restart_and_stop(tmp_path):
    with closing(Node(tmp_path)) as node:
        paper = node.publish(SAMPLE, {}, sample=True)
        with pytest.raises(ValueError):
            node.catalogs.publish([paper["id"]], [], "local")
        status = node.catalogs.publish([], [], "local")
        assert status["publishing"]
    with closing(Node(tmp_path)) as node:
        assert node.catalogs.status()["publishing"]
        node.catalogs.stop()
    with closing(Node(tmp_path)) as node:
        assert not node.catalogs.status()["publishing"]
        item = node.publish(SAMPLE.with_name("02-file-checksums.pdf"), {})
        state = node.catalogs.publish([item["id"]], [], "local")
        assert state["seq"] == 2 and state["publisher"] == status["publisher"]
        assert node.catalogs.publish([], [], "local")["seq"] == 3


def test_metadata_contract():
    ih, raw = make_torrent(b"catalog")
    assert check_info(lt.torrent_info(raw), ih) == 7
    with pytest.raises(ValueError):
        check_info(lt.torrent_info(raw), "a" * 40)
    body = lt.bdecode(raw)
    body[b"info"][b"name"] = b"other.json"
    ti = lt.torrent_info(lt.bencode(body))
    with pytest.raises(ValueError):
        check_info(ti, str(ti.info_hashes().v1))
