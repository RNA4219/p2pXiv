"""受信済みZIPからの検索・比較を実際のMCPとHTTPの入り口で確認する。"""
from contextlib import nullcontext
from hashlib import sha256
from zipfile import ZipFile, ZIP_DEFLATED
import json
from unittest.mock import Mock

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


STAMP = "2026-12-29T10:35:00+09:00"


def mirror(monkeypatch, manifest, *statuses):
    requests = []
    def response(data):
        if isinstance(data, Exception):
            return data
        return Mock(status=200, read=Mock(return_value=json.dumps(data).encode()))

    conn = Mock()
    conn.getresponse.side_effect = [response(x) for status in statuses for x in (manifest, status)]
    conn.request.side_effect = lambda method, path, **kwargs: requests.append((method, path))
    def connect(host, timeout):
        assert host == "jimoto-llm.org" and timeout > 0
        return conn
    monkeypatch.setattr(catalog.http.client, "HTTPSConnection", connect)
    return requests


def metadata(key, **kwargs):
    return dict(dict(repository=catalog.PROJECT, branch="main", commit=B, sha256=key,
                     state="ok", checked_at=STAMP), **kwargs)


@native
def test_sync_failure_and_recovery_are_independent_of_mirror_match(pair, monkeypatch):
    node, client = pair
    node.public = True
    path = catalog.checked_zip(node, B)
    manifest = dict(schema=1, commit=B, sha256=path.stem, **catalog._run("manifest", path))
    later = "2026-12-29T14:55:01+09:00"
    calls = mirror(monkeypatch, manifest,
                   metadata(path.stem, state="stale", attempted_at="2026-12-29T14:15:00+09:00"),
                   metadata(path.stem, checked_at=later))
    clock = Mock(return_value=10)
    monkeypatch.setattr(catalog, "time", Mock(monotonic=clock))
    for key, match in [(A, False), (B, True)]:
        result = client.post(f"/api/papers/{key}/case-updates", headers=HEAD).json()
        assert result["current"] is match
        assert result["source"] == {"checked_at": STAMP, "state": "stale"}
        clock.return_value = 309
    expected = [("GET", catalog.MANIFEST), ("GET", catalog.MANIFEST.replace("changes", "latest"))]
    assert calls == expected
    clock.return_value = 310
    result = client.post(f"/api/papers/{B}/case-updates", headers=HEAD).json()
    assert result["current"] and result["source"] == {"checked_at": later, "state": "ok"}
    assert calls == expected * 2


@pytest.mark.parametrize("bad", [
    TimeoutError(), None, {}, {"branch": "other"}, {"repository": "other"}, {"commit": A},
    {"sha256": "0" * 64}, {"state": "pending"}, {"checked_at": None},
    {"checked_at": "2026-02-30T10:00:00Z"}, {"checked_at": "2026-12-29T10:35:00"},
])
def test_unusable_source_status_preserves_valid_manifest(monkeypatch, bad):
    key = "a" * 64
    data = dict(schema=1, commit=B, sha256=key, manifest={"x": "1234abcd"}, source={"state": "ok"})
    status = metadata(key, **bad) if isinstance(bad, dict) and bad else bad
    mirror(monkeypatch, data, status)
    assert catalog.Updates._fetch() == dict(data, source=None)


def test_bad_manifest_does_not_request_source_status(monkeypatch):
    calls = mirror(monkeypatch, {}, {})
    with pytest.raises(ValueError):
        catalog.Updates._fetch()
    assert calls == [("GET", catalog.MANIFEST)]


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
