"""公式 MCP SDK にプロトコル処理を任せ、操作は Web API と共有する。"""

import logging
from typing import Annotated, Any, TYPE_CHECKING

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field, StrictBool
from pypdf import PdfReader

from case_catalog import search_cases as native_search
from cli_i18n import MESSAGES
from metainfo import MAX_PDF

if TYPE_CHECKING:
    from paper_commands import Commands


def _text(path, page: int, max_chars: int):
    if path.stat().st_size > MAX_PDF:
        raise ValueError("テキスト抽出に使用できる PDF は100 MiBまでです。")
    try:
        with path.open("rb") as stream:
            reader = PdfReader(stream)
            if reader.is_encrypted or page > len(reader.pages):
                raise ValueError
            text = reader.pages[page - 1].extract_text() or ""
            return {"page": page, "pages": len(reader.pages), "text": text[:max_chars],
                    "truncated": len(text) > max_chars}
    except Exception:
        raise ValueError("PDF のページを読み取れません。ページ番号と暗号化の有無を確認してください。") from None


def make_mcp(commands: "Commands", *, lang: str = "ja", read_only: bool = False) -> FastMCP:
    msg = MESSAGES[lang]
    node = commands.node
    # 壊れた PDF の診断で内容の一部が端末へ出力されるのを避ける。
    logging.getLogger("pypdf").setLevel(logging.CRITICAL)
    server = FastMCP(
        "p2pXiv", stateless_http=True, json_response=True, streamable_http_path="/mcp",
        log_level="ERROR", max_request_body_size=65536,
        instructions=msg["instructions_read_only" if read_only else "instructions"],
        transport_security=TransportSecuritySettings(
            allowed_hosts=[f"{name}{port}" for name in ("127.0.0.1", "localhost") for port in ("", ":*")],
            allowed_origins=[f"http://{name}{port}" for name in ("127.0.0.1", "localhost") for port in ("", ":*")],
        ),
    )
    read = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
    add = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True)
    transfer = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True)
    write = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)

    @server.tool(annotations=read, description=msg["node_status"])
    async def node_status() -> dict[str, Any]:
        return await commands.run(node.status)

    @server.tool(annotations=read, description=msg["search_papers"])
    async def search_papers(q: str = "") -> dict[str, Any]:
        return await commands.run(commands.search, q)

    @server.tool(annotations=read, description=msg["search_catalog"])
    async def search_catalog(q: str = "", limit: Annotated[int, Field(ge=1, le=100)] = 20,
                             offset: Annotated[int, Field(ge=0, le=2147483647)] = 0) -> dict[str, Any]:
        return await commands.run(node.catalogs.search, q, limit, offset)

    @server.tool(annotations=read, description=msg["paper_relations"])
    async def paper_relations(id: str) -> dict[str, Any]:
        return await commands.run(node.catalog_store.relations, id)

    @server.tool(annotations=read, description=msg["get_paper"])
    async def get_paper(id: str) -> dict[str, Any]:
        return await commands.run(commands.paper, node.get, id)

    @server.tool(annotations=read, description=msg["read_pdf_text"])
    async def read_pdf_text(
        id: str, page: Annotated[int, Field(ge=1)] = 1,
        max_chars: Annotated[int, Field(ge=1, le=10000)] = 4000,
    ) -> dict[str, Any]:
        path = await commands.run(commands.paper, node.pdf, id)
        return await commands.run(_text, path, page, max_chars)

    # 参照専用モードでは、ここまでの参照ツールだけを登録する。
    if read_only:
        return server

    @server.tool(annotations=read, description=msg["search_cases"])
    async def search_cases(
        id: str, q: Annotated[str, Field(max_length=500)] = "",
        repro_kind: Annotated[str, Field(max_length=32)] = "",
        status: Annotated[str, Field(max_length=32)] = "",
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
        offset: Annotated[int, Field(ge=0, le=1000000)] = 0,
    ) -> dict[str, Any]:
        return await commands.run(commands.paper, lambda key: native_search(
            node, key, q, repro_kind, status, limit, offset), id)

    @server.tool(annotations=read, description=msg["compare_cases"])
    async def compare_cases(id: str, new_id: str) -> dict[str, Any]:
        return await commands.run(commands.compare_cases, id, new_id)

    @server.tool(annotations=write, description=msg["acquire_paper"])
    async def acquire_paper(
        pubkey: str, id: str,
        catalog_seq: Annotated[int, Field(strict=True, ge=0, lt=2**63)],
        catalog_infohash: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")],
    ) -> dict[str, Any]:
        return await commands.run(node.catalogs.acquire, pubkey, id, catalog_seq, catalog_infohash)

    @server.tool(annotations=add, description=msg["publish_pdf"])
    async def publish_pdf(
        filename: str, title: str = "", authors: str = "", abstract: str = "",
        category: str = "", license: str = "", doi: str = "", start: StrictBool = False,
    ) -> dict[str, Any]:
        meta = dict(title=title, authors=authors, abstract=abstract, category=category, license=license, doi=doi)
        return await commands.run(commands.publish, filename, meta, start)

    @server.tool(annotations=add, description=msg["import_torrent"])
    async def import_torrent(filename: str, start: StrictBool = False) -> dict[str, Any]:
        return await commands.run(commands.import_file, filename, start)

    @server.tool(annotations=add, description=msg["import_magnet"])
    async def import_magnet(magnet: str, start: StrictBool = False) -> dict[str, Any]:
        return await commands.run(commands.magnet, magnet, start)

    @server.tool(annotations=transfer, description=msg["start_transfer"])
    async def start_transfer(id: str) -> dict[str, Any]:
        return await commands.run(commands.paper, node.action, id, "start")

    @server.tool(annotations=transfer, description=msg["pause_transfer"])
    async def pause_transfer(id: str) -> dict[str, Any]:
        return await commands.run(commands.paper, node.action, id, "pause")

    @server.tool(annotations=write, description=msg["export_torrent"])
    async def export_torrent(id: str) -> dict[str, Any]:
        return await commands.run(commands.export, id)

    return server
