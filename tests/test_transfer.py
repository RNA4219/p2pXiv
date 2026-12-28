"""インターネットに接続せずに BitTorrent の実データを交換する。"""
import hashlib
import shutil
import socket
import struct
import subprocess
import threading
import time
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import libtorrent as lt
import pytest

from engine import Node
from metainfo import create_pdf, read_torrent

LOCAL = "127.0.0.1"
SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "01-torrent-delivery.pdf"


def wait_for(test, timeout=25):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if test():
            return
        time.sleep(0.1)
    raise AssertionError("転送が制限時間内に完了しませんでした。")


def received(node, key):
    def ready():
        item = node.get(key)
        assert not item["error"], item["error"]
        return item["has_pdf"] and item["status"] == "seeding"
    wait_for(ready)
    return node.pdf(key).read_bytes()


def free_port():
    with socket.socket() as sock:
        sock.bind((LOCAL, 0))
        return sock.getsockname()[1]


def ordinary_torrent(file):
    fs = lt.file_storage()
    fs.add_file(file.name, file.stat().st_size)
    tor = lt.create_torrent(fs, 16384, lt.create_torrent.v1_only)
    lt.set_piece_hashes(tor, str(file.parent))
    return lt.bencode(tor.generate())


def test_metadata_does_not_change_swarm(tmp_path):
    first, _ = create_pdf(SAMPLE, {"title": "初稿"})
    second, _ = create_pdf(SAMPLE, {"title": "訂正した題名"})
    assert first != second
    assert lt.torrent_info(first).info_hashes() == lt.torrent_info(second).info_hashes()
    assert read_torrent(ordinary_torrent(SAMPLE))[2]["title"] == SAMPLE.stem
    with closing(Node(tmp_path)) as n:
        result = n.publish(SAMPLE, {"title": "論文の配布", "authors": "見本"})
        assert result["status"] == "paused"
        assert len(n.search("配布")) == 1
        with pytest.raises(ValueError):
            n.add(first)
        with pytest.raises(ValueError):
            n.add(b"invalid")
        with pytest.raises(ValueError):
            n.add("magnet:?dn=nohash")
        with pytest.raises(ValueError):
            n.publish(SAMPLE, {"authors": "x" * 301})
        assert n.get(result["id"])["sha256"] == hashlib.sha256(SAMPLE.read_bytes()).hexdigest()
    with closing(Node(tmp_path)) as n:
        assert n.get(result["id"])["status"] == "paused"
        assert n.pdf(result["id"]).read_bytes() == SAMPLE.read_bytes()


@pytest.mark.parametrize("kind", ["metainfo", "magnet"])
def test_exchange(tmp_path, kind):
    # ピース境界をまたぐサイズの通信。原稿は書き換えない。
    file = tmp_path / "論文.pdf"
    file.write_bytes(SAMPLE.read_bytes() + b" " * (512 * 1024))
    with closing(Node(tmp_path / "one")) as a:
        s = a.publish(file, {"title": "配布実験"}, start=True)
        key = s["id"]
        wait_for(lambda: a.get(key)["status"] == "seeding")
        with closing(Node(tmp_path / "two", peers=[(LOCAL, a.status()["port"])])) as b:
            item = b.add(s["magnet"] if kind == "magnet" else a.torrent(key))
            assert item["status"] == "paused"
            assert not item["has_pdf"]
            b.action(key, "start")
            assert received(b, key) == file.read_bytes()
            assert str(lt.torrent_info(b.torrent(key)).info_hashes().v1) == key
            assert b.action(key, "pause")["status"] == "paused"


@contextmanager
def local_tracker(port):
    # aria2 にテスト用のピアを1件だけ通知する。ファイルは送らない。
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            peers = socket.inet_aton(LOCAL) + struct.pack(">H", port) if port else b""
            body = lt.bencode({b"interval": 5, b"peers": peers})
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer((LOCAL, 0), Handler) as tracker:
        worker = threading.Thread(target=tracker.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://{LOCAL}:{tracker.server_port}/announce"
        finally:
            tracker.shutdown()
            worker.join()


def aria(directory, torrent, port, tracker, seed):
    return [shutil.which("aria2c"), "--no-conf=true", "--no-netrc=true",
            "--no-proxy=127.0.0.1,localhost", "--async-dns=false",
            "--enable-dht=false", "--enable-dht6=false", "--enable-peer-exchange=false",
            "--bt-enable-lpd=false", "--disable-ipv6=true", "--interface=" + LOCAL,
            "--listen-port=" + str(port), "--dir=" + str(directory), "--check-integrity=true",
            "--seed-time=" + ("2" if seed else "0"), "--bt-tracker=" + tracker,
            "--file-allocation=none", "--summary-interval=0", "--console-log-level=warn", str(torrent)]


@pytest.mark.skipif(not shutil.which("aria2c"), reason="aria2c がありません")
def test_aria2_downloads_from_p2pxiv(tmp_path):
    with closing(Node(tmp_path / "publisher")) as publisher:
        item = publisher.publish(SAMPLE, {"title": "相互運用試験"}, start=True)
        wait_for(lambda: publisher.get(item["id"])["status"] == "seeding"
                 and publisher.status()["port"] > 0)
        torrent = tmp_path / "paper.torrent"
        torrent.write_bytes(publisher.torrent(item["id"]))
        with local_tracker(publisher.status()["port"]) as tracker:
            r = subprocess.run(aria(tmp_path, torrent, free_port(), tracker, False),
                               timeout=32, capture_output=True)
            assert r.returncode == 0, (r.stdout + r.stderr)[-600:]
        assert (tmp_path / SAMPLE.name).read_bytes() == SAMPLE.read_bytes()


@pytest.mark.skipif(not shutil.which("aria2c"), reason="aria2c がありません")
def test_p2pxiv_downloads_from_aria2(tmp_path):
    torrent = tmp_path / "ordinary.torrent"
    source = tmp_path / "plain.pdf"
    source.write_bytes(SAMPLE.read_bytes())
    raw = ordinary_torrent(source)
    assert b"p2pxiv" not in lt.bdecode(raw)
    torrent.write_bytes(raw)
    port = free_port()
    with local_tracker(None) as tracker:
        proc = subprocess.Popen(aria(tmp_path, torrent, port, tracker, True),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            def listening():
                assert proc.poll() is None, proc.stdout.read()[-600:]
                with socket.socket() as probe:
                    probe.settimeout(0.2)
                    return probe.connect_ex((LOCAL, port)) == 0
            wait_for(listening, 8)
            with closing(Node(tmp_path / "reader", peers=[(LOCAL, port)])) as reader:
                item = reader.add(raw, start=True)
                assert received(reader, item["id"]) == SAMPLE.read_bytes()
                assert reader.torrent(item["id"]) == raw
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.communicate(timeout=8)
