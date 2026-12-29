"""実際の libtorrent で登録先だけを検査し、転送や外部接続は行わない。"""
import hashlib
import io
import json
import threading
import time
import zipfile
from contextlib import closing

import libtorrent as lt
import pytest

import archive_checks
import engine
from metainfo import archive_digest, audit_web_seeds, read_torrent


BASE = b"https://jimoto-llm.org/mirror-audit.science/seed/"
DIGEST = hashlib.sha256(b"fixture").hexdigest().encode()
URL = BASE + DIGEST + b".zip"
OTHER = b"https://example.invalid/archive.zip"


def torrent(urls, name=b"snapshot.zip", multi=False):
    info = {b"name": name, b"piece length": 16384,
            b"pieces": hashlib.sha1(b"fixture", usedforsecurity=False).digest()}
    if multi:
        info[b"files"] = [{b"path": [b"data.zip"], b"length": 7}]
    else:
        info[b"length"] = 7
    return lt.bencode({b"info": info, b"url-list": urls, b"httpseeds": [URL, OTHER]})


def test_public_web_seed_and_local_restore(tmp_path, monkeypatch):
    # 公開モードの許可判定を実行する一方、通信層は常に DHT 無効・ループバック限定。
    local_session = engine.make_session
    monkeypatch.setattr(engine, "make_session", lambda port, public: local_session(port, False))
    raw = torrent([OTHER, URL])
    with closing(engine.Node(tmp_path, public=True)) as node:
        item = node.add(raw)
        key = item["id"]
        assert item["status"] == "paused"
        assert list(node.handles[key].url_seeds()) == [URL.decode()]
        assert not node.handles[key].http_seeds()
        assert node.torrent(key) == raw
        other = node.add(torrent(OTHER, name=b"other.zip"))
        assert not node.handles[other["id"]].url_seeds()
        assert not node.handles[other["id"]].http_seeds()
        magnet = node.add("magnet:?xt=urn:btih:" + "b" * 40 + "&ws=" + URL.decode())
        assert not node.handles[magnet["id"]].url_seeds()
    with closing(engine.Node(tmp_path, public=False)) as node:
        assert not node.handles[key].url_seeds()
        assert not node.handles[key].http_seeds()
        assert node.torrent(key) == raw


@pytest.mark.parametrize("url", [
    OTHER, URL.replace(b"https:", b"http:"), URL.replace(b"//", b"//user@"),
    URL.replace(b".org/", b".org:443/"), URL.replace(b".org/", b".org:9443/"),
    URL.replace(b".org/", b".org.example.invalid/"), URL + b"?x", URL + b"#x",
    URL + b"\n", URL + b"\0", URL.replace(b"/seed/", b"/seed/../seed/"),
    URL.replace(b"/seed/", b"/%73eed/"), URL.replace(b"/seed/", b"//seed/"),
    URL.replace(b"/seed/", b"\\seed/"), URL.replace(DIGEST, DIGEST.upper()),
    URL.replace(DIGEST, DIGEST[:-1]), URL.replace(DIGEST, DIGEST + b"0"), URL + b"/",
])
def test_reject_noncanonical_web_seeds(url):
    raw = torrent(url)
    assert not audit_web_seeds(raw, read_torrent(raw)[0])


def test_single_zip_and_bep19_string():
    raw = torrent(URL)
    assert audit_web_seeds(raw, read_torrent(raw)[0]) == [URL.decode()]
    for raw in (torrent(URL, multi=True), torrent(URL, name=b"paper.pdf")):
        assert not audit_web_seeds(raw, read_torrent(raw)[0])


def test_archive_identity_requires_both_names_to_match():
    name = DIGEST.decode() + ".zip"
    assert archive_digest([URL.decode()], name) == DIGEST.decode()
    assert not archive_digest([URL.decode()], "snapshot.zip")
    assert not archive_digest([URL.decode()], "a" * 64 + ".zip")
    assert not archive_digest([], name)


def sample_archive(root, edition, *, mismatch=False):
    # 既に手元に届いた ZIP を用意。外部のピア・Web Seed には接続しない。
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("edition.txt", edition)
    data = buf.getvalue()
    digest = "0" * 64 if mismatch else hashlib.sha256(data).hexdigest()
    name = digest + ".zip"
    info = {b"name": name.encode(), b"length": len(data), b"piece length": 16384,
            b"pieces": hashlib.sha1(data, usedforsecurity=False).digest()}
    raw = lt.bencode({b"info": info, b"url-list": BASE + name.encode(),
                      b"p2pxiv": json.dumps({"title": "Archive sample " + edition}).encode()})
    key = str(lt.torrent_info(raw).info_hashes().v1)
    path = root / "objects" / key / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return key, path, raw


def wait_archive(node, key, result):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        item = node.get(key)
        if item["archive"]["result"] == result:
            return item
        time.sleep(.08)
    pytest.fail(f"archive {item['archive']['result']} / {item['status']} / {item['error']}")


def test_archive_versions_and_restart(tmp_path):
    a, first, raw_a = sample_archive(tmp_path, "A")
    b, second, raw_b = sample_archive(tmp_path, "B")
    original = first.read_bytes()
    with closing(engine.Node(tmp_path)) as node:
        assert node.add(raw_a)["archive"]["result"] == "pending"
        node.action(a, "start")
        node.add(raw_b, start=True)
        before = wait_archive(node, a, "verified")
        assert before["sha256"] == first.stem and before["archive"]["saved_at"]
        wait_archive(node, b, "verified")
        node.action(b, "pause")
        assert {p["id"] for p in node.search()} == {a, b}
        assert first.read_bytes() == original and node.torrent(a) == raw_a
    first.write_bytes(b"x" * len(original))
    second.unlink()
    with closing(engine.Node(tmp_path)) as node:
        changed = wait_archive(node, a, "mismatch")
        missing = wait_archive(node, b, "missing")
        assert changed["status"] == missing["status"] == "error"
        assert not changed["sha256"] and not missing["sha256"]
        assert changed["archive"]["saved_at"] == before["archive"]["saved_at"]
        assert changed["archive"]["checked_at"] > before["archive"]["checked_at"]
        assert not node._row(a)["active"] and not node._row(b)["active"]
        with pytest.raises(ValueError, match="SHA-256"):
            node.action(a, "start")
        first.write_bytes(original)
        assert node.recheck_archive(a)["archive"]["result"] == "checking"
        restored = wait_archive(node, a, "verified")
        assert restored["status"] == "paused" and restored["sha256"] == first.stem
        assert restored["archive"]["saved_at"] == before["archive"]["saved_at"]
        assert not second.exists()


def test_archive_rejects_wrong_hash_at_completion(tmp_path):
    key, path, raw = sample_archive(tmp_path, "bad", mismatch=True)
    with closing(engine.Node(tmp_path)) as node:
        node.add(raw, start=True)
        item = wait_archive(node, key, "mismatch")
        assert item["status"] == "error" and item["archive"]["saved_at"] is None
        assert not item["sha256"] and path.exists()
        assert not node._row(key)["verified"] and not node._row(key)["active"]


def test_pause_during_single_recheck_is_preserved(tmp_path, monkeypatch):
    key, path, raw = sample_archive(tmp_path, "pause")
    entered, release = threading.Event(), threading.Event()
    calls = []
    digest = archive_checks.sha256

    def delayed_digest(file):
        calls.append(file)
        entered.set()
        assert release.wait(10)
        return digest(file)

    with closing(engine.Node(tmp_path)) as node:
        node.add(raw, start=True)
        before = wait_archive(node, key, "verified")
        monkeypatch.setattr(archive_checks, "sha256", delayed_digest)
        try:
            assert node.recheck_archive(key)["status"] == "checking"
            assert entered.wait(5)
            again = node.recheck_archive(key)
            assert again["archive"]["result"] == "checking" and not again["sha256"]
            with pytest.raises(ValueError, match="転送状態"):
                node.action(key, "start")
            node.action(key, "pause")
        finally:
            release.set()
        item = wait_archive(node, key, "verified")
        assert calls == [path]
        assert item["status"] == "paused" and item["sha256"] == path.stem
        assert item["archive"]["saved_at"] == before["archive"]["saved_at"]
        assert item["archive"]["checked_at"] > before["archive"]["checked_at"]


def test_archive_worker_failure_allows_manual_recovery(tmp_path, monkeypatch):
    key, path, raw = sample_archive(tmp_path, "retry")

    def unavailable(_):
        raise RuntimeError("照合ワーカーの内部エラー")

    with closing(engine.Node(tmp_path)) as node:
        with monkeypatch.context() as patch:
            patch.setattr(archive_checks, "sha256", unavailable)
            node.add(raw, start=True)
            item = wait_archive(node, key, "unreadable")
            assert item["error"] == engine.ARCHIVE_ERRORS["unreadable"]
            assert item["archive"]["saved_at"] is None and not item["sha256"]
            with pytest.raises(ValueError, match="ZIPを読み取れません"):
                node.action(key, "start")
        node.recheck_archive(key)
        recovered = wait_archive(node, key, "verified")
        assert recovered["status"] == "paused" and not recovered["error"]
        assert recovered["sha256"] == path.stem and recovered["archive"]["saved_at"]
