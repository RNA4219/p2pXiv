"""書誌目録 v1・v2 の正規化と検証。配布する JSON のバイト列をここで確定する。"""
from __future__ import annotations

import json
import re

import catalog_relations
from metainfo import LIMITS, MAX_DATA

MAX_CATALOG_BYTES = 16 * 1024**2
SCHEMA = "p2pxiv-catalog-v1"
EXTENDED_SCHEMA = "p2pxiv-catalog-v2"
_BOOK_FIELDS = {"id", "sha256", "size", *LIMITS}
_HEX64 = re.compile(r"[0-9a-f]{64}")
_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def validate_pubkey(value):
    if not isinstance(value, str) or not _HEX64.fullmatch(value):
        raise ValueError("発行者の公開鍵は小文字の16進数64桁で指定してください。")
    return value


def normalize_text(value, limit):
    if not isinstance(value, str) or len(value) > limit or "\0" in value:
        raise ValueError("書誌項目の形式または長さを確認してください。")
    value.encode("utf-8")
    return value.strip()


def validate_paper_id(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("論文 ID を確認してください。")


def _book(item, *, strict=False):
    # 配布するのは書誌の許可項目だけ。端末のパス、トラッカー、転送状況などは複製しない。
    if not isinstance(item, dict) or (strict and item.keys() != _BOOK_FIELDS):
        raise ValueError("目録の書誌項目を確認してください。")
    key, digest, size = item.get("id"), item.get("sha256", ""), item.get("size", 0)
    validate_paper_id(key)
    if not isinstance(digest, str) or (digest and not _HEX64.fullmatch(digest)):
        raise ValueError("論文の SHA-256 を確認してください。")
    if type(size) is not int or not 0 <= size <= MAX_DATA:
        raise ValueError("論文のサイズを確認してください。")
    fields = {name: normalize_text(item.get(name, ""), limit) for name, limit in LIMITS.items()}
    if strict and not fields["title"]:
        raise ValueError("目録の題名がありません。")
    fields["title"] = fields["title"] or key
    return dict(fields, id=key, sha256=digest, size=size)


def normalize_books(items, *, strict=False):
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
        key = validate_pubkey(item.get("pubkey"))
        if key == source or key in referrals or len(referrals) >= 128:
            raise ValueError("目録の紹介先は発行者自身を除き、重複なく128件まで指定してください。")
        referrals[key] = normalize_text(item.get("label", ""), 120)
    return [{"pubkey": key, "label": referrals[key]} for key in sorted(referrals)]


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def build_catalog(pubkey, items, recommendations=(), *, relations=None) -> bytes:
    """呼び出し側が公開を許可した論文のみを渡す。同じ入力集合なら同一のバイト列を返す。"""
    body = dict(schema=SCHEMA, pubkey=validate_pubkey(pubkey), items=normalize_books(items),
                recommendations=_referrals(pubkey, recommendations))
    if relations is not None:
        extra = catalog_relations.validate(relations, {item["id"] for item in body["items"]})
        if extra:
            body.update(schema=EXTENDED_SCHEMA, relations=extra)
    raw = canonical_json(body).encode("utf-8")
    if len(raw) > MAX_CATALOG_BYTES:
        raise ValueError("書誌目録の上限は16 MiBです。")
    return raw


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("目録の JSON キーが重複しています。")
    return obj


def read_catalog(pubkey, raw):
    """検証済みの発行者と照合し、書誌・紹介先・論文間の関係を返す。"""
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
    books = normalize_books(body["items"], strict=True)
    relations = catalog_relations.validate(body.get("relations", []), {b["id"] for b in books})
    return books, _referrals(pubkey, body["recommendations"], strict=True), relations
