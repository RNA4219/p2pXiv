"""インターネットに接続せずに BitTorrent の実データを交換する。"""
import hashlib
import random
import shutil
import socket
import struct
import subprocess
import threading
import time
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import libtorrent as lt
import pytest

import catalog_transfer
import engine
import peer_discovery
from engine import LOW_SPACE, NO_SPACE_INFO, Node
from metainfo import create_pdf, read_torrent

LOCAL = "127.0.0.1"
SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "01-torrent-delivery.pdf"


def test_public_auto_port_and_reconnect_defaults(monkeypatch):
    create = Mock()
    monkeypatch.setattr(lt, "session", create)
    pick = Mock(return_value=53111)
    monkeypatch.setattr(engine, "public_port", pick)
    engine.make_session(0, True)
    settings = create.call_args.args[0]
    assert settings["listen_interfaces"] == "0.0.0.0:53111"
    assert settings["min_reconnect_time"] == 5
    assert settings["enable_dht"] and settings["enable_outgoing_utp"]
    engine.make_session(52345, True)
    assert create.call_args.args[0]["listen_interfaces"] == "0.0.0.0:52345"
    engine.make_session(0, False)
    assert create.call_args.args[0]["listen_interfaces"] == "127.0.0.1:0"
    pick.assert_called_once_with()


def test_discovery_retries_only_while_disconnected(monkeypatch):
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(peer_discovery, "time", SimpleNamespace(monotonic=lambda: clock.now))
    handle = Mock()
    state = SimpleNamespace(is_seeding=False, paused=False, announcing_to_dht=True, num_peers=0)
    retry = peer_discovery.PeerRetry()
    for now, peers in [(11, 0), (12, 1), (23, 0)]:
        clock.now, state.num_peers = now, peers
        retry.check(handle, state)
    clock.now = 24
    for key, value in [("paused", True), ("announcing_to_dht", False), ("is_seeding", True)]:
        setattr(state, key, value)
        blocked = peer_discovery.PeerRetry()
        blocked.due = clock.now
        blocked.check(handle, state)
        if key != "announcing_to_dht":
            assert blocked.remaining == 0
        setattr(state, key, not value)
    handle.force_dht_announce.assert_not_called()
    for now, count in [(24, 1), (25, 1), (53, 1), (54, 2), (120, 2)]:
        clock.now = now
        retry.check(handle, state)
        assert handle.force_dht_announce.call_count == count


def test_public_seed_reannounce_stops_after_upload_or_deadline(monkeypatch):
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(peer_discovery, "time", SimpleNamespace(monotonic=lambda: clock.now))
    handle = Mock()
    state = SimpleNamespace(is_seeding=True, paused=False, announcing_to_dht=True,
                            num_peers=0, total_payload_upload=0)
    seed = peer_discovery.PeerRetry(seed=True)
    late = peer_discovery.PeerRetry(seed=True)
    clock.now = 12
    seed.check(handle, state)
    state.total_payload_upload = 412
    clock.now = 42
    seed.check(handle, state)
    state.total_payload_upload = 0
    clock.now = 90
    late.check(handle, state)
    assert seed.remaining == late.remaining == 0
    handle.force_dht_announce.assert_called_once_with()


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
    # TCP の自動割当てが連番だと UDP の予約範囲に続けて当たるため、候補を分散する。
    for port in random.sample(range(49152, 65536), 32):
        with socket.socket() as tcp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            try:
                tcp.bind((LOCAL, port))
                udp.bind((LOCAL, port))
            except OSError as exc:
                last_error = exc
                continue
            return port
    raise RuntimeError("端末内のテスト用ポートを確保できませんでした。") from last_error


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


def test_shared_storage_budget(tmp_path, monkeypatch):
    first = ordinary_torrent(SAMPLE)
    second = ordinary_torrent(SAMPLE.with_name("02-file-checksums.pdf"))
    size = SAMPLE.stat().st_size
    other = SAMPLE.with_name("02-file-checksums.pdf").stat().st_size
    with closing(Node(tmp_path)) as node:
        monkeypatch.setattr(node, "_free_bytes", lambda: size + other - 1)
        a = node.add(first, start=True)["id"]
        assert node.status()["storage"]["reserved"] == size
        with pytest.raises(ValueError, match=LOW_SPACE):
            node.add(second, start=True)
        assert len(node.search()) == 1
        b = node.add(second)["id"]
        with pytest.raises(ValueError, match=LOW_SPACE):
            node.action(b, "start")
        assert node.get(b)["status"] == "paused"
        assert node.status()["storage"]["available"] == other - 1
        monkeypatch.setattr(node, "_free_bytes", lambda: size + other)
        node.action(b, "start")
        assert node.status()["storage"]["reserved"] == size + other
        with node.lock:
            monkeypatch.setattr(node, "_free_bytes", lambda: size)
            node._guard_space()
        assert node.get(b)["error"] == LOW_SPACE and not node.get(a)["error"]
        assert node.status()["storage"]["reserved"] == size
        node.action(a, "pause")
        assert node.status()["storage"]["reserved"] == 0
        monkeypatch.setattr(node, "_free_bytes", lambda: None)
        with pytest.raises(ValueError, match=NO_SPACE_INFO):
            node.action(b, "start")
        assert node.status()["storage"]["available"] is None
        monkeypatch.setattr(node, "_free_bytes", lambda: other)
        assert not node.action(b, "start")["error"]
    monkeypatch.setattr(Node, "_free_bytes", lambda self: 0)
    with closing(Node(tmp_path)) as node:
        assert node.get(b)["error"] == LOW_SPACE
        assert node.status()["storage"]["reserved"] == 0


def test_metadata_only_cancel_and_restart(tmp_path):
    with closing(Node(tmp_path)) as node:
        key = node.add("magnet:?xt=urn:btih:" + "a" * 40)["id"]
        assert node.request_metadata(key)["metadata_only"]
        assert node.status()["storage"]["reserved"] == 0
        assert node.status()["storage"]["unknown"] == 1
        with pytest.raises(ValueError, match="転送状態"):
            node.action(key, "start")
        assert node.action(key, "pause")["status"] == "paused"
        assert node.status()["storage"]["unknown"] == 0
        node.request_metadata(key)
    with closing(Node(tmp_path)) as node:
        assert node.get(key)["status"] == "paused"
        assert not node.get(key)["metadata_only"]


def test_seeding_does_not_reserve_download_space(tmp_path, monkeypatch):
    with closing(Node(tmp_path)) as node:
        key = node.publish(SAMPLE, {})["id"]
        monkeypatch.setattr(node, "_free_bytes", lambda: 0)
        assert not node.action(key, "start")["error"]
        assert node.status()["storage"]["reserved"] == 0
        with pytest.raises(ValueError, match=LOW_SPACE):
            node.publish(SAMPLE.with_name("02-file-checksums.pdf"), {})


def test_catalog_reopens_after_metadata_on_loopback(tmp_path, monkeypatch):
    raw = b'{"items":[]}'
    with closing(Node(tmp_path / "one", port=free_port())) as a:
        wait_for(lambda: a.status()["port"])
        with closing(Node(tmp_path / "two", peers=[(LOCAL, a.status()["port"])])) as b:
            # セッションは端末内限定のまま、公開時のハンドル交換を実行する。
            assert not b.session.get_settings()["enable_dht"]
            monkeypatch.setattr(b, "public", True)
            with catalog_transfer.seed(a, raw) as infohash:
                assert catalog_transfer.download(b, infohash, lambda: False, timeout=25) == raw
            assert b.catalog_reserved == 0 and not b.session.get_torrents()


@pytest.mark.parametrize("kind", ["metainfo", "magnet", "review", "public-review", "public-auto"])
def test_exchange(tmp_path, kind, monkeypatch):
    # ピース境界をまたぐサイズの通信。原稿は書き換えない。
    file = tmp_path / "論文.pdf"
    file.write_bytes(SAMPLE.read_bytes() + b" " * (512 * 1024))
    with closing(Node(tmp_path / "one", port=free_port())) as a:
        s = a.publish(file, {"title": "配布実験"}, start=True)
        key = s["id"]
        wait_for(lambda: a.status()["port"] and a.get(key)["status"] == "seeding")
        with closing(Node(tmp_path / "two", peers=[(LOCAL, a.status()["port"])])) as b:
            if kind.startswith("public-"):
                assert not b.session.get_settings()["enable_dht"]
                monkeypatch.setattr(b, "public", True)
            item = b.add(a.torrent(key) if kind == "metainfo" else s["magnet"])
            original = b.handles[key]
            assert item["status"] == "paused"
            assert not item["has_pdf"]
            if kind.endswith("review"):
                assert b.request_metadata(key)["metadata_only"]
                wait_for(lambda: b.get(key)["has_torrent"])
                preview = b.get(key)
                assert preview["status"] == "paused" and preview["files"] == s["files"]
                assert preview["size"] == file.stat().st_size and not preview["has_pdf"]
                assert b.handles[key].status().total_payload_download == 0
                with monkeypatch.context() as low:
                    low.setattr(b, "_free_bytes", lambda: 0)
                    with pytest.raises(ValueError, match=LOW_SPACE):
                        b.action(key, "start")
            b.action(key, "start")
            assert received(b, key) == file.read_bytes()
            assert (b.handles[key] != original) == kind.startswith("public-")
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
    with closing(Node(tmp_path / "publisher", port=free_port())) as publisher:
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
