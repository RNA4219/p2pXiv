"""一時的な SQLite のみを使い、目録の採否とローカル検索を確認する。"""
import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

import catalog_format
import catalog_store
from catalog_store import CatalogStore, MAX_CATALOG_BYTES, build_catalog
from catalog_transfer import make_torrent

A, B, C = ("a" * 64, "b" * 64, "c" * 64)
H1, H2 = "1" * 40, "2" * 40
PAPER = {"id": "d" * 40, "title": "分散書誌検索", "authors": "Test Lab", "abstract": "転送の検証",
         "doi": "https://doi.org/10.1234/P2P.1", "sha256": "e" * 64, "size": 8123}


@pytest.fixture
def store(tmp_path):
    with closing(CatalogStore(tmp_path / "catalog.sqlite3")) as db:
        yield db


@pytest.mark.parametrize("relations,schema,digest,infohash", [
    (None, "p2pxiv-catalog-v1",
     "f1d695991b156ad3224dd64746f9a5436de7afc59537a6a2b73b7c46cd34a4a0",
     "23c55af11e88716ff13a2c13033897c07f1333f3"),
    ([{"id": PAPER["id"], "version": 2, "previous": H1, "cites": [H2],
       "reviews": [{"kind": "review", "text": "test"}]}], "p2pxiv-catalog-v2",
     "a98283edbd0e18ba85d97f8a8f10e950d74370ee175833f2bf499708fcfd8a56",
     "3a3e6e49a1c8df3982a62ab2e844d049c1c12efa"),
])
def test_catalog_format_compatibility(relations, schema, digest, infohash):
    # 分離前の 2baf04f で生成した配布 JSON と、署名で参照される Torrent の識別子。
    assert build_catalog is catalog_format.build_catalog
    assert catalog_store.SCHEMA == catalog_format.SCHEMA == "p2pxiv-catalog-v1"
    assert catalog_store.EXTENDED_SCHEMA == catalog_format.EXTENDED_SCHEMA == "p2pxiv-catalog-v2"
    assert MAX_CATALOG_BYTES == catalog_format.MAX_CATALOG_BYTES == 16 * 1024**2
    raw = build_catalog(A, [PAPER], [B], relations=relations)
    assert json.loads(raw)["schema"] == schema
    assert hashlib.sha256(raw).hexdigest() == digest
    assert make_torrent(raw)[0] == infohash
    books, suggestions, extra = catalog_format.read_catalog(A, raw)
    assert build_catalog(A, books, suggestions, relations=extra) == raw


@pytest.mark.parametrize("raw,message", [
    (b"", "書誌目録の上限は16 MiBです。"),
    (b'{"a":1,"a":2}', "書誌目録の JSON を読み込めません。"),
    (b'{"schema":"unknown"}', "書誌目録の形式を確認してください。"),
    (build_catalog(B, []), "書誌目録の形式または発行者が一致しません。"),
])
def test_format_errors_reach_store_unchanged(store, raw, message):
    store.subscribe(A)
    for read in (lambda: catalog_format.read_catalog(A, raw), lambda: store.install(A, 1, H1, raw)):
        with pytest.raises(ValueError) as exc:
            read()
        assert str(exc.value) == message


def test_export_only_explicit_bibliography_and_stable_order():
    entry = dict(PAPER, files=[{"name": "private/path"}], status="paused",
                 magnet="magnet:?dn=private", archive={"path": "private"})
    other = {"id": "e" * 64, "title": "別の論文"}
    raw = build_catalog(A, [entry, other], [C, {"pubkey": B, "label": "機関"}])
    assert raw == build_catalog(A, [other, PAPER], [{"pubkey": B, "label": "機関"}, C])
    assert b"private" not in raw
    doc = json.loads(raw)
    assert doc["pubkey"] == A
    assert set(doc["items"][0]) == {"title", "authors", "abstract", "category", "license",
                                    "doi", "id", "sha256", "size"}
    with pytest.raises(ValueError):
        build_catalog(A, [entry, entry])
    with pytest.raises(ValueError):
        build_catalog(A, [entry], [A])


@pytest.mark.parametrize("change", [
    {"pubkey": B}, {"schema": "other"}, {"items": None}, {"recommendations": [B]},
    {"recommendations": [{"pubkey": A, "label": ""}]}, {"extra": 1},
])
def test_reject_unknown_schema_or_publisher(store, change):
    store.subscribe(A)
    doc = json.loads(build_catalog(A, [PAPER]))
    with pytest.raises(ValueError):
        store.install(A, 1, H1, json.dumps({**doc, **change}).encode())
    assert store.subscriptions()[0]["seq"] is None


@pytest.mark.parametrize("change", [
    {"id": "x" * 40}, {"sha256": "0"}, {"size": True}, {"size": -1}, {"size": 2**31 + 1},
    {"url": "private"}, {"title": ""}, {"doi": "x" * 201}, {"authors": [1]}, {"abstract": "\0"},
])
def test_reject_invalid_bibliography(store, change):
    store.subscribe(A)
    doc = json.loads(build_catalog(A, [PAPER]))
    doc["items"][0].update(change)
    with pytest.raises(ValueError):
        store.install(A, 0, H1, json.dumps(doc).encode())
    assert store.search()["total"] == 0


def test_malformed_and_out_of_bounds(store):
    store.subscribe(A)
    raw = build_catalog(A, [PAPER])
    for data in (b"", b"\xff", b'{"x":1,"x":2}', b"[" * 1600, b" " * (MAX_CATALOG_BYTES + 1)):
        with pytest.raises(ValueError):
            store.install(A, 0, H1, data)
    for seq in (-1, True, 2**63, 0.5):
        with pytest.raises(ValueError):
            store.install(A, seq, H1, raw)
    with pytest.raises(ValueError):
        store.install(A, 0, "1" * 64, raw)
    with pytest.raises(ValueError):
        store.subscribe(A.upper())
    for params in [dict(q="a" * 501), dict(limit=0), dict(limit=101), dict(offset=-1)]:
        with pytest.raises(ValueError):
            store.search(**params)


def test_atomic_updates_and_no_rollback_after_reopening(tmp_path):
    path = tmp_path / "catalog.sqlite3"
    first = build_catalog(A, [PAPER], [B])
    second = build_catalog(A, [dict(PAPER, title="Corrections")], [C])
    with closing(CatalogStore(path)) as catalog:
        with pytest.raises(ValueError):
            catalog.install(A, 1, H1, first)
        assert catalog.subscribe(A, "Lab")["seq"] is None
        assert catalog.install(A, 1, H1, first)
        assert not catalog.install(A, 1, H1, first)
        for seq, infohash, raw in ((0, H1, first), (1, H2, first), (1, H1, second), (2, H2, b"{")):
            with pytest.raises(ValueError):
                catalog.install(A, seq, infohash, raw)
        # 更新の途中で失敗した場合も FTS、書誌、紹介、世代を一緒にロールバックする。
        catalog.db.execute("""CREATE TEMP TRIGGER fail_install BEFORE UPDATE OF seq ON publishers
                             BEGIN SELECT RAISE(ABORT,'stopped'); END;""")
        with pytest.raises(sqlite3.IntegrityError, match="stopped"):
            catalog.install(A, 2, H2, second)
        assert catalog.search("分散書誌")["total"] == 1
        assert catalog.search("Corrections")["total"] == 0
        assert catalog.recommendations() == [{"pubkey": B, "label": "", "source": A}]
        assert catalog.unsubscribe(A)
        assert not catalog.unsubscribe(A)
        assert not catalog.subscriptions() and not catalog.recommendations()
        assert not catalog.search()["items"]
        with pytest.raises(KeyError):
            catalog.get(PAPER["id"])
        with pytest.raises(ValueError):
            catalog.install(A, 2, H2, second)
    with closing(CatalogStore(path)) as catalog:
        assert catalog.subscribe(A)["seq"] == 1
        with pytest.raises(ValueError):
            catalog.install(A, 0, H1, first)
        assert catalog.install(A, 2, H2, second)
        assert catalog.search("Corrections")["total"] == 1
        assert catalog.search("分散書誌")["total"] == 0
        assert catalog.recommendations() == [{"pubkey": C, "label": "", "source": A}]
        assert catalog.install(A, 3, H2, second)
        assert catalog.get(PAPER["id"], A)["catalog_seq"] == 3
        catalog.subscribe(C)
        assert not catalog.recommendations()
        assert catalog.install(A, 4, H1, build_catalog(A, []))
        assert catalog.search()["total"] == 0


def test_fts_literal_search_and_local_refresh(store):
    other = {"id": "f" * 40, "title": '100% _ A"B : * ( )', "authors": "Straße"}
    assert store.replace_local([PAPER, other])
    assert not store.replace_local([other, dict(PAPER, peers=15)])
    for q in ("書誌検", "誌", "転送", "test 検証", "ＬＡＢ", "10.1234/p2p.1", "doi:10.1234/P2P.1",
              PAPER["id"][:8], PAPER["sha256"], "https://doi.org/10.1234/P2P.1"):
        assert store.search_local_ids(q) == [PAPER["id"]]
    for q in ('a"b', "100%", "_", "*", "STRASSE", 'A"B'):
        assert store.search_local_ids(q) == [other["id"]]
    assert store.search('NOT OR NEAR("missing")')["total"] == 0
    assert store.search("", 1, 1)["items"][0]["id"] == other["id"]
    assert store.search("", 1, 2) == {"items": [], "limit": 1, "offset": 2, "total": 2}
    assert store.replace_local([dict(other, title="Revised")])
    assert not store.search_local_ids("100%") and not store.search_local_ids("書誌")
    assert store.search_local_ids("revised") == [other["id"]]


def test_dedup_transitive_and_source_switch(store):
    first = dict(PAPER, id="e" * 40, doi="doi: 10.1234/p2p.1", sha256="a" * 64, title="Updated")
    last = dict(PAPER, id="c" * 64, doi="", sha256=first["sha256"], title="海洋生物")
    store.replace_local([PAPER])
    store.subscribe(A)
    store.subscribe(B)
    store.install(A, 1, H1, build_catalog(A, [first]))
    store.install(B, 1, H2, build_catalog(B, [last]))
    assert store.search()["total"] == 1
    hit = store.search("海洋生物")["items"][0]
    assert hit["id"] == last["id"] and hit["pubkey"] == B
    assert hit["sources"] == ["local", A, B]
    assert not store.search_local_ids("海洋生物")
    assert len(store.get(first["id"], A)["variants"]) == 3
    with pytest.raises(KeyError):
        store.get(first["id"], B)
    store.unsubscribe(A)
    assert store.search()["total"] == 2
    assert store.get(last["id"])["sources"] == [B]
    store.subscribe(A)
    assert store.search()["total"] == 1
    store.install(A, 2, H2, build_catalog(A, []))
    assert store.search()["total"] == 2
    store.install(A, 3, H1, build_catalog(A, [dict(last, title="Another claim", sha256="", doi="")]))
    assert store.get(last["id"], A)["title"] == "Another claim"
    assert store.get(last["id"], B)["title"] == "海洋生物"
    assert len(store.get(last["id"])["variants"]) == 2


def test_search_and_get_select_same_publisher_for_shared_id(store):
    store.subscribe(A, "Lab")
    store.install(A, 1, H1, build_catalog(A, [dict(PAPER, title="Revision")]))
    store.replace_local([PAPER])
    local = store.get(PAPER["id"])
    remote = store.get(PAPER["id"], A)
    assert local["pubkey"] == "local"
    assert remote["pubkey"] == A and remote["source_label"] == "Lab"
    assert remote["catalog_infohash"] == H1 and remote["catalog_seq"] == 1
    assert local["sources"] == remote["sources"] == ["local", A]
    assert local["variants"] == remote["variants"]
    assert store.search()["items"] == [local]
    assert store.search("Revision")["items"] == [remote]


def test_concurrent_editions(store):
    store.subscribe(A)

    def install(seq):
        try:
            store.install(A, seq, f"{seq:040x}", build_catalog(A, [dict(PAPER, title=f"Edition {seq}")]))
        except ValueError as exc:
            assert "古い目録" in str(exc)
        hit = store.search()["items"][0]
        assert hit["title"] == f"Edition {hit['catalog_seq']}"

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(install, [3, 1, 4, 5, 2, 13, 8]))
    assert store.get(PAPER["id"])["title"] == "Edition 13"
