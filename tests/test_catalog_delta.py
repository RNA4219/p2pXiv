"""署名が指定する新しい目録を、端末内のピアと前版から復元する。"""
import random
import secrets
import socket
import time
from contextlib import closing

import libtorrent as lt
import pytest

import catalog_dht as dht
import catalog_transfer as transfer
from catalog_store import build_catalog
from engine import Node


def _port():
    for port in random.sample(range(49152, 65536), 32):
        with socket.socket() as tcp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            try:
                tcp.bind(("127.0.0.1", port))
                udp.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    pytest.fail("端末内の試験用ポートを確保できませんでした。")


@pytest.mark.parametrize("reopen", [False, True])
def test_delta_on_real_local_peers(tmp_path, monkeypatch, reopen):
    # 内容の長さを変えず 1 件だけ更新する。署名対象も torrent の構成も通常の目録と同じ。
    key = secrets.token_bytes(32)
    publisher = dht.public_key(key)
    items = [dict(id=f"{i:040x}", title=f"sample {i}", abstract="X" * 3200) for i in range(100)]
    old = build_catalog(publisher, items)
    items[50]["title"] = "update 50"
    new = build_catalog(publisher, items)
    assert len(old) == len(new) and len(old) > transfer.PIECE * 4
    infohash, torrent = transfer.make_torrent(new)
    pointer = dht.sign_pointer(key, infohash, 2)
    current = dht.verify_pointer(pointer, publisher=publisher)
    metrics = []
    release = transfer._release

    def record(node, handle):
        if node is reader:
            metrics.append(handle.status().total_payload_download)
        release(node, handle)

    with closing(Node(tmp_path / "source", port=_port())) as source:
        port = source.status()["port"]
        assert port and not source.public
        with closing(Node(tmp_path / "reader", port=_port(), peers=[("127.0.0.1", port)])) as reader:
            if reopen:
                # 接続先は端末内に限定したまま、公開時と同じ情報専用ハンドルの交換を行う。
                assert not reader.session.get_settings()["enable_dht"]
                monkeypatch.setattr(reader, "public", True)
            monkeypatch.setattr(transfer, "_release", record)
            with transfer.seed(source, old) as old_hash:
                previous = transfer.download(reader, old_hash, lambda: False, timeout=25)
                assert previous == old
            with transfer.seed(source, new) as new_hash:
                assert new_hash == current.infohash
                received = transfer.download(reader, new_hash, lambda: False, timeout=25, previous=previous)
                assert received == new
                assert transfer.make_torrent(received) == (infohash, torrent)
            assert reader.catalog_reserved == 0
            assert not list((reader.root / "objects").glob(".catalog-*"))
    if reopen:
        assert metrics[::2] == [0, 0]
        metrics = metrics[1::2]
    assert metrics == [len(old), transfer.PIECE]
    print(f"full={metrics[0]} delta={metrics[1]} reused={len(new) - metrics[1]}")


def test_piece_matching_includes_moves_but_not_partial_mismatches():
    a, b, c = (bytes([i]) * transfer.PIECE for i in range(3))
    last = b"short"
    ti = lt.torrent_info(transfer.make_torrent(b + c + a + last)[1])
    assert list(transfer._matches(ti, a + b + last)) == [(0, b), (2, a), (3, last)]
    assert list(transfer._matches(ti, b"shorter")) == []
    assert list(transfer._matches(ti, b"")) == []


def test_reuse_can_be_cancelled_or_declined():
    previous = b"x" * (3 * transfer.PIECE)
    ti = lt.torrent_info(transfer.make_torrent(previous)[1])

    class Unsupported:
        def add_piece(self, index, piece, flags):
            raise TypeError("add_piece")

    deadline = time.monotonic() + 2
    transfer._reuse(Unsupported(), ti, previous, lambda: False, deadline)
    with pytest.raises(InterruptedError):
        transfer._reuse(Unsupported(), ti, previous, lambda: True, deadline)
