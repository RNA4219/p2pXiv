"""配布用の書誌目録と、購読中の目録・端末内の論文をまとめる検索索引。"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import unicodedata
from contextlib import contextmanager
from pathlib import Path

import catalog_relations
from metainfo import LIMITS, MAX_DATA

MAX_CATALOG_BYTES = 16 * 1024**2
SCHEMA = "p2pxiv-catalog-v1"
EXTENDED_SCHEMA = "p2pxiv-catalog-v2"
LOCAL = "local"
_BOOK_FIELDS = {"id", "sha256", "size", *LIMITS}
_HEX64 = re.compile(r"[0-9a-f]{64}")
_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_DOI_PREFIX = re.compile(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)")


def _pubkey(value):
    if not isinstance(value, str) or not _HEX64.fullmatch(value):
        raise ValueError("発行者の公開鍵は小文字の16進数64桁で指定してください。")
    return value


def _text(value, limit):
    if not isinstance(value, str) or len(value) > limit or "\0" in value:
        raise ValueError("書誌項目の形式または長さを確認してください。")
    value.encode("utf-8")
    return value.strip()


def _book(item, *, strict=False):
    # 配布するのは書誌の許可項目だけ。端末のパス、トラッカー、転送状況などは複製しない。
    if not isinstance(item, dict) or (strict and item.keys() != _BOOK_FIELDS):
        raise ValueError("目録の書誌項目を確認してください。")
    key, digest, size = item.get("id"), item.get("sha256", ""), item.get("size", 0)
    if not isinstance(key, str) or not _ID.fullmatch(key):
        raise ValueError("論文 ID を確認してください。")
    if not isinstance(digest, str) or (digest and not _HEX64.fullmatch(digest)):
        raise ValueError("論文の SHA-256 を確認してください。")
    if type(size) is not int or not 0 <= size <= MAX_DATA:
        raise ValueError("論文のサイズを確認してください。")
    fields = {name: _text(item.get(name, ""), limit) for name, limit in LIMITS.items()}
    if strict and not fields["title"]:
        raise ValueError("目録の題名がありません。")
    fields["title"] = fields["title"] or key
    return dict(fields, id=key, sha256=digest, size=size)


def _books(items, *, strict=False):
    books = [_book(item, strict=strict) for item in items]
    if len({book["id"] for book in books}) != len(books):
        raise ValueError("同じ論文 ID が目録内に重複しています。")
    return sorted(books, key=lambda b: b["id"])


def _referrals(source, suggestions, *, strict=False):
    referrals = {}
    for item in suggestions:
        if not strict and isinstance(item, str):
            item = {"pubkey": item}
        if not isinstance(item, dict) or (strict and item.keys() != {"pubkey", "label"}):
            raise ValueError("紹介先の形式を確認してください。")
        key = _pubkey(item.get("pubkey"))
        if key == source or key in referrals or len(referrals) >= 128:
            raise ValueError("目録の紹介先は発行者自身を除き、重複なく128件まで指定してください。")
        referrals[key] = _text(item.get("label", ""), 120)
    return [{"pubkey": key, "label": referrals[key]} for key in sorted(referrals)]


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def build_catalog(pubkey, items, recommendations=(), *, relations=None) -> bytes:
    """呼び出し側が公開を許可した論文のみを渡す。同じ入力集合なら同一のバイト列を返す。"""
    body = dict(schema=SCHEMA, pubkey=_pubkey(pubkey), items=_books(items),
                recommendations=_referrals(pubkey, recommendations))
    if relations is not None:
        extra = catalog_relations.validate(relations, {item["id"] for item in body["items"]})
        if extra:
            body.update(schema=EXTENDED_SCHEMA, relations=extra)
    raw = _json(body).encode("utf-8")
    if len(raw) > MAX_CATALOG_BYTES:
        raise ValueError("書誌目録の上限は16 MiBです。")
    return raw


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("目録の JSON キーが重複しています。")
    return obj


def _read_catalog(pubkey, raw):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_CATALOG_BYTES:
        raise ValueError("書誌目録の上限は16 MiBです。")
    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except (UnicodeError, ValueError, RecursionError):
        raise ValueError("書誌目録の JSON を読み込めません。") from None
    if not isinstance(body, dict) or body.get("schema") not in (SCHEMA, EXTENDED_SCHEMA):
        raise ValueError("書誌目録の形式を確認してください。")
    fields = {"schema", "pubkey", "items", "recommendations"}
    if body["schema"] == EXTENDED_SCHEMA:
        fields.add("relations")
    if (body.keys() != fields or body["pubkey"] != pubkey
            or not isinstance(body["items"], list) or not isinstance(body["recommendations"], list)):
        raise ValueError("書誌目録の形式または発行者が一致しません。")
    books = _books(body["items"], strict=True)
    relations = catalog_relations.validate(body.get("relations", []), {b["id"] for b in books})
    return books, _referrals(pubkey, body["recommendations"], strict=True), relations


def _fold(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _doi(value):
    value = _DOI_PREFIX.sub("", _fold(value))
    # 未入力や「なし」などが複数の論文を結びつけないようにする。
    return value if re.fullmatch(r"10\.[0-9]{4,9}/\S+", value) else ""


_DDL = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS publishers (
    pubkey TEXT PRIMARY KEY, label TEXT NOT NULL, enabled INTEGER NOT NULL,
    seq INTEGER, infohash TEXT NOT NULL DEFAULT '', digest TEXT NOT NULL DEFAULT ''
);
INSERT OR IGNORE INTO publishers(pubkey,label,enabled) VALUES('local','',1);
CREATE TABLE IF NOT EXISTS catalog_snapshot (
    pubkey TEXT PRIMARY KEY REFERENCES publishers(pubkey), signature TEXT NOT NULL,
    raw BLOB NOT NULL, source TEXT NOT NULL CHECK(source IN ('manual','dht'))
);
CREATE TABLE IF NOT EXISTS replica_policy (
    pubkey TEXT PRIMARY KEY REFERENCES publishers(pubkey),
    network TEXT NOT NULL CHECK(network IN ('local','public'))
);
CREATE TABLE IF NOT EXISTS referrals (
    source TEXT NOT NULL REFERENCES publishers(pubkey), pubkey TEXT NOT NULL, label TEXT NOT NULL,
    PRIMARY KEY(source,pubkey)
);
CREATE TABLE IF NOT EXISTS entries (
    rid INTEGER PRIMARY KEY, pubkey TEXT NOT NULL REFERENCES publishers(pubkey),
    id TEXT NOT NULL, sha256 TEXT NOT NULL, doi TEXT NOT NULL, body TEXT NOT NULL,
    terms TEXT NOT NULL, gid INTEGER, UNIQUE(pubkey,id)
);
CREATE INDEX IF NOT EXISTS entry_id ON entries(id);
CREATE INDEX IF NOT EXISTS entry_sha ON entries(sha256) WHERE sha256<>'';
CREATE INDEX IF NOT EXISTS entry_doi ON entries(doi) WHERE doi<>'';
CREATE INDEX IF NOT EXISTS entry_group ON entries(gid);
CREATE VIRTUAL TABLE IF NOT EXISTS catalog_fts USING fts5(
    terms, content='entries', content_rowid='rid', tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS add_terms AFTER INSERT ON entries BEGIN
    INSERT INTO catalog_fts(rowid,terms) VALUES(new.rid,new.terms);
END;
CREATE TRIGGER IF NOT EXISTS remove_terms AFTER DELETE ON entries BEGIN
    INSERT INTO catalog_fts(catalog_fts,rowid,terms) VALUES('delete',old.rid,old.terms);
END;
CREATE TEMP TABLE affected(gid INTEGER PRIMARY KEY);
"""


class CatalogStore:
    """共有 SQLite 接続への並行操作を直列化し、発行者ごとに目録全体を置換する。"""

    def __init__(self, path: Path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.executescript(_DDL + catalog_relations.SCHEMA_SQL)
        except Exception:
            self.db.close()
            raise

    def close(self):
        with self.lock:
            self.db.close()

    @contextmanager
    def _write(self):
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("DELETE FROM affected")
            yield

    def subscribe(self, pubkey, label=""):
        key = _pubkey(pubkey)
        with self._write():
            self.db.execute("""
                INSERT INTO publishers(pubkey,label,enabled) VALUES(?,?,1)
                ON CONFLICT(pubkey) DO UPDATE SET label=excluded.label, enabled=1
            """, (key, _text(label, 120)))
            self._regroup(key)
            return dict(self.db.execute(
                "SELECT pubkey,label,seq,infohash FROM publishers WHERE pubkey=?", (key,)
            ).fetchone())

    def unsubscribe(self, pubkey):
        with self._write():
            row = self.db.execute("UPDATE publishers SET enabled=0 WHERE pubkey=? AND enabled=1",
                                  (_pubkey(pubkey),))
            if not row.rowcount:
                return False
            self.db.execute("DELETE FROM replica_policy WHERE pubkey=?", (pubkey,))
            self.db.execute("DELETE FROM catalog_snapshot WHERE pubkey=?", (pubkey,))
            # 既知の世代は保持する。解除した発行者を経由する同一性の連鎖も解消する。
            self._regroup(pubkey)
            return True

    def subscriptions(self):
        with self.lock:
            return [dict(row) for row in self.db.execute("""
                SELECT pubkey,label,seq,infohash FROM publishers
                WHERE enabled=1 AND pubkey<>'local' ORDER BY label,pubkey
            """)]

    def policies(self, network):
        with self.lock:
            return [row[0] for row in self.db.execute("""
                SELECT pubkey FROM replica_policy JOIN publishers USING(pubkey)
                WHERE enabled=1 AND network=? ORDER BY pubkey
            """, (network,))]

    def set_policy(self, pubkey, network, enabled):
        with self._write():
            if enabled:
                self.db.execute("INSERT OR REPLACE INTO replica_policy VALUES(?,?)", (_pubkey(pubkey), network))
            else:
                self.db.execute("DELETE FROM replica_policy WHERE pubkey=?", (_pubkey(pubkey),))

    def sources(self):
        with self.lock:
            return dict(self.db.execute("SELECT pubkey,source FROM catalog_snapshot"))

    def snapshot(self, pubkey):
        with self.lock:
            return self.db.execute("""
                SELECT seq,infohash,signature,raw,digest FROM publishers JOIN catalog_snapshot USING(pubkey)
                WHERE enabled=1 AND pubkey=?
            """, (_pubkey(pubkey),)).fetchone()

    def recommendations(self):
        with self.lock:
            return [dict(row) for row in self.db.execute("""
                SELECT r.pubkey,r.label,r.source FROM referrals r
                JOIN publishers p ON p.pubkey=r.source AND p.enabled=1
                WHERE NOT EXISTS (SELECT 1 FROM publishers known WHERE known.pubkey=r.pubkey)
                ORDER BY r.pubkey,r.source
            """)]

    def _replace(self, pubkey, items):
        # 同じ書誌は索引に残し、更新された行だけ FTS5 に反映する。
        pending = {book["id"]: (book, _json(book)) for book in items}
        removed = []
        for rid, key, body, gid in self.db.execute(
                "SELECT rid,id,body,gid FROM entries WHERE pubkey=?", (pubkey,)):
            if key in pending and pending[key][1] == body:
                del pending[key]
            else:
                removed.append((rid, gid))
        if not pending and not removed:
            return
        self.db.executemany("INSERT OR IGNORE INTO affected VALUES(?)", ((gid,) for _, gid in removed))
        self.db.executemany("DELETE FROM entries WHERE rid=?", ((rid,) for rid, _ in removed))
        self.db.executemany("""
            INSERT INTO entries(pubkey,id,sha256,doi,body,terms) VALUES(?,?,?,?,?,?)
        """, ((pubkey, b["id"], b["sha256"], _doi(b["doi"]), body,
               "\n".join(_fold(b[k]) for k in (*LIMITS, "id", "sha256"))) for b, body in pending.values()))
        self._regroup(pubkey, only_new=True)

    def _regroup(self, pubkey, *, only_new=False):
        """旧グループと更新した目録に直接重なるグループに絞り、同一性の推移閉包を再計算する。"""
        changed = "AND gid IS NULL" if only_new else ""
        for field in ("id", "sha256", "doi"):
            self.db.execute(f"""
                INSERT OR IGNORE INTO affected
                SELECT gid FROM entries WHERE gid IS NOT NULL AND {field}<>'' AND {field} IN (
                    SELECT {field} FROM entries WHERE pubkey=? AND {field}<>'' {changed}
                )
            """, (pubkey,))
        self.db.execute("INSERT OR IGNORE INTO affected SELECT rid FROM entries WHERE gid IS NULL")
        self.db.execute("UPDATE entries SET gid=rid WHERE gid IS NULL")

        roots, seen = {}, {}

        def find(x):
            while roots[x] != x:
                roots[x] = roots[roots[x]]
                x = roots[x]
            return x

        rows = self.db.execute("""
            SELECT rid,id,sha256,doi FROM entries e JOIN publishers p USING(pubkey)
            WHERE e.gid IN (SELECT gid FROM affected) AND p.enabled=1
        """)
        for rid, key, digest, doi in rows:
            roots[rid] = rid
            for field, value in enumerate((key, digest, doi)):
                if value:
                    other = seen.setdefault((field, value), rid)
                    roots[find(other)] = find(rid)
        self.db.executemany("UPDATE entries SET gid=? WHERE rid=?", ((find(rid), rid) for rid in roots))

    def install(self, pubkey, seq, infohash, raw: bytes, *, signature=None, source=None) -> bool:
        """通信層で署名と torrent の照合を済ませた目録を取り込む。"""
        _pubkey(pubkey)
        if type(seq) is not int or not 0 <= seq < 2**63:
            raise ValueError("目録のシーケンス番号が不正です。")
        if not isinstance(infohash, str) or not re.fullmatch(r"[0-9a-f]{40}", infohash):
            raise ValueError("目録の info hash が不正です。")
        items, referrals, relations = _read_catalog(pubkey, raw)
        digest = hashlib.sha256(raw).hexdigest()
        with self._write():
            old = self.db.execute(
                "SELECT seq,infohash,digest FROM publishers WHERE pubkey=? AND enabled=1", (pubkey,)
            ).fetchone()
            if not old:
                raise ValueError("購読中の発行者ではありません。")
            same = seq == old["seq"]
            if old["seq"] is not None:
                if seq < old["seq"]:
                    raise ValueError("古い目録は採用できません。")
                if seq == old["seq"]:
                    if infohash != old["infohash"] or digest != old["digest"]:
                        raise ValueError("同じシーケンス番号で目録の内容が変わっています。")
                    if signature is None:
                        return False
            # 書誌、署名済みの元データ、版を同じトランザクションで置き換える。
            if signature is not None:
                self.db.execute("INSERT OR REPLACE INTO catalog_snapshot VALUES (?,?,?,?)",
                                (pubkey, signature, raw, source))
            else:
                self.db.execute("DELETE FROM catalog_snapshot WHERE pubkey=?", (pubkey,))
            if same:
                return False
            if digest != old["digest"]:
                self._replace(pubkey, items)
                catalog_relations.replace(self.db, pubkey, relations)
                self.db.execute("DELETE FROM referrals WHERE source=?", (pubkey,))
                self.db.executemany("INSERT INTO referrals(source,pubkey,label) VALUES(?,?,?)",
                                    ((pubkey, item["pubkey"], item["label"]) for item in referrals))
            self.db.execute("UPDATE publishers SET seq=?,infohash=?,digest=? WHERE pubkey=?",
                            (seq, infohash, digest, pubkey))
            return True

    def relations(self, paper_id):
        with self.lock:
            return catalog_relations.lookup(self.db, paper_id)

    def replace_local(self, items) -> bool:
        books = _books(items)
        digest = hashlib.sha256(_json(books).encode("utf-8")).hexdigest()
        with self._write():
            if self.db.execute("SELECT digest FROM publishers WHERE pubkey='local'").fetchone()[0] == digest:
                return False
            self._replace(LOCAL, books)
            self.db.execute("UPDATE publishers SET digest=? WHERE pubkey='local'", (digest,))
            return True

    @staticmethod
    def _matches(q):
        # FTS 構文を利用者には解釈させない。3文字未満だけは trigram を使えない。
        query = _text(q, 500)
        terms = (_doi(query) or _fold(query)).split()
        long = ['"' + term.replace('"', '""') + '"' for term in terms if len(term) >= 3]
        short = [term for term in terms if len(term) < 3]
        sql = " FROM entries e JOIN publishers p USING(pubkey)"
        args = []
        if long:
            sql += " JOIN catalog_fts ON catalog_fts.rowid=e.rid"
        sql += " WHERE p.enabled=1"
        if long:
            sql += " AND catalog_fts MATCH ?"
            args.append(" AND ".join(long))
        sql += " AND instr(e.terms,?)>0" * len(short)
        return sql, args + short

    def search_local_ids(self, q=""):
        sql, args = self._matches(q)
        with self.lock:
            return [row[0] for row in self.db.execute("SELECT e.id" + sql + " AND e.pubkey='local'", args)]

    def _groups(self, gids):
        groups = {gid: [] for gid in gids}
        if not groups:
            return groups
        marks = ",".join("?" for _ in groups)
        rows = self.db.execute(f"""
            SELECT e.gid,e.body,p.pubkey,p.label,p.seq,p.infohash
            FROM entries e JOIN publishers p USING(pubkey)
            WHERE p.enabled=1 AND e.gid IN ({marks})
            ORDER BY e.pubkey='local' DESC,e.pubkey,e.id
        """, tuple(groups))
        for gid, body, key, label, seq, infohash in rows:
            groups[gid].append(dict(json.loads(body), pubkey=key, source_label=label,
                                    catalog_seq=seq, catalog_infohash=infohash))
        return groups

    @staticmethod
    def _result(variants, selected=None):
        return dict(selected or variants[0], variants=variants,
                    sources=list(dict.fromkeys(v["pubkey"] for v in variants)))

    def search(self, q="", limit=50, offset=0):
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or not 0 <= offset < 2**63:
            raise ValueError("検索件数は1〜100件、開始位置は0以上を指定してください。")
        sql, args = self._matches(q)
        with self.lock:
            total = self.db.execute("SELECT count(DISTINCT e.gid)" + sql, args).fetchone()[0]
            # 一致した版を代表にする。別の発行者の題名だけを検索した場合もその版が先頭に来る。
            page = self.db.execute("""
                WITH hits AS (
                    SELECT e.gid,e.pubkey,e.id,row_number() OVER (
                        PARTITION BY e.gid ORDER BY e.pubkey='local' DESC,e.pubkey,e.id
                    ) AS position
            """ + sql + """)
                SELECT gid,pubkey,id FROM hits WHERE position=1 ORDER BY id LIMIT ? OFFSET ?
            """, (*args, limit, offset)).fetchall()
            groups = self._groups([row[0] for row in page])
            items = []
            for gid, source, key in page:
                variants = groups[gid]
                hit = next(v for v in variants if v["pubkey"] == source and v["id"] == key)
                items.append(self._result(variants, hit))
            return dict(items=items, total=total, limit=limit, offset=offset)

    def get(self, paper_id, pubkey=None):
        if not isinstance(paper_id, str) or not _ID.fullmatch(paper_id):
            raise ValueError("論文 ID を確認してください。")
        if pubkey is not None and pubkey != LOCAL:
            _pubkey(pubkey)
        with self.lock:
            row = self.db.execute("""
                SELECT e.gid FROM entries e JOIN publishers p USING(pubkey)
                WHERE p.enabled=1 AND e.id=? AND (? IS NULL OR e.pubkey=?) LIMIT 1
            """, (paper_id, pubkey, pubkey)).fetchone()
            if row is None:
                raise KeyError("目録に論文が見つかりません。")
            variants = self._groups([row[0]])[row[0]]
            selected = next(v for v in variants if v["id"] == paper_id and (pubkey is None or v["pubkey"] == pubkey))
            return self._result(variants, selected)
