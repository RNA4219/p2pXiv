"""公開 DHT を使わず、署名と端末内の UDP による BEP 44/46 の相互運用を確認する。"""
import socket
import threading
from dataclasses import replace
from secrets import token_bytes

import libtorrent as lt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

import catalog_dht as dht


def test_python_binding_does_not_accept_bep46_dictionary_or_explicit_sequence():
    # 2.0.16 の Python 版が辞書または明示 seq に対応したら、標準実装への切替を検討する。
    session = lt.session(dict(listen_interfaces="127.0.0.1:0", outgoing_interfaces="127.0.0.1",
                              enable_dht=False, dht_bootstrap_nodes="", enable_upnp=False,
                              enable_natpmp=False, enable_lsd=False))
    assert not session.is_dht_running()
    sk, pk = token_bytes(64), token_bytes(32)
    with pytest.raises(TypeError):
        session.dht_put_mutable_item(sk, pk, {b"ih": token_bytes(20)}, b"")
    with pytest.raises(TypeError):
        session.dht_put_mutable_item(sk, pk, b"value", b"", 1)


@pytest.mark.parametrize("salt, expected", [
    ("", "cc3f9d90b572172053626f9980ce261a850d050b"),
    ("6e", "59ee7c2cb9b4f7eb1986ee2d18fd2fdb8a56554f"),
])
def test_bep46_target_vectors(salt, expected):
    # https://www.bittorrent.org/beps/bep_0046.html#test-vectors
    publisher = "8543d3e6115f0f98c944077a4493dcd543e49c739fd998550a1f614ab36ed63e"
    uri = "magnet:?xs=urn:btpk:" + publisher + ("&s=6e" if salt else "")
    assert dht.magnet(publisher.upper(), salt) == uri
    assert dht.parse_magnet(uri) == (publisher, salt)
    assert dht.target_id(publisher, salt).hex() == expected


@pytest.mark.parametrize("suffix", ["&s=f", "&s=00" + "aa" * 64, "&s=aa&s=bb", "&xs=a", "&xt=urn:btih:1",
                                    "#tag", "&tr=other", "00", "\n"])
def test_strict_subscription_uri(suffix):
    with pytest.raises(ValueError):
        dht.parse_magnet(dht.magnet("ab" * 32) + suffix)


def test_signed_dictionary_is_interoperable_and_pinned():
    seed = token_bytes(32)
    publisher = dht.public_key(seed)
    infohash = token_bytes(20)
    original = dht.sign_pointer(seed, infohash.hex(), 7, "6e")
    expected = b"4:salt1:n3:seqi7e1:vd2:ih20:" + infohash + b"e"
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(publisher)).verify(bytes.fromhex(original.signature), expected)
    assert dht.parse_magnet(original.magnet) == (publisher, "6e")

    def verify(pointer, previous=None):
        return dht.verify_pointer(pointer, publisher=publisher, salt="6e", previous=previous)

    assert verify(original, original) == original
    newer = dht.sign_pointer(seed, token_bytes(20).hex(), 8, "6e")
    assert verify(newer, original) == newer
    with pytest.raises(ValueError, match="古い"):
        verify(original, newer)
    with pytest.raises(ValueError, match="競合"):
        verify(dht.sign_pointer(seed, newer.infohash, 7, "6e"), original)
    with pytest.raises(ValueError):
        verify(original, dht.sign_pointer(token_bytes(32), newer.infohash, 6, "6e"))
    for candidate in (replace(original, seq=9), replace(original, infohash=newer.infohash),
                      replace(original, signature="00" * 64), replace(original, salt=""),
                      replace(original, publisher=dht.public_key(token_bytes(32)))):
        with pytest.raises(ValueError):
            verify(candidate)


@pytest.mark.parametrize("seq", [-1, False, 2**63, "1"])
def test_sequence_range(seq):
    with pytest.raises(ValueError):
        dht.sign_pointer(token_bytes(32), "01" * 20, seq)


def test_offline_guard_precedes_dns_and_socket(monkeypatch):
    def forbidden(*args):
        pytest.fail("端末内モードで外部接続を試みました。")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket, "socket", forbidden)
    pointer = dht.sign_pointer(token_bytes(32), "01" * 20, 1)
    client = dht.DHTClient()
    with pytest.raises(PermissionError):
        client.fetch(pointer.publisher)
    with pytest.raises(PermissionError):
        client.publish(pointer)


def test_routing_checks():
    node_id = token_bytes(20)
    for addr in [("127.0.0.1", 9999), ("10.0.0.1", 6881), ("169.254.0.1", 8888),
                 ("224.0.0.1", 9940), ("255.255.255.255", 6881), ("1.1.1.1", 53)]:
        encoded = node_id + socket.inet_aton(addr[0]) + addr[1].to_bytes(2, "big")
        assert not list(dht._nodes(encoded))
    assert not list(dht._nodes(b"partial"))
    packet = lt.bencode({b"t": b"tx", b"y": b"r", b"r": {b"id": node_id}})
    assert dht._reply(packet, b"tx", node_id) == {b"id": node_id}
    assert dht._reply(packet, b"other", node_id) is None
    assert dht._reply(packet, b"tx", token_bytes(20)) is None
    assert dht._reply(packet + b"x", b"tx", node_id) is None
    assert dht._reply(b"bad", b"tx", node_id) is None


def test_router_with_version_appended_only_during_bootstrap():
    node = token_bytes(20)
    body = {b"id": node, b"nodes": token_bytes(26)}
    msg = {b"ip": bytes(6), b"r": body, b"t": b"tx", b"y": b"r"}
    wire = lt.bencode(msg)[:-1] + b"1:v4:DE01e"
    assert dht._reply(wire, b"tx", None, bootstrap=True) == body
    assert dht._reply(wire, b"tx", None) is None
    assert dht._reply(wire, b"xx", None, bootstrap=True) is None
    assert dht._reply(wire, b"tx", node, bootstrap=True) is None
    for bad in [wire + b"extra", wire[:-1] + b"1:v4:DE01e", wire[:-1] + b"1:y1:re",
                wire.replace(b"2:ip", b"02:ip", 1),
                wire.replace(b"2:id", b"2:id20:" + node + b"2:id", 1)]:
        assert dht._reply(bad, b"tx", None, bootstrap=True) is None


@pytest.mark.parametrize("second_alive", [False, True])
def test_unresponsive_bootstrap_contacts_only_reseed_once(monkeypatch, second_alive):
    client = dht.DHTClient(public=True)
    monkeypatch.setattr(client, "_bootstrap", lambda: [("127.0.0.1", 24000)])
    monkeypatch.setattr(dht, "_routable", lambda addr: addr[0].startswith("127."))
    calls, deadlines = [], set()

    def query(sock, method, requests, deadline):
        calls.append(method)
        deadlines.add(deadline)
        [(addr, node, args)] = requests
        if method == b"find_node":
            ip = "127.0.0." + str(calls.count(method) + 1)
            yield addr, {b"nodes": token_bytes(20) + socket.inet_aton(ip) + b"\x12\x34"}
        elif second_alive and addr[0] == "127.0.0.3":
            yield addr, {b"id": node}

    monkeypatch.setattr(client, "_query", query)
    if second_alive:
        assert client.fetch(token_bytes(32).hex()) is None
        assert len(client._cache) == 1
    else:
        with pytest.raises(OSError, match="応答"):
            client.fetch(token_bytes(32).hex())
    assert calls == [b"find_node", b"get"] * 2 and len(deadlines) == 1


@pytest.fixture
def local_dht(monkeypatch):
    """BEP 5 compact node、get トークン、署名付き put を端末内で往復させる。"""
    node_id = token_bytes(20)
    stop = threading.Event()
    messages, errors = [], []
    record = {}
    token = token_bytes(16)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server:
        server.bind(("127.0.0.1", 0))
        server.settimeout(0.1)
        endpoint = server.getsockname()
        compact = node_id + socket.inet_aton(endpoint[0]) + endpoint[1].to_bytes(2, "big")
        monkeypatch.setattr(socket, "getaddrinfo", lambda *args: [(None, None, None, None, endpoint)])
        monkeypatch.setattr(dht, "_routable", lambda addr: addr == endpoint)

        def run():
            requester = None
            while not stop.is_set():
                try:
                    packet, peer = server.recvfrom(1500)
                except TimeoutError:
                    continue
                try:
                    request = lt.bdecode(packet)
                    messages.append(request)
                    kind, args = request[b"q"], request[b"a"]
                    assert request[b"y"] == b"q" and request[b"ro"] == 1 and len(args[b"id"]) == 20
                    result = {b"id": node_id}
                    if kind == b"find_node":
                        result[b"nodes"] = compact
                    elif kind == b"get":
                        requester = peer
                        result.update({b"token": token, **record})
                    else:
                        assert kind == b"put" and peer == requester and args[b"token"] == token
                        assert set(args[b"v"]) == {b"ih"} and len(args[b"v"][b"ih"]) == 20
                        fields = {k: args[k] for k in (b"salt", b"seq", b"v") if k in args}
                        Ed25519PublicKey.from_public_bytes(args[b"k"]).verify(
                            args[b"sig"], lt.bencode(fields)[1:-1])
                        record.update({k: args[k] for k in (b"k", b"sig", b"seq", b"v")})
                    packet = {b"t": request[b"t"], b"y": b"r", b"r": result}
                    if kind == b"find_node":
                        packet[b"ip"] = bytes(6)
                        encoded = lt.bencode(packet)[:-1] + b"1:v4:DE01e"
                    else:
                        encoded = lt.bencode(packet)
                    server.sendto(encoded, peer)
                except Exception as error:
                    errors.append(error)
                    break

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        try:
            yield record, messages
        finally:
            stop.set()
            worker.join(1)
            assert not worker.is_alive() and not errors


@pytest.mark.parametrize("salt", ["", "0000ff"])
def test_loopback_get_put_reannounce_and_cas(local_dht, salt):
    record, messages = local_dht
    seed = token_bytes(32)
    key = dht.public_key(seed)
    client = dht.DHTClient(public=True)
    first = dht.sign_pointer(seed, token_bytes(20).hex(), 1, salt)
    second = dht.sign_pointer(seed, token_bytes(20).hex(), 2, salt)
    assert client.fetch(key, salt) is None
    assert client.publish(first) == 1
    assert client.fetch(key, salt) == first
    assert client.publish(first) == 1
    assert client.fetch(key, salt, previous=first) == first
    assert client.fetch(key, salt, previous=second) is None
    assert client.publish(second) == 1
    assert client.fetch(key, salt, previous=first) == second
    with pytest.raises(ValueError, match="古い"):
        client.publish(first)
    with pytest.raises(ValueError, match="競合"):
        client.publish(dht.sign_pointer(seed, first.infohash, second.seq, salt))
    puts = [m[b"a"] for m in messages if m[b"q"] == b"put"]
    assert len(puts) == 3 and puts[0] == puts[1] and b"cas" not in puts[0]
    assert puts[2][b"cas"] == 1
    assert puts[2].get(b"salt", b"") == bytes.fromhex(salt)
    assert (b"salt" in puts[2]) == bool(salt)
    assert all(m[b"a"][b"target"] == dht.target_id(key, salt)
               for m in messages if m[b"q"] != b"put")
    record[b"sig"] = bytes(64)
    assert client.fetch(key, salt) is None
