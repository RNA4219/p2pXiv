"""Web と Streamable HTTP の契約テスト。BitTorrent 通信は開始しない。"""

from secrets import token_hex

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from api import create_app


HOST = "http://127.0.0.1:8999"
LOCAL = ("127.0.0.1", 52500)
WRITE = {"X-P2PXiv": "1", "Origin": HOST}
ID = "a" * 40
ITEM = {"id": ID, "title": "テスト論文"}
MAGNET = f"magnet:?xt=urn:btih:{ID}"


class StubNode:
    public = False

    def __init__(self, root):
        self.root = root
        (root / "inbox").mkdir()
        (root / "outbox").mkdir()
        self.calls = []
        pdf = PdfWriter()
        pdf.add_blank_page(width=200, height=200)
        pdf.write(root / "document.pdf")

    def status(self):
        return {"network": "local"}

    def search(self, q):
        return [ITEM] if q in ITEM["title"] else []

    def get(self, id):
        if id != ID:
            raise KeyError(id)
        return ITEM

    def publish(self, path, meta, start):
        self.calls.append((path, path.read_bytes(), meta, start))
        return ITEM

    def add(self, source, start):
        self.calls.append((source, start))
        return ITEM

    def action(self, id, action):
        self.calls.append((id, action))
        return ITEM

    def request_metadata(self, id):
        self.calls.append((id, "metadata"))
        return ITEM

    def recheck_archive(self, id):
        self.calls.append((id, "recheck"))
        return ITEM

    def pdf(self, id):
        return self.root / "document.pdf"

    def torrent(self, id):
        return b"fixture"


@pytest.fixture
def node(tmp_path):
    return StubNode(tmp_path)


@pytest.fixture
def client(node):
    token = token_hex()
    app = create_app(node, token)
    with TestClient(app, base_url=HOST, client=LOCAL) as c:
        c.mcp_headers = {"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream"}
        yield c


def rpc(client, method, **params):
    result = client.post("/mcp", headers=client.mcp_headers, json={
        "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
    })
    assert result.status_code == 200
    assert "mcp-session-id" not in result.headers
    return result.json()["result"]


def call(client, name, **args):
    return rpc(client, "tools/call", name=name, arguments=args)


def test_browser_policy_and_local_assets(client):
    index = client.get("/")
    assert index.status_code == 200
    policy = set(index.headers["content-security-policy"].split("; "))
    assert {"default-src 'none'", "script-src 'self'", "style-src 'self'", "connect-src 'self'",
            "base-uri 'none'", "object-src 'none'", "form-action 'self'", "frame-ancestors 'self'"} <= policy
    for path in ("/static/app.js", "/static/style.css"):
        assert path in index.text
        asset = client.get(path)
        assert asset.status_code == 200 and asset.content
        assert asset.headers["cross-origin-resource-policy"] == "same-origin"


@pytest.mark.parametrize("method,path,status", [
    ("GET", "/", 200), ("GET", "/api/status", 200), ("GET", "/mcp", 401),
    ("POST", "/api/publish", 403), ("GET", "/unknown", 404),
])
def test_response_headers(client, method, path, status):
    response = client.request(method, path)
    assert response.status_code == status
    headers = response.headers
    assert headers.get_list("cache-control") == ["no-store"]
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"
    assert headers["x-frame-options"] == "SAMEORIGIN"
    assert headers["cross-origin-resource-policy"] == "same-origin"
    assert "camera=()" in headers["permissions-policy"]
    assert len(headers.get_list("content-security-policy")) == 1
    assert "default-src 'none'" in headers["content-security-policy"]
    if status == 401:
        assert headers["www-authenticate"] == "Bearer"


def test_access_control(client, node):
    assert client.get("/api/status").json() == node.status()
    assert client.get("/api/status", headers={"Host": "127.0.0.1.evil"}).status_code == 403
    denied = client.get("/api/status", headers={"Origin": "null"})
    assert denied.status_code == 403 and denied.headers["cache-control"] == "no-store"
    url = f"/api/papers/{ID}/start"
    assert client.post(url).status_code == 403
    assert client.post(url, headers={**WRITE, "Origin": "http://127.0.0.1:8000"}).status_code == 403
    assert not node.calls
    with TestClient(create_app(node, token_hex()), base_url=HOST, client=("192.0.2.1", 6000)) as remote:
        assert remote.get("/", headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 403


def test_local_recheck(client, node):
    url = f"/api/papers/{ID}/recheck"
    assert client.post(url).status_code == 403
    assert not node.calls
    assert client.post(url, headers=WRITE).json() == ITEM
    assert node.calls == [(ID, "recheck")]


def test_review_scope_and_metadata(client, node):
    url = f"/api/papers/{ID}/"
    for operation in ("start", "metadata"):
        assert client.post(url + operation + "?network=public", headers=WRITE).status_code == 409
        assert client.post(url + operation + "?network=local").status_code == 403
    assert not node.calls
    assert client.post(url + "metadata?network=local", headers=WRITE).json() == ITEM
    assert node.calls == [(ID, "metadata")]
    assert client.post(url + "start?network=local", headers=WRITE).json() == ITEM
    assert node.calls[-1] == (ID, "start")


def test_read_only_mcp_preserves_web_actions(node):
    token = token_hex()
    app = create_app(node, token, mcp_read_only=True)
    with TestClient(app, base_url=HOST, client=LOCAL) as client:
        client.mcp_headers = {"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream"}
        assert client.get("/mcp").status_code == 401
        assert client.get("/api/status").json()["mcp_read_only"] is True
        assert {t["name"] for t in rpc(client, "tools/list")["tools"]} == {
            "node_status", "search_papers", "get_paper", "read_pdf_text", "search_catalog", "paper_relations",
        }
        assert call(client, "node_status")["structuredContent"] == node.status()
        assert call(client, "search_papers", q="論文")["structuredContent"]["items"] == [ITEM]
        assert call(client, "get_paper", id=ID)["structuredContent"] == ITEM
        assert call(client, "read_pdf_text", id=ID)["structuredContent"]["pages"] == 1
        assert call(client, "start_transfer", id=ID)["isError"]
        assert call(client, "export_torrent", id=ID)["isError"]
        assert call(client, "acquire_paper", pubkey="f" * 64, id=ID,
                    catalog_seq=7, catalog_infohash="c" * 40)["isError"]
        assert not node.calls and not list((node.root / "outbox").iterdir())
        assert client.post(f"/api/papers/{ID}/start?network=local", headers=WRITE).json() == ITEM
        assert node.calls == [(ID, "start")]


def test_stateless_mcp(client):
    init = rpc(client, "initialize", protocolVersion="2025-06-18", capabilities={},
               clientInfo={"name": "test", "version": "1"})
    assert init["serverInfo"]["name"] == "p2pXiv"
    for method in ("GET", "POST", "DELETE"):
        assert client.request(method, "/mcp").status_code == 401
    assert client.post("/mcp", headers={"Authorization": "Bearer invalid"}).status_code == 401
    assert client.post("/mcp", headers={**client.mcp_headers, "Origin": "http://localhost:9999"}).status_code == 403
    tools = {item["name"]: item for item in rpc(client, "tools/list")["tools"]}
    assert tools["search_papers"]["annotations"]["readOnlyHint"]
    assert tools["start_transfer"]["annotations"]["openWorldHint"]
    assert set(tools["acquire_paper"]["inputSchema"]["required"]) == {
        "pubkey", "id", "catalog_seq", "catalog_infohash",
    }
    assert not tools["publish_pdf"]["inputSchema"]["properties"]["start"]["default"]
    assert call(client, "node_status")["structuredContent"] == client.get("/api/status").json()
    response = client.get("/api/papers", params={"q": "論文"})
    assert response.json() == call(client, "search_papers", q="論文")["structuredContent"] == {"items": [ITEM]}
    assert call(client, "get_paper", id=ID)["structuredContent"] == client.get(f"/api/papers/{ID}").json()
    assert call(client, "get_paper", id="b" * 40)["isError"]
    assert client.get("/api/papers/" + "b" * 40).status_code == 404


def test_web_uploads_and_actions(client, node):
    assert client.post("/api/publish", headers=WRITE, files={"file": ("paper.pdf", b"testing")},
                       data={"title": ITEM["title"]}).json() == ITEM
    path, data, meta, start = node.calls.pop()
    assert path.name == "paper.pdf" and data == b"testing" and not path.exists()
    assert meta["title"] == ITEM["title"] and not start
    for name in ("../x.pdf", "CON.pdf", "bad.txt"):
        assert client.post("/api/publish", headers=WRITE, files={"file": (name, b"x")}).status_code == 400
    assert client.post("/api/import", headers=WRITE, files={"file": ("x.torrent", b"test")},
                       data={"magnet": MAGNET}).status_code == 400
    assert client.post("/api/import", headers=WRITE,
                       files={"file": ("x.torrent", b"x" * (4 * 1024**2 + 1))}).status_code == 413
    assert not node.calls
    assert client.post("/api/import", headers=WRITE, files={"file": ("x.torrent", b"test")}).json() == ITEM
    assert client.post("/api/import", headers=WRITE, files={"magnet": (None, MAGNET)},
                       data={"start": "true"}).json() == ITEM
    for action in ("start", "pause"):
        assert client.post(f"/api/papers/{ID}/{action}", headers=WRITE).json() == ITEM
    assert node.calls == [(b"test", False), (MAGNET, True), (ID, "start"), (ID, "pause")]


def test_file_responses_and_mcp_export(client, node):
    pdf = client.get(f"/api/papers/{ID}/pdf")
    assert pdf.content.startswith(b"%PDF") and pdf.headers["content-disposition"].startswith("inline;")
    assert pdf.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'none'" in pdf.headers["content-security-policy"]
    assert "script-src" not in pdf.headers["content-security-policy"]
    assert len(pdf.headers.get_list("content-security-policy")) == 1
    torrent = client.get(f"/api/papers/{ID}/torrent")
    assert torrent.headers["content-disposition"].startswith("attachment;")
    assert torrent.headers["content-type"] == "application/x-bittorrent"
    assert call(client, "export_torrent", id=ID)["structuredContent"]["filename"] == ID + ".torrent"
    assert (node.root / "outbox" / (ID + ".torrent")).read_bytes() == torrent.content
    assert call(client, "export_torrent", id=ID)["isError"]
    assert call(client, "read_pdf_text", id=ID)["structuredContent"]["pages"] == 1
    assert call(client, "read_pdf_text", id=ID, page=2)["isError"]
    assert call(client, "read_pdf_text", id=ID, max_chars=10001)["isError"]


def test_inbox_only(client, node):
    inbox = node.root / "inbox"
    (inbox / "paper.pdf").write_bytes(b"testing")
    (inbox / "x.torrent").write_bytes(b"torrent")
    (inbox / "hardlink.pdf").hardlink_to(node.root / "document.pdf")
    for name in ("../document.pdf", r"..\document.pdf", str(node.root / "document.pdf"),
                 "paper.pdf:ads.pdf", "hardlink.pdf", "absent.pdf"):
        failure = call(client, "publish_pdf", filename=name)
        assert failure["isError"] and str(node.root) not in failure["content"][0]["text"]
    assert not node.calls
    assert call(client, "publish_pdf", filename="paper.pdf")["structuredContent"] == ITEM
    tmp, data, _, start = node.calls.pop()
    assert not tmp.exists() and data == b"testing" and not start
    assert (inbox / "paper.pdf").is_file()
    assert call(client, "import_torrent", filename="x.torrent")["structuredContent"] == ITEM
    assert call(client, "import_magnet", magnet=MAGNET)["structuredContent"] == ITEM
    assert call(client, "start_transfer", id=ID)["structuredContent"] == ITEM
    assert call(client, "pause_transfer", id=ID)["structuredContent"] == ITEM
    assert node.calls == [(b"torrent", False), (MAGNET, False), (ID, "start"), (ID, "pause")]
