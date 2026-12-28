"""署名で指定された書誌だけを扱う、通常の単一ファイル v1 Torrent。"""
from __future__ import annotations

import hashlib
import re
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import libtorrent as lt

from catalog_store import MAX_CATALOG_BYTES

NAME = "p2pxiv-catalog.json"
PIECE = 64 * 1024
F = lt.torrent_flags


def _v1(data):
    # BEP 3 の相互運用に必要な v1 のピースおよび info hash。
    return hashlib.sha1(data, usedforsecurity=False).digest()


def make_torrent(raw: bytes) -> tuple[str, bytes]:
    if not 0 < len(raw) <= MAX_CATALOG_BYTES:
        raise ValueError("目録のサイズを確認してください。")
    pieces = b"".join(_v1(raw[i:i + PIECE]) for i in range(0, len(raw), PIECE))
    info = {b"name": NAME.encode(), b"length": len(raw), b"piece length": PIECE, b"pieces": pieces}
    return _v1(lt.bencode(info)).hex(), lt.bencode({b"info": info})


def check_info(ti, expected):
    raw = ti.info_section()
    info = lt.bdecode(raw)
    if (not isinstance(info, dict) or set(info) != {b"name", b"length", b"piece length", b"pieces"}
            or info[b"name"] != NAME.encode() or not isinstance(info[b"length"], int)
            or not 0 < info[b"length"] <= MAX_CATALOG_BYTES or info[b"piece length"] != PIECE
            or ti.num_files() != 1 or ti.files().file_path(0) != NAME
            or _v1(raw).hex() != expected or lt.bencode(info) != raw):
        raise ValueError("書誌目録の Torrent 形式が一致しません。")
    return info[b"length"]


def _add(node, params, folder):
    params.flags = ((params.flags | F.override_web_seeds | F.override_trackers | F.disable_lsd
                     | F.duplicate_is_error) & ~(F.auto_managed | F.paused))
    if not node.public:
        params.flags |= F.disable_dht | F.disable_pex
    params.save_path = str(folder)
    with node.lock:
        return node.session.add_torrent(params)


def _release(node, handle):
    with node.lock:
        handle.pause()
        node.session.remove_torrent(handle)
    # Windows では libtorrent のディスクスレッドが少し遅れてハンドルを解放する。
    for _ in range(50):
        if not handle.is_valid():
            break
        time.sleep(0.02)


def _scratch(node):
    return tempfile.TemporaryDirectory(prefix=".catalog-", dir=node.root / "objects")


@contextmanager
def seed(node, raw):
    infohash, torrent = make_torrent(raw)
    with _scratch(node) as folder:
        with node.lock:
            node._ensure_space(len(raw))
            (Path(folder) / NAME).write_bytes(raw)
        params = lt.add_torrent_params()
        params.ti = lt.torrent_info(torrent)
        handle = _add(node, params, folder)
        try:
            yield infohash
        finally:
            _release(node, handle)


def download(node, infohash, cancelled, *, timeout=120):
    if not re.fullmatch("[0-9a-f]{40}", infohash):
        raise ValueError("目録の識別子を確認してください。")
    params = lt.parse_magnet_uri("magnet:?xt=urn:btih:" + infohash)
    params.flags |= F.upload_mode | F.default_dont_download
    deadline = time.monotonic() + timeout
    reserved = 0
    connect_at = 0
    with _scratch(node) as folder:
        handle = _add(node, params, folder)
        try:
            while time.monotonic() < deadline:
                if cancelled():
                    raise InterruptedError("目録の同期を取り消しました。")
                status = handle.status()
                if status.errc.value():
                    raise OSError("目録の受信に失敗しました。")
                if status.has_metadata and not reserved:
                    size = check_info(handle.torrent_file(), infohash)
                    with node.lock:
                        node._ensure_space(size)
                        node.catalog_reserved += size
                        reserved = size
                    handle.prioritize_files([4])
                    handle.unset_flags(F.default_dont_download | F.upload_mode)
                elif reserved and status.is_seeding:
                    path = Path(folder) / NAME
                    if path.is_symlink() or not path.is_file() or path.stat().st_size != reserved:
                        raise ValueError("受信した目録のサイズを確認できません。")
                    raw = path.read_bytes()
                    if make_torrent(raw)[0] != infohash:
                        raise ValueError("目録の内容が署名された参照先と一致しません。")
                    return raw
                if time.monotonic() >= connect_at:
                    for peer in node.peers:
                        handle.connect_peer(peer)
                    connect_at = time.monotonic() + 5
                node.stopping.wait(0.15)
            raise TimeoutError("目録の受信がタイムアウトしました。")
        finally:
            with node.lock:
                node.catalog_reserved -= reserved
            _release(node, handle)
