"""ローカル HTTP のアクセス制限、リクエスト処理と Web・MCP の接続。"""

import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from python_multipart.exceptions import MultipartParseError
from starlette.datastructures import Headers, MutableHeaders, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.routing import Route

from catalog_api import catalog_router
from mcp_adapter import make_mcp
from metainfo import LIMITS, MAX_META, MAX_PDF
from paper_commands import Commands, Problem, checked_paper_id

if TYPE_CHECKING:
    from engine import Node


STATIC = Path(__file__).with_name("static")
UI_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; base-uri 'none'; object-src 'none'; form-action 'self'; frame-ancestors 'self'"
)
DOCUMENT_CSP = "default-src 'none'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"


class LocalAccess:
    """MCP のセッションやクライアント申告の転送ヘッダーを信用しない。"""

    def __init__(self, app, token: str):
        self.app = app
        self.credential = f"Bearer {token}".encode("ascii")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_safe(message):
            if message["type"] == "http.response.start":
                response = MutableHeaders(scope=message)
                response["x-content-type-options"] = "nosniff"
                response["referrer-policy"] = "no-referrer"
                response["x-frame-options"] = "SAMEORIGIN"
                response["cache-control"] = "no-store"
                response["cross-origin-resource-policy"] = "same-origin"
                response["permissions-policy"] = "camera=(), microphone=(), geolocation=()"
                mime = response.get("content-type", "").partition(";")[0].lower()
                response.setdefault("content-security-policy", UI_CSP if mime == "text/html" else DOCUMENT_CSP)
            await send(message)

        headers = Headers(scope=scope)
        peer = scope.get("client")
        host = headers.get("host", "").lower()
        origin = headers.getlist("origin")
        if (
            not peer or peer[0] not in ("127.0.0.1", "::1")
            or len(headers.getlist("host")) != 1
            or not re.fullmatch(r"(?:localhost|127\.0\.0\.1)(?::[0-9]{1,5})?", host)
            or (origin and origin != [f"{scope['scheme']}://{host}"])
        ):
            error = JSONResponse({"detail": "ローカルからのみ利用できます。"}, 403)
            return await error(scope, receive, send_safe)
        if scope["path"] == "/mcp":
            auth = headers.getlist("authorization")
            if len(auth) != 1 or not secrets.compare_digest(auth[0].encode("latin-1"), self.credential):
                error = JSONResponse({"detail": "MCP 認証が必要です。"}, 401,
                                     headers={"WWW-Authenticate": "Bearer"})
                return await error(scope, receive, send_safe)
        elif scope["method"] not in ("GET", "HEAD") and headers.getlist("x-p2pxiv") != ["1"]:
            error = JSONResponse({"detail": "操作を確認できません。"}, 403)
            return await error(scope, receive, send_safe)

        await self.app(scope, receive, send_safe)


class _UploadTooLarge(MultiPartException):
    pass


@asynccontextmanager
async def _form(request: Request, limit: int, allowed: tuple[str, ...]):
    # multipart のメタデータを含む総量。Content-Length のない要求にも適用。
    async def bounded():
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > limit + 65536:
                raise _UploadTooLarge("too large")
            yield chunk

    if request.headers.get("content-type", "").split(";")[0].lower() != "multipart/form-data":
        raise Problem("multipart/form-data で送信してください。", 415)
    try:
        form = await MultiPartParser(
            request.headers, bounded(), max_files=1, max_fields=len(allowed) + 1, max_part_size=32768
        ).parse()
    except _UploadTooLarge:
        raise Problem("ファイルサイズが上限を超えています。", 413) from None
    except (MultiPartException, MultipartParseError, ValueError):
        raise Problem("送信形式を確認してください。") from None
    try:
        if len(form.multi_items()) != len(form) or set(form) - {"start", "file", *allowed}:
            raise Problem("送信項目を確認してください。")
        if any(isinstance(v, UploadFile) != (k == "file") for k, v in form.items()):
            raise Problem("ファイルの指定を確認してください。")
        start = form.get("start", "false")
        if start not in ("0", "1", "false", "true", "on"):
            raise Problem("転送開始の指定を確認してください。")
        yield form.get("file"), {k: form.get(k, "") for k in allowed}, start in ("1", "true", "on")
    finally:
        await form.close()


def create_app(node: "Node", token: str, *, lang: str = "ja", mcp_read_only: bool = False) -> FastAPI:
    if not token.strip() or not token.isascii() or not token.isprintable():
        raise ValueError("MCP トークンを確認してください。")
    commands = Commands(node)
    mcp = make_mcp(commands, lang=lang, read_only=mcp_read_only)
    mcp_app = mcp.streamable_http_app()

    @asynccontextmanager
    async def lifespan(app):
        async with mcp.session_manager.run():
            yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
                  redirect_slashes=False)
    app.add_middleware(LocalAccess, token=token)
    app.include_router(catalog_router(commands, Problem))
    app.router.routes.append(Route("/mcp", mcp_app))
    app.mount("/static", StaticFiles(directory=STATIC, check_dir=False))

    @app.exception_handler(Problem)
    async def problem(request: Request, exc: Problem):
        return JSONResponse({"detail": str(exc)}, exc.status)

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/status")
    async def status():
        info = await commands.run(node.status)
        return {**info, "mcp_read_only": True} if mcp_read_only else info

    @app.get("/api/papers")
    async def papers(q: str = ""):
        return await commands.run(commands.search, q)

    @app.get("/api/papers/{id}")
    async def paper(id: str):
        return await commands.run(commands.paper, node.get, id)

    @app.post("/api/papers/{id}/case-diff/{new_id}")
    async def case_diff(id: str, new_id: str):
        return await commands.run(commands.compare_cases, id, new_id)

    @app.post("/api/papers/{id}/case-updates")
    async def case_updates(id: str):
        return await commands.run(commands.updates.check, node, checked_paper_id(id))

    @app.get("/api/papers/{id}/pdf")
    async def pdf(id: str):
        path = await commands.run(commands.paper, node.pdf, id)
        return FileResponse(path, media_type="application/pdf", filename=f"{id}.pdf",
                            content_disposition_type="inline",
                            headers={"Content-Security-Policy": DOCUMENT_CSP})

    @app.get("/api/papers/{id}/torrent")
    async def torrent(id: str):
        data = await commands.run(commands.paper, node.torrent, id)
        return Response(data, media_type="application/x-bittorrent",
                        headers={"Content-Disposition": f'attachment; filename="{id}.torrent"'})

    @app.post("/api/publish")
    async def publish(request: Request):
        async with _form(request, MAX_PDF, tuple(LIMITS)) as (file, meta, start):
            if not file:
                raise Problem("PDF を選択してください。")
            return await commands.run(commands.publish, file.filename, meta, start, file.file)

    @app.post("/api/import")
    async def add(request: Request):
        async with _form(request, MAX_META, ("magnet",)) as (file, fields, start):
            magnet = fields["magnet"].strip()
            if bool(file) == bool(magnet):
                raise Problem(".torrent またはマグネットリンクのいずれかを指定してください。")
            if file:
                return await commands.run(commands.import_file, file.filename, start, file.file)
            return await commands.run(commands.magnet, magnet, start)

    def check_scope(network: str):
        if network != ("public" if node.public else "local"):
            raise Problem("配布範囲が変わりました。一覧を更新してください。", 409)

    @app.post("/api/papers/{id}/metadata")
    async def metadata(id: str, network: str):
        check_scope(network)
        return await commands.run(commands.paper, node.request_metadata, id)

    @app.post("/api/papers/{id}/start")
    async def start(id: str, network: str | None = None):
        if network is not None:
            check_scope(network)
        return await commands.run(commands.paper, node.action, id, "start")

    @app.post("/api/papers/{id}/pause")
    async def pause(id: str):
        return await commands.run(commands.paper, node.action, id, "pause")

    @app.post("/api/papers/{id}/recheck")
    async def recheck(id: str):
        return await commands.run(commands.paper, node.recheck_archive, id)

    return app
