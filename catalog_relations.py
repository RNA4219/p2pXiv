"""署名付き目録に発行者が明示した版・引用・査読の主張を、出典別に保持する。"""
from __future__ import annotations

import re
import sqlite3

MAX_RELATIONS = 12_000
MAX_CITES = 512
MAX_EDGES = 65_536
MAX_REVIEWS = 16
MAX_NOTES = 4096
MAX_TEXT = 4000
MAX_TEXT_BYTES = 2 * 1024 * 1024
RESULT_LIMIT = 100
_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_FIELDS = {"id", "version", "previous", "cites", "reviews"}


def _paper(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("論文 ID は小文字の16進数40桁または64桁で指定してください。")
    return value


def _review(value):
    if (not isinstance(value, dict) or value.keys() != {"kind", "text"}
            or value["kind"] not in ("review", "verification")):
        raise ValueError("査読・検証記録の種類または項目が不正です。")
    text = value["text"]
    if not isinstance(text, str) or len(text) > MAX_TEXT or _CONTROLS.search(text) or not text.strip():
        raise ValueError("査読・検証記録には空白以外の文字を含む4,000文字以内の本文が必要です。")
    return value["kind"], text.replace("\r\n", "\n").replace("\r", "\n").strip()


def _check_versions(rows):
    # 長い版履歴も再帰なしで検査する。未記入の版番号を発行者の主張として補完しない。
    minimum = {}
    for start in rows:
        path = {}
        key = start
        while key in rows and key not in minimum:
            if key in path:
                raise ValueError("論文の版履歴に循環があります。")
            path[key] = rows[key]
            key = rows[key]["previous"]
        # 目録外の前版にも少なくとも1つの版がある。
        lower = minimum.get(key, 1 if key else 0)
        for paper in reversed(path):
            version = path[paper].get("version", lower + 1)
            if version <= lower:
                raise ValueError("版番号は前版より大きな番号を指定してください。")
            minimum[paper] = lower = version


def validate(relations, ids: set[str]) -> list[dict]:
    """順序によらず同じ署名対象となるように正規化する。掲載 ID は呼び出し元が渡す。"""
    if not isinstance(relations, list) or len(relations) > MAX_RELATIONS:
        raise ValueError("論文の関係は12,000件以内のリストで指定してください。")
    rows = {}
    edges = notes = text_bytes = 0
    for relation in relations:
        if not isinstance(relation, dict) or not relation.keys() <= _FIELDS:
            raise ValueError("論文の関係に未定義の項目があります。")
        key = _paper(relation.get("id"))
        if key not in ids or key in rows:
            raise ValueError("掲載した論文の ID を重複なく指定してください。")
        previous = relation.get("previous", "")
        if previous != "":
            _paper(previous)
        row = {"id": key, "previous": previous}
        if "version" in relation:
            version = relation["version"]
            if type(version) is not int or not 1 <= version <= 2**31 - 1:
                raise ValueError("論文の版番号は1〜2147483647の整数で指定してください。")
            row["version"] = version
        cites = relation.get("cites", [])
        reviews = relation.get("reviews", [])
        if not isinstance(cites, list) or len(cites) > MAX_CITES:
            raise ValueError("引用先は論文ごとに512件以内のリストで指定してください。")
        if not isinstance(reviews, list) or len(reviews) > MAX_REVIEWS:
            raise ValueError("査読・検証記録は論文ごとに16件以内のリストで指定してください。")
        edges += len(cites)
        notes += len(reviews)
        if edges > MAX_EDGES or notes > MAX_NOTES:
            raise ValueError("目録全体の引用または査読・検証記録の件数が上限を超えています。")
        targets = {_paper(item) for item in cites}
        if key == previous or key in targets or len(targets) != len(cites):
            raise ValueError("論文の自己参照や同じ引用先の重複は指定できません。")
        records = {_review(item) for item in reviews}
        if len(records) != len(reviews):
            raise ValueError("同一の査読・検証記録が重複しています。")
        text_bytes += sum(len(text.encode("utf-8")) for _, text in records)
        if text_bytes > MAX_TEXT_BYTES:
            raise ValueError("目録全体の査読・検証本文は UTF-8 で2 MiB以内にしてください。")
        row["cites"] = sorted(targets)
        row["reviews"] = [{"kind": kind, "text": text} for kind, text in sorted(records)]
        rows[key] = row
    _check_versions(rows)
    return [rows[key] for key in sorted(rows)]


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS catalog_versions (
    pubkey TEXT NOT NULL REFERENCES publishers(pubkey), id TEXT NOT NULL,
    version INTEGER, previous TEXT NOT NULL, PRIMARY KEY(pubkey,id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS versions_by_id ON catalog_versions(id,pubkey);
CREATE INDEX IF NOT EXISTS versions_by_previous ON catalog_versions(previous,pubkey,id);
CREATE TABLE IF NOT EXISTS catalog_citations (
    pubkey TEXT NOT NULL REFERENCES publishers(pubkey), id TEXT NOT NULL, target TEXT NOT NULL,
    PRIMARY KEY(pubkey,id,target)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS citations_by_id ON catalog_citations(id,pubkey,target);
CREATE INDEX IF NOT EXISTS citations_by_target ON catalog_citations(target,pubkey,id);
CREATE TABLE IF NOT EXISTS catalog_reviews (
    pubkey TEXT NOT NULL REFERENCES publishers(pubkey), id TEXT NOT NULL, ordinal INTEGER NOT NULL,
    kind TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(pubkey,id,ordinal)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS reviews_by_id ON catalog_reviews(id,pubkey,ordinal);
"""


def replace(db: sqlite3.Connection, pubkey: str, relations: list[dict]) -> None:
    """validate 済みの同一発行者の関係だけを、目録本体と同じトランザクションで差し替える。"""
    db.execute("DELETE FROM catalog_versions WHERE pubkey=?", (pubkey,))
    db.execute("DELETE FROM catalog_citations WHERE pubkey=?", (pubkey,))
    db.execute("DELETE FROM catalog_reviews WHERE pubkey=?", (pubkey,))
    db.executemany("INSERT INTO catalog_versions(pubkey,id,version,previous) VALUES(?,?,?,?)", (
        (pubkey, row["id"], row.get("version"), row["previous"])
        for row in relations if "version" in row or row["previous"]
    ))
    db.executemany("INSERT INTO catalog_citations(pubkey,id,target) VALUES(?,?,?)", (
        (pubkey, row["id"], target) for row in relations for target in row["cites"]
    ))
    db.executemany("INSERT INTO catalog_reviews(pubkey,id,ordinal,kind,body) VALUES(?,?,?,?,?)", (
        (pubkey, row["id"], i, note["kind"], note["text"])
        for row in relations for i, note in enumerate(row["reviews"])
    ))


def lookup(db: sqlite3.Connection, paper_id: str) -> dict:
    """購読中の各発行者が述べた直接の関係だけを返す。論文や検証結果の真偽は判定しない。"""
    result = {"id": _paper(paper_id), "truncated": False}
    queries = {
        "versions": """SELECT v.pubkey,v.version,v.previous FROM catalog_versions v
                       JOIN publishers p USING(pubkey) WHERE v.id=? AND p.enabled=1 ORDER BY v.pubkey""",
        "next_versions": """SELECT v.pubkey,v.id,v.version FROM catalog_versions v
                            JOIN publishers p USING(pubkey) WHERE v.previous=? AND p.enabled=1
                            ORDER BY v.pubkey,v.id""",
        "cites": """SELECT c.pubkey,c.target AS id FROM catalog_citations c JOIN publishers p USING(pubkey)
                    WHERE c.id=? AND p.enabled=1 ORDER BY c.pubkey,c.target""",
        "cited_by": """SELECT c.pubkey,c.id FROM catalog_citations c JOIN publishers p USING(pubkey)
                       WHERE c.target=? AND p.enabled=1 ORDER BY c.pubkey,c.id""",
        "reviews": """SELECT r.pubkey,r.kind,r.body AS text FROM catalog_reviews r JOIN publishers p USING(pubkey)
                      WHERE r.id=? AND p.enabled=1 ORDER BY r.pubkey,r.ordinal""",
    }
    for name, sql in queries.items():
        cursor = db.execute(sql + " LIMIT ?", (paper_id, RESULT_LIMIT + 1))
        fields = [column[0] for column in cursor.description]
        rows = [dict(zip(fields, row)) for row in cursor]
        result["truncated"] |= len(rows) > RESULT_LIMIT
        result[name] = rows[:RESULT_LIMIT]
    return result
