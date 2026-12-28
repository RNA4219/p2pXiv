"""p2pXiv のローカル Web API と MCP が共有する操作。"""

import os
import re
import secrets
import stat
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, BinaryIO

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from python_multipart.exceptions import MultipartParseError
from starlette.datastructures import Headers, MutableHeaders, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.routing import Route

import case_catalog
from catalog_api import catalog_router
from mcp_adapter import make_mcp
from metainfo import LIMITS, MAX_META, MAX_PDF, validate_name

if TYPE_CHECKING:
    from engine import Node


STATIC = Path(__file__).with_name("static")
UI_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; base-uri 'none'; object-src 'none'; form-action 'self'; frame-ancestors 'self'"
)
DOCUMENT_CSP = "default-src 'none'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"


class Problem(Exception):
    def __init__(self, detail: str, status: int = 400):
        super().__init__(detail)
        self.status = status


def _id(value: str) -> str:
    if not re.fullmatch(r"[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?", value):
        raise Problem("論文 ID を確認してください。")
    return value.lower()


def _filename(name: str, suffix: str) -> str:
    validate_name(name)
    if not name.lower().endswith(suffix) or not name[:-len(suffix)].strip(" ."):
        raise Problem(f"フォルダーを含まない {suffix} ファイル名を指定してください。")
    return name


def _reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _folder(path: Path) -> Path:
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or _reparse(info):
        raise Problem("入出力フォルダーにリンクは使えません。")
    return path


def _inbox(root: Path, name: str, suffix: str) -> BinaryIO:
    path = _folder(root / "inbox") / _filename(name, suffix)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or _reparse(info) or info.st_nlink != 1:
        raise Problem("inbox 直下の通常ファイルを指定してください。")
    # 読み込みは照合したハンドルからのみ行い、ユーザーのパスを再度開かない。
    stream = path.open("rb")
    try:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(info, opened) or opened.st_nlink != 1:
            raise Problem("ファイルが変更されました。再度指定してください。")
        return stream
    except BaseException:
        stream.close()
        raise


class Commands:
    def __init__(self, node: "Node"):
        self.node = node
        self.updates = case_catalog.Updates()

    async def run(self, operation, *args):
        """libtorrent・ファイル処理は HTTP のイベントループ外で実行する。"""
        try:
            return await run_in_threadpool(operation, *args)
        except KeyError:
            raise Problem("論文が見つかりません。", 404) from None
        except OSError:
            raise Problem("ファイルが見つからないか、操作できません。", 400) from None
        except ValueError as exc:
            raise Problem(str(exc)) from None
        except RuntimeError as exc:
            raise Problem(str(exc), 409) from None

    def search(self, q: str):
        if len(q) > 500:
            raise Problem("検索語は500文字以内で入力してください。")
        return {"items": self.node.search(q.strip())}

    def paper(self, operation, paper_id: str, *args):
        return operation(_id(paper_id), *args)

    def compare_cases(self, paper_id: str, other_id: str):
        return case_catalog.compare_cases(self.node, _id(paper_id), _id(other_id))

    def publish(self, name: str, meta: dict, start: bool, upload: BinaryIO | None = None):
        name = _filename(name, ".pdf")
        # Web と MCP のどちらも私有の一時コピーを Node に渡す。
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            with upload or _inbox(self.node.root, name, ".pdf") as src, path.open("xb") as dst:
                while part := src.read(1024**2):
                    if dst.tell() + len(part) > MAX_PDF:
                        raise Problem("PDF の上限は100 MiBです。", 413)
                    dst.write(part)
            return self.node.publish(path, meta, start)

    def import_file(self, name: str, start: bool, upload: BinaryIO | None = None):
        name = _filename(name, ".torrent")
        with upload or _inbox(self.node.root, name, ".torrent") as src:
            data = src.read(MAX_META + 1)
        if len(data) > MAX_META:
            raise Problem(".torrent の上限は4 MiBです。", 413)
        return self.node.add(data, start)

    def magnet(self, magnet: str, start: bool):
        if not magnet.strip().lower().startswith("magnet:?"):
            raise Problem("マグネットリンクを確認してください。")
        return self.node.add(magnet.strip(), start)

    def export(self, paper_id: str):
        paper_id = _id(paper_id)
        data = self.node.torrent(paper_id)
        path = _folder(self.node.root / "outbox") / f"{paper_id}.torrent"
        try:
            with path.open("xb") as stream:
                stream.write(data)
        except FileExistsError:
            raise Problem("outbox に同名のファイルがあります。", 409) from None
        return {"filename": path.name, "size": len(data)}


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
        return await commands.run(commands.updates.check, node, _id(id))

    @app.get("/api/papers/{id}/pdf")
    async def pdf(id: str):
        path = await commands.run(commands.paper, node.pdf, id)
        return FileResponse(path, media_type="application/pdf", filename=f"{id}.pdf",
                            content_disposition_type="inline",
                            headers={"Content-Security-Policy": "default-src 'none'; frame-ancestors 'self'; base-uri 'none'"})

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
