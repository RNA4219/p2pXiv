"""CLI と MCP の言語を、実際のネットワークを開かずに検証する。"""

import os
import sys
from unittest.mock import Mock, call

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
    assert "--mcp-read-only" in help_text
    assert "--subscribe" in help_text
    assert "--starter" in help_text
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
    assert make_app.call_args.kwargs["mcp_read_only"] is False
    assert run.call_args.kwargs["host"] == "127.0.0.1"
    assert msg["local_mode"] in capsys.readouterr().out
    node.close.assert_called_once()
    node.catalogs.subscribe.assert_not_called()
    first, second = "a" * 64, "magnet:?xs=urn:btpk:" + "b" * 64
    monkeypatch.setattr(sys, "argv", [*sys.argv, "--mcp-read-only", "--subscribe", first, "--subscribe", second])
    p2pxiv.main()
    assert make_app.call_args.kwargs["mcp_read_only"] is True
    assert node.catalogs.subscribe.call_args_list == [call(first), call(second)]


def test_token_is_stable_and_preserves_newline(tmp_path):
    path = tmp_path / "mcp.token"
    value = p2pxiv.token_for(tmp_path)
    assert len(value) >= 32 and value.isascii()
    assert p2pxiv.token_for(tmp_path) == value
    raw = value.encode("ascii") + b"\r\n"
    path.write_bytes(raw)
    assert p2pxiv.token_for(tmp_path) == value and path.read_bytes() == raw


@pytest.mark.parametrize("raw", [
    b"x" * 31, b"x" * (p2pxiv.MAX_TOKEN_BYTES + 1), b"x" * 32 + b"\x00", b"x" * 32 + b"\xff",
    b"x" * 32 + b"\nx", b"x" * 32 + b" x",
])
def test_invalid_token_stops_startup_without_disclosure(tmp_path, monkeypatch, capsys, raw):
    path = tmp_path / "mcp.token"
    p2pxiv.token_for(tmp_path)
    path.write_bytes(raw)
    make_node = Mock()
    monkeypatch.setattr(p2pxiv, "Node", make_node)
    monkeypatch.setattr(sys, "argv", ["p2pxiv.py", "--lang", "en", "--data", str(tmp_path)])
    with pytest.raises(SystemExit) as stop:
        p2pxiv.main()
    error = capsys.readouterr().err
    assert stop.value.code == 2 and MESSAGES["en"]["bad_token"] in error
    assert "x" * 20 not in error and path.read_bytes() == raw
    make_node.assert_not_called()


def test_token_requires_single_regular_file(tmp_path):
    path = tmp_path / "mcp.token"
    path.mkdir()
    with pytest.raises(ValueError, match="mcp.token"):
        p2pxiv.token_for(tmp_path)
    path.rmdir()
    p2pxiv.token_for(tmp_path)
    (tmp_path / "duplicate").hardlink_to(path)
    with pytest.raises(ValueError, match="mcp.token"):
        p2pxiv.token_for(tmp_path)


def test_token_checks_opened_file(tmp_path, monkeypatch):
    p2pxiv.token_for(tmp_path)
    monkeypatch.setattr(os.path, "samestat", lambda before, after: False)
    with pytest.raises(ValueError, match="mcp.token"):
        p2pxiv.token_for(tmp_path)


@pytest.mark.skipif(os.name != "posix", reason="Unix の所有者とモードビットを検証")
def test_token_private_permissions(tmp_path):
    path = tmp_path / "mcp.token"
    p2pxiv.token_for(tmp_path)
    assert path.stat().st_mode & 0o077 == 0
    path.chmod(0o644)
    with pytest.raises(ValueError, match="mcp.token"):
        p2pxiv.token_for(tmp_path)
    assert path.stat().st_mode & 0o777 == 0o644


def test_invalid_language_and_port(monkeypatch, capsys):
    for args, expected in [(["--lang", "invalid"], "--lang"),
                           (["--lang=es", "--port", "0"], MESSAGES["es"]["bad_port"])]:
        monkeypatch.setattr(sys, "argv", ["p2pxiv.py", *args])
        with pytest.raises(SystemExit) as stop:
            p2pxiv.main()
        assert stop.value.code == 2
        assert expected in capsys.readouterr().err


@pytest.mark.parametrize("read_only", [False, True])
def test_mcp_localizes_only_instructions_and_descriptions(read_only):
    baseline = None
    for lang in LANGS:
        kwargs = {} if lang == "ja" else {"lang": lang}
        app = create_app(object(), "test-token", mcp_read_only=read_only, **kwargs)
        with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 8080)) as client:
            def rpc(method, **params):
                result = client.post("/mcp", headers={
                    "Authorization": "Bearer test-token", "Accept": "application/json, text/event-stream",
                }, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
                assert result.status_code == 200
                return result.json()["result"]

            init = rpc("initialize", protocolVersion="2025-06-18", capabilities={},
                       clientInfo={"name": "test", "version": "1"})
            assert init["instructions"] == MESSAGES[lang]["instructions_read_only" if read_only else "instructions"]
            tools = rpc("tools/list")["tools"]
            assert len(tools) == (6 if read_only else 15)
            for tool in tools:
                assert tool.pop("description") == MESSAGES[lang][tool["name"]]
            if baseline is None:
                baseline = tools
            assert tools == baseline
