"""ループバックの実サーバーへ公式 MCP クライアントで接続する。"""

import asyncio
import secrets
import shutil
import socket
from contextlib import closing
from pathlib import Path

import httpx
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from api import create_app
from engine import Node


SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "01-torrent-delivery.pdf"


async def exercise(session, node):
    async def call(name, **arguments):
        result = await session.call_tool(name, arguments)
        assert not result.isError and result.structuredContent is not None, name
        return result.structuredContent

    assert (await session.initialize()).serverInfo.name == "p2pXiv"
    tools = {tool.name for tool in (await session.list_tools()).tools}
    assert {"publish_pdf", "search_papers", "read_pdf_text", "export_torrent", "pause_transfer"} <= tools
    assert (await call("node_status"))["network"] == "local"
    paper = await call("publish_pdf", filename=SAMPLE.name, title="MCP 配布試験", start=True)
    key = paper["id"]
    assert paper["status"] != "paused"
    results = await call("search_papers", q="配布試験")
    assert [item["id"] for item in results["items"]] == [key]
    page = await call("read_pdf_text", id=key, page=1)
    assert "torrent" in page["text"].casefold()
    saved = await call("export_torrent", id=key)
    assert saved["filename"] == f"{key}.torrent"
    assert (node.root / "outbox" / saved["filename"]).read_bytes() == node.torrent(key)
    assert (await call("pause_transfer", id=key))["status"] == "paused"


async def run_live(node, *, read_only=False):
    token = secrets.token_urlsafe(32)
    with socket.socket() as sock:
        # bind 済みのソケットを引き渡し、空きポートの再取得による競合を防ぐ。
        sock.bind(("127.0.0.1", 0))
        host, port = sock.getsockname()
        app = create_app(node, token, mcp_read_only=read_only)
        server = uvicorn.Server(uvicorn.Config(
            app, host=host, port=port, proxy_headers=False, access_log=False, log_config=None,
        ))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(15):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("サーバーの起動に失敗しました。")
                    await asyncio.sleep(0.01)
                url = f"http://{host}:{port}/mcp"
                async with (
                    httpx.AsyncClient(trust_env=False, headers={"Authorization": f"Bearer {token}"}) as client,
                    streamable_http_client(url, http_client=client) as (reader, writer, _),
                    ClientSession(reader, writer) as session,
                ):
                    if read_only:
                        await session.initialize()
                        assert {tool.name for tool in (await session.list_tools()).tools} == {
                            "node_status", "search_papers", "get_paper", "read_pdf_text", "search_catalog", "paper_relations",
                        }
                        status = (await session.call_tool("node_status", {})).structuredContent
                        assert status["storage"]["free"] >= 0
                        assert status["storage"]["reserved"] == 0
                        result = await session.call_tool("search_catalog", {"q": "配布試験"})
                        assert result.structuredContent["total"] == 1
                    else:
                        await exercise(session, node)
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=5)


def test_mcp_live(tmp_path):
    with closing(Node(tmp_path, port=0, public=False)) as node:
        shutil.copyfile(SAMPLE, tmp_path / "inbox" / SAMPLE.name)
        asyncio.run(run_live(node))
        asyncio.run(run_live(node, read_only=True))
