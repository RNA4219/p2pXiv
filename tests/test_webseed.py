"""実際の libtorrent で登録先だけを検査し、転送や外部接続は行わない。"""
import hashlib
from contextlib import closing

import libtorrent as lt
import pytest

import engine
from metainfo import audit_web_seeds, read_torrent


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
