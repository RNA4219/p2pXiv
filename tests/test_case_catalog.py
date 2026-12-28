"""受信済みZIPからの検索・比較を実際のMCPとHTTPの入り口で確認する。"""
from contextlib import nullcontext
from hashlib import sha256
from zipfile import ZipFile, ZIP_DEFLATED
import json

from fastapi.testclient import TestClient
import pytest

from api import create_app
import case_catalog as catalog

HOST = "http://127.0.0.1:8667"
A, B = "1" * 40, "2" * 40
HEAD = {"X-P2PXiv": "1", "Origin": HOST}
AUTH = {"Authorization": "Bearer test-only", "Accept": "application/json, text/event-stream"}


class Library:
    lock = nullcontext()
    public = False

    def __init__(self, root):
        self.root = root
        self.files = {}
        self.rows = {}
        self.add(A, ("PyTorch 日本語", "保持", "旧"))
        self.add(B, ("PyTorch 日本語", "保持", "新"))

    def add(self, key, names):
        folder = self.root / key
        folder.mkdir()
        path = folder / "sample.zip"
        with ZipFile(path, "w", compression=ZIP_DEFLATED) as z:
            z.comment = f"{catalog.PROJECT}/tree/{key}".encode()
            cases = [dict(title=n, folder=n, repro_kind="torch-cpu", status="upstream-reported",
                          category="test", source_url="https://example.invalid/") for n in names]
            z.writestr("catalog.json", json.dumps(dict(schema_version=1, count=len(names), cases=cases)))
            for n in names:
                z.writestr(n + "/example.py", "raise Exception()" + (key if n == names[0] else ""))
        name = sha256(path.read_bytes()).hexdigest() + ".zip"
        path.rename(folder / name)
        self.files[key] = [dict(name=name, size=(folder / name).stat().st_size)]
        self.rows[key] = dict(verified=1, error="")

    def _row(self, key):
        return self.rows[key]

    def _path(self, key, name):
        return self.root / key / name


def rpc(c, name, **args):
    r = c.post("/mcp", headers=AUTH, json=dict(jsonrpc="2.0", id=1, method="tools/call",
                                               params=dict(name=name, arguments=args)))
    assert r.status_code == 200
    return r.json()["result"]


@pytest.fixture
def pair(tmp_path):
    node = Library(tmp_path)
    with TestClient(create_app(node, "test-only"), base_url=HOST, client=("127.0.0.1", 8990)) as c:
        yield node, c


native = pytest.mark.skipif(not catalog.BIN.is_file(), reason="build native/ first")


@native
def test_mcp_offline_and_diff(pair, monkeypatch):
    node, c = pair
    monkeypatch.setattr(catalog.Updates, "_fetch", lambda *_: pytest.fail("unexpected network"))
    data = rpc(c, "search_cases", id=A, q="pYtOrCh 日本", repro_kind="torch-cpu",
               status="upstream-reported")["structuredContent"]
    assert data["total"] == 1 and data["commit"] == A and data["items"][0]["title"] == "PyTorch 日本語"
    assert data["items"][0]["case_url"] == catalog.PROJECT + "/tree/" + A + "/PyTorch%20%E6%97%A5%E6%9C%AC%E8%AA%9E"
    assert rpc(c, "search_cases", id=B, q="absent")["structuredContent"]["total"] == 0
    assert rpc(c, "search_cases", id=A, offset=1, limit=1)["structuredContent"]["items"][0]["title"] == "保持"
    expected = dict(added=["新"], removed=["旧"], changed=["PyTorch 日本語"], unchanged=1)
    assert rpc(c, "compare_cases", id=A, new_id=B)["structuredContent"] == expected
    assert c.post(f"/api/papers/{A}/case-diff/{B}", headers=HEAD).json() == expected
    assert c.post(f"/api/papers/{A}/case-updates", headers=HEAD).status_code == 400


@native
def test_online_compares_metadata_only(pair, monkeypatch):
    node, c = pair
    node.public = True
    requests = []
    path = catalog.checked_zip(node, B)
    def fetch(_):
        requests.append(1)
        return dict(commit=B, sha256=path.stem, **catalog._run("manifest", path))
    monkeypatch.setattr(catalog.Updates, "_fetch", fetch)
    old = c.post(f"/api/papers/{A}/case-updates", headers=HEAD).json()
    new = c.post(f"/api/papers/{B}/case-updates", headers=HEAD).json()
    assert not old["current"] and old["changed"] == ["PyTorch 日本語"]
    assert new["current"] and new["unchanged"] == 3 and not new["added"]
    assert requests == [1]


def test_incomplete_wrong_digest_and_unauthorized(pair):
    node, c = pair
    assert c.post(f"/api/papers/{A}/case-updates").status_code == 403
    assert rpc(c, "search_cases", id="../other")["isError"]
    node.rows[A]["verified"] = 0
    assert rpc(c, "search_cases", id=A)["isError"]
    node.rows[A]["verified"] = 1
    path = catalog.checked_zip(node, A)
    path.write_bytes(b"x" * path.stat().st_size)
    assert rpc(c, "search_cases", id=A)["isError"]
    assert c.post(f"/api/papers/{A}/case-diff/{B}", headers=HEAD).status_code == 400
