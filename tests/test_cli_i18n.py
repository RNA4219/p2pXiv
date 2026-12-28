"""CLI と MCP の言語を、実際のネットワークを開かずに検証する。"""

import sys
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

import p2pxiv
from api import create_app
from cli_i18n import MESSAGES


LANGS = ("ja", "en", "zh", "ko", "es", "fr")


@pytest.mark.parametrize("lang", LANGS)
def test_help_and_startup(lang, monkeypatch, capsys, tmp_path):
    msg = MESSAGES[lang]
    assert msg.keys() == MESSAGES["ja"].keys()
    assert all(text.strip() for text in msg.values())
    options = [] if lang == "ja" else ["--lang", lang]
    monkeypatch.setattr(sys, "argv", ["p2pxiv.py", "--help", *options])
    with pytest.raises(SystemExit) as stop:
        p2pxiv.main()
    assert stop.value.code == 0
    help_text = capsys.readouterr().out
    assert help_text.startswith(msg["usage"])
    assert msg["description"] in help_text
    assert "--lang {ja,en,zh,ko,es,fr}" in help_text
    assert msg["options"] in help_text

    node = Mock()
    node.status.return_value = {"port": 12345}
    make_app = Mock()
    run = Mock()
    monkeypatch.setattr(p2pxiv, "Node", Mock(return_value=node))
    monkeypatch.setattr(p2pxiv, "create_app", make_app)
    monkeypatch.setattr(p2pxiv.uvicorn, "run", run)
    monkeypatch.setattr(sys, "argv", ["p2pxiv.py", "--empty", "--data", str(tmp_path), *options])
    p2pxiv.main()
    assert make_app.call_args.kwargs["lang"] == lang
    assert run.call_args.kwargs["host"] == "127.0.0.1"
    assert msg["local_mode"] in capsys.readouterr().out
    node.close.assert_called_once()


def test_invalid_language_and_port(monkeypatch, capsys):
    for args, expected in [(["--lang", "invalid"], "--lang"),
                           (["--lang=es", "--port", "0"], MESSAGES["es"]["bad_port"])]:
        monkeypatch.setattr(sys, "argv", ["p2pxiv.py", *args])
        with pytest.raises(SystemExit) as stop:
            p2pxiv.main()
        assert stop.value.code == 2
        assert expected in capsys.readouterr().err


def test_mcp_localizes_only_instructions_and_descriptions():
    baseline = None
    for lang in LANGS:
        kwargs = {} if lang == "ja" else {"lang": lang}
        app = create_app(object(), "test-token", **kwargs)
        with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 8080)) as client:
            def rpc(method, **params):
                result = client.post("/mcp", headers={
                    "Authorization": "Bearer test-token", "Accept": "application/json, text/event-stream",
                }, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
                assert result.status_code == 200
                return result.json()["result"]

            init = rpc("initialize", protocolVersion="2025-06-18", capabilities={},
                       clientInfo={"name": "test", "version": "1"})
            assert init["instructions"] == MESSAGES[lang]["instructions"]
            tools = rpc("tools/list")["tools"]
            assert len(tools) == 12
            for tool in tools:
                assert tool.pop("description") == MESSAGES[lang][tool["name"]]
            if baseline is None:
                baseline = tools
            assert tools == baseline
