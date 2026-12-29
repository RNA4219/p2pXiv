"""外部へ照会せず、配布用 JSON から目録の初期候補を用意する。"""
import json
import re
import stat
from pathlib import Path

SCHEMA = "p2pxiv-publisher-v1"
MAX_BYTES = 4096


def invitation(pubkey, label=""):
    if not isinstance(pubkey, str) or not re.fullmatch("[0-9a-fA-F]{64}", pubkey):
        raise ValueError("発行者の公開鍵を確認してください。")
    if not isinstance(label, str) or len(label) > 120 or not label.isprintable():
        raise ValueError("発行者名を確認してください。")
    return {"schema": SCHEMA, "pubkey": pubkey.lower(), "label": label.strip()}


def _unique(pairs):
    if len(pairs) != len(dict(pairs)):
        raise ValueError("発行者の案内で項目が重複しています。")
    return dict(pairs)


def candidates(paths):
    result = {}
    for path in map(Path, paths):
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("案内は通常の JSON ファイルを指定してください。")
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("案内は4 KiB以内です。")
        try:
            entry = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique)
        except (ValueError, RecursionError):
            raise ValueError("発行者の案内を読み取れません。") from None
        if (type(entry) is not dict or entry.keys() != {"schema", "pubkey", "label"}
                or entry["schema"] != SCHEMA):
            raise ValueError("発行者の案内の形式を確認してください。")
        item = invitation(entry["pubkey"], entry["label"])
        key, label = item["pubkey"], item["label"]
        if key in result and result[key] != label:
            raise ValueError("同じ公開鍵に複数の発行者名があります。")
        result[key] = label
        if len(result) > 128:
            raise ValueError("初期購読候補は128件までです。")
    return [dict(pubkey=k, label=v) for k, v in result.items()]
