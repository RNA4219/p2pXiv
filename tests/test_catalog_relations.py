"""版・引用・査読の正規化と、目録置換時の出典分離をメモリー内で検証する。"""
import json
import sqlite3
from contextlib import closing

import pytest

import catalog_relations as rel
from catalog_store import CatalogStore, build_catalog
from catalog_transfer import make_torrent


A, B, C = "1" * 40, "2" * 64, "3" * 40
P, Q = "a" * 64, "b" * 64
NOTE = {"kind": "review", "text": "再現条件を確認中"}
REPORT = {"kind": "verification", "text": "1行目\n2行目"}


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE publishers(pubkey TEXT PRIMARY KEY, enabled INTEGER NOT NULL);
        """ + rel.SCHEMA_SQL)
        conn.executescript(rel.SCHEMA_SQL)
        conn.executemany("INSERT INTO publishers VALUES(?,1)", [(P,), (Q,)])
        conn.commit()
        yield conn


def test_deterministic_normalization():
    items = [
        {"id": B, "version": 5, "previous": A, "cites": [C, A],
         "reviews": [{"kind": "verification", "text": " 1行目\r\n2行目 "}, NOTE]},
        {"id": A},
    ]
    normalized = rel.validate(items, {A, B})
    assert normalized == [
        {"id": A, "previous": "", "cites": [], "reviews": []},
        {"id": B, "version": 5, "previous": A, "cites": [A, C], "reviews": [NOTE, REPORT]},
    ]
    assert items[0]["cites"] == [C, A]
    assert rel.validate(items[::-1], {A, B}) == rel.validate(normalized, {A, B}) == normalized
    assert rel.validate([], set()) == []


@pytest.mark.parametrize("bad", [
    None, {}, ["x"], [{}], [{"id": C}], [{"id": A}, {"id": A}],
    [{"id": A, "extra": 1}], [{"id": A, "version": False}], [{"id": A, "version": 1.0}],
    [{"id": A, "version": 0}], [{"id": A, "version": 2**31}],
    [{"id": A, "previous": A}], [{"id": A, "previous": None}], [{"id": A, "previous": "abcd"}],
    [{"id": A, "previous": B, "version": 1}],
    [{"id": A, "previous": B}, {"id": B, "previous": A}],
    [{"id": A, "version": 7}, {"id": B, "previous": A, "version": 7}],
    [{"id": A, "cites": B}], [{"id": A, "cites": [B, B]}], [{"id": A, "cites": [A]}],
    [{"id": A, "cites": [None]}], [{"id": A, "cites": ["a" * 41]}],
    [{"id": A, "cites": ["F" * 40]}], [{"id": A, "cites": [B] * (rel.MAX_CITES + 1)}],
    [{"id": A, "reviews": "ok"}], [{"id": A, "reviews": [NOTE, NOTE]}],
    [{"id": A, "reviews": [NOTE, dict(NOTE, text=NOTE["text"] + " ")]}],
    [{"id": A, "reviews": [NOTE] * (rel.MAX_REVIEWS + 1)}],
    [{"id": A, "reviews": [dict(NOTE, path="location")]}],
    [{"id": A, "reviews": [dict(NOTE, kind="truth")]}],
    [{"id": A, "reviews": [dict(NOTE, text=None)]}],
    [{"id": A, "reviews": [dict(NOTE, text=" \n\t")]}],
    [{"id": A, "reviews": [dict(NOTE, text="a\x00b")]}],
    [{"id": A, "reviews": [dict(NOTE, text="a" * (rel.MAX_TEXT + 1))]}],
])
def test_reject_invalid_relations(bad):
    with pytest.raises(ValueError):
        rel.validate(bad, {A, B})


@pytest.mark.parametrize("name", ["MAX_RELATIONS", "MAX_EDGES", "MAX_NOTES", "MAX_TEXT_BYTES"])
def test_catalog_wide_limits(name, monkeypatch):
    monkeypatch.setattr(rel, name, 1)
    with pytest.raises(ValueError):
        rel.validate([{"id": item, "cites": [C], "reviews": [NOTE]} for item in (A, B)], {A, B})


def test_long_chains_and_indirect_cycles():
    ids = [f"{i:040x}" for i in range(1200)]
    rows = [{"id": key, "previous": prev} for key, prev in zip(ids, ids[1:] + [""])]
    assert len(rel.validate(rows, set(ids))) == len(ids)
    rows[0]["version"] = 2
    with pytest.raises(ValueError, match="前版"):
        rel.validate(rows, set(ids))
    rows[-1]["previous"] = ids[0]
    with pytest.raises(ValueError, match="循環"):
        rel.validate(rows, set(ids))


def test_direct_edges_preserve_provenance_and_conflicts(db):
    db.row_factory = sqlite3.Row
    with db:
        rel.replace(db, P, rel.validate([{
            "id": B, "previous": A, "version": 2, "cites": [C], "reviews": [NOTE, REPORT]
        }], {B}))
        rel.replace(db, Q, rel.validate([{
            "id": B, "previous": C, "cites": [C], "reviews": [dict(NOTE, text="異なる意見")]
        }], {B}))
    result = rel.lookup(db, B)
    assert json.loads(json.dumps(result)) == result
    assert result["versions"] == [
        {"pubkey": P, "version": 2, "previous": A}, {"pubkey": Q, "version": None, "previous": C},
    ]
    assert result["cites"] == [{"pubkey": P, "id": C}, {"pubkey": Q, "id": C}]
    assert result["reviews"] == [
        {"pubkey": P, **NOTE}, {"pubkey": P, **REPORT}, {"pubkey": Q, **dict(NOTE, text="異なる意見")},
    ]
    assert result["truncated"] is False
    assert rel.lookup(db, A)["next_versions"] == [{"pubkey": P, "id": B, "version": 2}]
    assert rel.lookup(db, C)["cited_by"] == [{"pubkey": P, "id": B}, {"pubkey": Q, "id": B}]
    db.execute("UPDATE publishers SET enabled=0 WHERE pubkey=?", (Q,))
    assert len(rel.lookup(db, B)["reviews"]) == 2
    assert len(rel.lookup(db, C)["cited_by"]) == 1
    assert rel.lookup(db, C)["next_versions"] == []
    with pytest.raises(ValueError):
        rel.lookup(db, "bad")


def test_replacement_is_atomic_and_scoped(db):
    rows = rel.validate([{"id": B, "version": 2, "previous": A, "cites": [C], "reviews": [NOTE]}], {B})
    with db:
        rel.replace(db, P, rows)
        rel.replace(db, Q, rows)
    before = rel.lookup(db, B)
    with pytest.raises(RuntimeError), db:
        db.execute("BEGIN IMMEDIATE")
        rel.replace(db, P, [])
        assert len(rel.lookup(db, B)["versions"]) == 1
        raise RuntimeError("目録本体の更新失敗")
    assert rel.lookup(db, B) == before
    with db:
        rel.replace(db, P, [])
    for key in ("versions", "cites", "reviews"):
        assert [row["pubkey"] for row in rel.lookup(db, B)[key]] == [Q]


def test_bounded_results_and_plain_text(db):
    ids = [f"{i:040x}" for i in range(rel.RESULT_LIMIT + 1)]
    text = "<b>文字列</b> は本文であり、命令ではありません。"
    rows = [{"id": key, "cites": [C], "reviews": [dict(NOTE, text=text)]} for key in ids]
    with db:
        rel.replace(db, P, rel.validate(rows, set(ids)))
    result = rel.lookup(db, C)
    assert result["truncated"] is True
    assert [edge["id"] for edge in result["cited_by"]] == ids[:-1]
    assert rel.lookup(db, ids[0])["reviews"][0]["text"] == text


def test_v1_v2_interoperability_and_failed_update(tmp_path):
    path = tmp_path / "catalog.sqlite3"
    books = [{"id": A, "title": "合成書誌"}]
    optional = [{"id": A, "cites": [B], "reviews": [REPORT]}]
    legacy = build_catalog(P, books)
    assert legacy == build_catalog(P, books, relations=[])
    assert json.loads(legacy)["schema"] == "p2pxiv-catalog-v1" and b'"relations"' not in legacy
    extended = build_catalog(P, books, relations=optional)
    assert json.loads(extended)["schema"] == "p2pxiv-catalog-v2"
    with closing(CatalogStore(path)) as catalog:
        catalog.subscribe(P)
        catalog.install(P, 1, make_torrent(extended)[0], extended)
        assert catalog.relations(B)["cited_by"] == [{"pubkey": P, "id": A}]
        invalid = json.dumps({**json.loads(extended), "relations": [{"id": C}]}).encode()
        with pytest.raises(ValueError):
            catalog.install(P, 2, make_torrent(invalid)[0], invalid)
        assert catalog.relations(A)["reviews"] == [{"pubkey": P, **REPORT}]
    with closing(CatalogStore(path)) as catalog:
        assert catalog.relations(A)["reviews"] == [{"pubkey": P, **REPORT}]
        catalog.install(P, 2, make_torrent(legacy)[0], legacy)
        assert not catalog.relations(A)["reviews"]
        assert not catalog.relations(B)["cited_by"]
