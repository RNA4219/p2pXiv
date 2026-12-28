"""同梱した agent-protocols v2 の正本だけで開発意図を検証する。"""

import json
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource


DOCS = Path(__file__).resolve().parents[1] / "docs"
SCHEMAS = DOCS / "agent-protocols" / "schemas" / "v2"


def test_development_intent_matches_agent_protocols_v2():
    intent = json.loads((DOCS / "intent.json").read_text(encoding="utf-8"))
    schema = json.loads((SCHEMAS / "IntentContract.schema.json").read_text(encoding="utf-8"))
    common = json.loads((SCHEMAS / "common.schema.json").read_text(encoding="utf-8"))

    # $ref の URL は識別子としてだけ使う。未知の参照先は取得せずに失敗させる。
    registry = Registry().with_resource(common["$id"], Resource.from_contents(common))
    Draft202012Validator(
        schema, registry=registry, format_checker=Draft202012Validator.FORMAT_CHECKER
    ).validate(intent)
