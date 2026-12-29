"""目録操作を公開する端末内API。認証・接続元の検査は親アプリと共通。"""
from dataclasses import asdict
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from catalog_dht import Pointer
from catalog_invite import invitation

Key = Annotated[str, Field(min_length=1, max_length=512)]
PaperId = Annotated[str, Field(pattern=r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")]


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Key(_Payload):
    pubkey: Key


class _Subscription(_Key):
    label: str = Field(default="", max_length=120)


class _Pointer(_Payload):
    publisher: str
    salt: str = ""
    seq: int
    infohash: str
    signature: str


class _Sync(_Key):
    pointer: _Pointer | None = None


class _Acquire(_Key):
    id: PaperId
    catalog_seq: int = Field(ge=0, lt=2**63)
    catalog_infohash: str = Field(pattern=r"^[0-9a-f]{40}$")


class _Replication(_Key):
    enabled: bool
    network: Literal["local", "public"]


class _Publication(_Payload):
    ids: list[PaperId] = Field(max_length=12000)
    relations: list[dict] = Field(default_factory=list, max_length=12000)
    recommendations: list[Key] = Field(default_factory=list, max_length=128)
    network: Literal["local", "public"]


async def _body(request, schema):
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
        raise ValueError("目録操作には JSON を指定してください。")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > 1024 * 1024:
            raise ValueError("目録の操作要求が大きすぎます。")
        data.extend(chunk)
    try:
        return schema.model_validate_json(data)
    except ValidationError:
        raise ValueError("目録の入力項目を確認してください。") from None


def catalog_router(commands, problem):
    router = APIRouter(prefix="/api/catalog")

    @router.get("")
    async def status():
        return await commands.run(commands.node.catalogs.status)

    @router.get("/pointer")
    async def pointer():
        current = commands.node.catalogs.pointer
        if not current:
            raise problem("まだ目録を発行していません。", 404)
        return asdict(current)

    @router.get("/invitation")
    async def invite(label: str = Query("", max_length=120)):
        current = commands.node.catalogs.pointer
        if not current:
            raise problem("まだ目録を発行していません。", 404)
        return await commands.run(invitation, current.publisher, label)

    @router.get("/relations/{paper_id}")
    async def relations(paper_id: PaperId):
        return await commands.run(commands.node.catalog_store.relations, paper_id)

    @router.get("/search")
    async def search(q: str = Query("", max_length=500), limit: int = Query(50, ge=1, le=100),
                     offset: int = Query(0, ge=0, le=2**31-1)):
        return await commands.run(commands.node.catalogs.search, q, limit, offset)

    def register(name, schema):
        async def operation(request: Request):
            try:
                payload = await _body(request, schema)
            except ValueError as exc:
                raise problem(str(exc)) from None
            values = payload.model_dump()
            if name == "sync" and values["pointer"] is not None:
                values["pointer"] = Pointer(**values["pointer"])
            if name == "acquire":
                values["paper_id"] = values.pop("id")
            service = commands.node.catalogs
            return await commands.run(lambda: getattr(service, name)(**values))

        router.add_api_route("/" + name, operation, methods=["POST"], name="catalog_" + name)

    for name, schema in [("subscribe", _Subscription), ("unsubscribe", _Key), ("sync", _Sync),
                         ("acquire", _Acquire), ("replicate", _Replication),
                         ("publish", _Publication), ("stop", _Payload)]:
        register(name, schema)
    return router
