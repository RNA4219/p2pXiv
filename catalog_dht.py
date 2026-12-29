"""BEP 44/46 の署名付き目録参照。公開を選んだ場合だけ Mainline DHT を利用する。

libtorrent 2.0.16 の Python 版 dht_put_mutable_item は文字列を格納し、
再告知でも seq を増やす。辞書と署名をそのまま送れるよう、この用途だけ
BEP 5 の KRPC を使う。ピア探索とファイル転送は従来どおり libtorrent が担う。
"""
from __future__ import annotations

import hashlib
import ipaddress
import re
import secrets
import socket
import threading
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlsplit

import libtorrent as lt
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

REANNOUNCE_SECONDS = 3600
_MAX_SEQUENCE = (1 << 63) - 1
_K = 8
_MAX_GET = 32
_PARALLEL = 4
_LOOKUP_TIMEOUT = 8.0
_BATCH_TIMEOUT = 1.0
_Endpoint = tuple[str, int]


def _hex(value: str, size: int | None = None) -> bytes:
    if (not isinstance(value, str) or len(value) > 128
            or (size is not None and len(value) != size * 2)
            or not re.fullmatch(r"(?:[0-9a-fA-F]{2})*", value)):
        raise ValueError("目録の鍵、署名、識別子または salt の形式が正しくありません。")
    return bytes.fromhex(value)


def public_key(seed: bytes) -> str:
    return Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes_raw().hex()


def target_id(publisher: str, salt: str = "") -> bytes:
    """BEP 44 が定義する公開鍵と salt の検索先。署名検証は別に行う。"""
    return hashlib.sha1(_hex(publisher, 32) + _hex(salt), usedforsecurity=False).digest()


def magnet(publisher: str, salt: str = "") -> str:
    key, suffix = _hex(publisher, 32), _hex(salt)
    return "magnet:?xs=urn:btpk:" + key.hex() + ("&s=" + suffix.hex() if suffix else "")


def parse_magnet(uri: str) -> tuple[str, str]:
    if not isinstance(uri, str) or len(uri) > 512 or not uri.isascii() or not uri.isprintable():
        raise ValueError("目録用マグネットリンクを確認してください。")
    parts = urlsplit(uri)
    params = parse_qsl(parts.query, strict_parsing=True, keep_blank_values=True, max_num_fields=2)
    query = dict(params)
    if (parts.scheme != "magnet" or parts.netloc or parts.path or parts.fragment
            or len(params) != len(query) or set(query) - {"xs", "s"}
            or not query.get("xs", "").startswith("urn:btpk:")):
        raise ValueError("目録用マグネットリンクを確認してください。")
    return _hex(query["xs"][9:], 32).hex(), _hex(query.get("s", "")).hex()


def _fields(infohash: str, seq: int, salt: str) -> dict:
    if type(seq) is not int or not 0 <= seq <= _MAX_SEQUENCE:
        raise ValueError("目録のシーケンス番号が不正です。")
    fields = {b"seq": seq, b"v": {b"ih": _hex(infohash, 20)}}
    if salt:
        fields[b"salt"] = _hex(salt)
    return fields


def _signed_bytes(fields: dict) -> bytes:
    # BEP 44 の署名対象はキー順に bencode した辞書の両端の d と e を除いた部分。
    return lt.bencode(fields)[1:-1]


@dataclass(frozen=True, slots=True)
class Pointer:
    publisher: str
    salt: str
    seq: int
    infohash: str
    signature: str

    @property
    def magnet(self) -> str:
        return magnet(self.publisher, self.salt)


def sign_pointer(seed: bytes, infohash: str, seq: int, salt: str = "") -> Pointer:
    key = Ed25519PrivateKey.from_private_bytes(seed)
    fields = _fields(infohash, seq, salt)
    signature = key.sign(_signed_bytes(fields))
    return Pointer(key.public_key().public_bytes_raw().hex(), _hex(salt).hex(), seq,
                   fields[b"v"][b"ih"].hex(), signature.hex())


def _check_version(candidate: Pointer, previous: Pointer) -> None:
    if candidate.seq < previous.seq:
        raise ValueError("既知の目録より古いシーケンス番号です。")
    if candidate.seq == previous.seq and candidate.infohash != previous.infohash:
        raise ValueError("同じシーケンス番号の目録が競合しています。")


def verify_pointer(pointer: Pointer, *, publisher: str, salt: str = "",
                   previous: Pointer | None = None) -> Pointer:
    """購読先を照合し、署名済みの同一内容に限って同じ番号での再告知を許可する。"""
    key = _hex(publisher, 32)
    if (not isinstance(pointer, Pointer) or _hex(pointer.publisher, 32) != key
            or _hex(pointer.salt) != _hex(salt)):
        raise ValueError("購読先の公開鍵または salt が一致しません。")
    fields = _fields(pointer.infohash, pointer.seq, pointer.salt)
    signature = _hex(pointer.signature, 64)
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(signature, _signed_bytes(fields))
    except InvalidSignature:
        raise ValueError("目録の署名を確認できません。") from None
    verified = Pointer(key.hex(), salt.lower(), pointer.seq, pointer.infohash.lower(), signature.hex())
    if previous is not None:
        _check_version(verified, verify_pointer(previous, publisher=publisher, salt=salt))
    return verified


def _item(reply: dict, publisher: str, salt: str) -> Pointer | None:
    value = reply.get(b"v")
    signature = reply.get(b"sig")
    if (reply.get(b"k") != bytes.fromhex(publisher)
            or reply.get(b"salt", bytes.fromhex(salt)) != bytes.fromhex(salt)
            or not isinstance(value, dict) or set(value) != {b"ih"}
            or not isinstance(value[b"ih"], bytes) or not isinstance(signature, bytes)):
        return None
    pointer = Pointer(publisher, salt, reply.get(b"seq"), value[b"ih"].hex(), signature.hex())
    try:
        return verify_pointer(pointer, publisher=publisher, salt=salt)
    except ValueError:
        return None


def _routable(addr: _Endpoint) -> bool:
    ip = ipaddress.IPv4Address(addr[0])
    return (1024 <= addr[1] <= 65535 and ip.is_global and not ip.is_multicast
            and not ip.is_reserved and not ip.is_loopback and not ip.is_link_local)


def _nodes(compact: bytes):
    if not isinstance(compact, bytes) or len(compact) % 26 or len(compact) > 26 * 32:
        return
    for i in range(0, len(compact), 26):
        node = compact[i:i+20]
        addr = (socket.inet_ntoa(compact[i+20:i+24]), int.from_bytes(compact[i+24:i+26], "big"))
        if _routable(addr) and node != bytes(20):
            yield addr, node


def _reply(packet: bytes, transaction: bytes, expected: bytes | None, *, bootstrap=False) -> dict | None:
    if not 0 < len(packet) <= 1500:
        return None
    try:
        message = lt.bdecode(packet)
        if not isinstance(message, dict) or message.get(b"t") != transaction or message.get(b"y") != b"r":
            return None
        reply = message.get(b"r")
        if not isinstance(reply, dict):
            return None
        node = reply.get(b"id")
        if not isinstance(node, bytes) or len(node) != 20 or node == bytes(20):
            return None
        if expected is not None and expected != node:
            return None
        if lt.bencode(message) == packet:
            return reply
        # 一部の初期ルーターは応答の最後に実装バージョンを追記する。
        # find_node の外側に限ってこの並びも厳密に再構成する。署名付き get/put の検査は共通。
        if (bootstrap and expected is None and set(message) == {b"ip", b"r", b"t", b"v", b"y"}
                and isinstance(message[b"v"], bytes) and len(message[b"v"]) <= 32
                and set(reply) == {b"id", b"nodes"} and isinstance(reply[b"nodes"], bytes)):
            version = message.pop(b"v")
            alternative = lt.bencode(message)[:-1] + b"1:v" + lt.bencode(version) + b"e"
            if packet == alternative:
                return reply
        return None
    except (RuntimeError, ValueError, TypeError, OverflowError, RecursionError):
        return None


@dataclass(frozen=True, slots=True)
class _Contact:
    addr: _Endpoint
    node: bytes
    token: bytes
    pointer: Pointer | None


class DHTClient:
    """Mainline DHT の IPv4 クライアント。購読時に明示した発行者だけを照会する。"""

    def __init__(self, *, public: bool = False):
        self.public = public is True
        self._id = secrets.token_bytes(20)
        self._cache: tuple[_Contact, ...] = ()
        self._routers: tuple[_Endpoint, ...] = ()
        self._resolver: threading.Thread | None = None
        self._lock = threading.Lock()

    def _resolve(self):
        # libtorrent 標準の接続先のみ。応答から得たホスト名を DNS に渡さない。
        try:
            records = socket.getaddrinfo("dht.libtorrent.org", 25401, socket.AF_INET, socket.SOCK_DGRAM)
        except OSError:
            return
        self._routers = tuple(dict.fromkeys(addr for *_, addr in records if _routable(addr)))[:2]

    def _bootstrap(self):
        # DNS が停止していても、同期ワーカーとプロセス終了を待たせ続けない。
        if not self._routers:
            if self._resolver is None or not self._resolver.is_alive():
                self._resolver = threading.Thread(target=self._resolve, daemon=True, name="p2pxiv-dht-dns")
                self._resolver.start()
            self._resolver.join(timeout=1.5)
        return self._routers

    def _query(self, sock, method, requests, deadline):
        """同じソケットで get と put を行い、送信元・取引ID・紹介されたノードIDを照合する。"""
        pending = {}
        until = min(deadline, time.monotonic() + _BATCH_TIMEOUT)
        for addr, node, args in requests:
            if not _routable(addr) or time.monotonic() >= until:
                continue
            tx = secrets.token_bytes(6)
            # BEP 43。本クライアントは他ノード向けの中継や保存を提供しない。
            message = {b"t": tx, b"y": b"q", b"q": method, b"ro": 1, b"a": {b"id": self._id, **args}}
            try:
                sock.sendto(lt.bencode(message), addr)
            except OSError:
                continue
            pending[addr] = (tx, node)
        for _ in range(32):
            remaining = until - time.monotonic()
            if not pending or remaining <= 0:
                break
            try:
                sock.settimeout(remaining)
                packet, addr = sock.recvfrom(1501)
            except TimeoutError:
                break
            except OSError:
                continue
            if addr in pending:
                reply = _reply(packet, *pending[addr], bootstrap=method == b"find_node")
                if reply is not None:
                    del pending[addr]
                    yield addr, reply

    def _lookup(self, sock, publisher, salt):
        target = target_id(publisher, salt)
        target_num = int.from_bytes(target, "big")

        def distance(node):
            return int.from_bytes(node, "big") ^ target_num

        deadline = time.monotonic() + _LOOKUP_TIMEOUT
        args = {b"target": target}
        queue = {contact.addr: contact.node for contact in self._cache}
        routers = [(addr, None, args) for addr in self._bootstrap()] if len(queue) < _K else []
        rounds = 0
        seen = set()
        contacts = []
        while len(seen) < _MAX_GET and time.monotonic() < deadline:
            # 初期ルーターが紹介した少数のノードがすべて無応答のときだけ再照会する。
            # 期限・照会数・照会済み IP は最初の探索と共通。
            if routers and rounds < 2 and not contacts and (not rounds or not queue):
                rounds += 1
                for _, reply in self._query(sock, b"find_node", routers, deadline):
                    for addr, node in _nodes(reply.get(b"nodes", b"")):
                        if addr[0] not in seen:
                            queue.setdefault(addr, node)
                if not queue:
                    continue
            if not queue:
                break
            closest = sorted(queue, key=lambda addr: distance(queue[addr]))
            if len(contacts) >= _K and distance(queue[closest[0]]) >= distance(contacts[_K-1].node):
                break
            batch = []
            for addr in closest:
                node = queue.pop(addr)
                if addr[0] in seen:
                    continue
                seen.add(addr[0])
                batch.append((addr, node, args))
                if len(batch) == _PARALLEL or len(seen) == _MAX_GET:
                    break
            for addr, reply in self._query(sock, b"get", batch, deadline):
                for endpoint, node in _nodes(reply.get(b"nodes", b"")):
                    if endpoint[0] not in seen:
                        queue.setdefault(endpoint, node)
                token = reply.get(b"token", b"")
                if not isinstance(token, bytes) or len(token) > 64:
                    token = b""
                contacts.append(_Contact(addr, reply[b"id"], token, _item(reply, publisher, salt)))
            contacts.sort(key=lambda contact: distance(contact.node))
        self._cache = tuple(contacts[:_K])
        if not contacts:
            self._routers = ()
            raise OSError("DHT の目録照会に応答がありませんでした。")
        pointers = [contact.pointer for contact in contacts if contact.pointer is not None]
        latest = max(pointers, key=lambda p: p.seq, default=None)
        for pointer in pointers:
            _check_version(latest, pointer)
        return latest, contacts

    def _socket(self):
        if not self.public:
            raise PermissionError("DHT での目録同期は公開モード専用です。")
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(_BATCH_TIMEOUT)
        return sock

    def fetch(self, publisher: str, salt: str = "", *, previous: Pointer | None = None) -> Pointer | None:
        publisher, salt = _hex(publisher, 32).hex(), _hex(salt).hex()
        if previous is not None:
            previous = verify_pointer(previous, publisher=publisher, salt=salt)
        with self._lock, self._socket() as sock:
            latest, _ = self._lookup(sock, publisher, salt)
        if latest is not None and previous is not None:
            if latest.seq < previous.seq:
                return None
            _check_version(latest, previous)
        return latest

    def publish(self, pointer: Pointer) -> int:
        """同じ署名付き参照の再告知にも使う。成功を応答した保存先の数を返す。"""
        pointer = verify_pointer(pointer, publisher=pointer.publisher, salt=pointer.salt)
        with self._lock, self._socket() as sock:
            latest, contacts = self._lookup(sock, pointer.publisher, pointer.salt)
            if latest is not None:
                _check_version(pointer, latest)
            fields = _fields(pointer.infohash, pointer.seq, pointer.salt)
            fields.update({b"k": bytes.fromhex(pointer.publisher), b"sig": bytes.fromhex(pointer.signature)})
            targets = []
            for contact in contacts:
                if not contact.token:
                    continue
                args = {**fields, b"token": contact.token}
                if contact.pointer is not None and contact.pointer.seq < pointer.seq:
                    args[b"cas"] = contact.pointer.seq
                targets.append((contact.addr, contact.node, args))
                if len(targets) == _K:
                    break
            deadline = time.monotonic() + 2 * _BATCH_TIMEOUT
            count = 0
            for i in range(0, len(targets), _PARALLEL):
                count += sum(1 for _ in self._query(sock, b"put", targets[i:i+_PARALLEL], deadline))
            if not count:
                raise OSError("DHT への目録の告知を確認できませんでした。")
            return count
