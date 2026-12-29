"""公開転送のポート選択と、ピアが途切れたときの再探索。"""
import socket
import time


def public_port() -> int:
    # libtorrent に 0 を渡すと、ループバックと外部 NIC で異なる番号になり得る。
    # ここでは待ち受けず、TCP と UDP の両方で使える同じ候補を選ぶ。
    for _ in range(16):
        with socket.socket() as tcp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            try:
                tcp.bind(("0.0.0.0", 0))
                udp.bind(tcp.getsockname())
            except OSError as exc:
                last_error = exc
                continue
            return tcp.getsockname()[1]
    raise OSError("転送用の TCP・UDP ポートを確保できません。") from last_error


class PeerRetry:
    """通常のピア探索を優先し、接続がない場合だけ最大2回補う。"""

    def __init__(self, *, seed=False):
        self.seed = seed
        start = time.monotonic()
        self.due = start + 12
        self.expires = start + 90
        self.remaining = 2

    def check(self, handle, status):
        now = time.monotonic()
        if (status.paused or now >= self.expires or (status.is_seeding and not self.seed)
                or (self.seed and status.total_payload_upload)):
            self.remaining = 0
        if not self.remaining or not status.announcing_to_dht:
            return
        if status.num_peers:
            self.due = max(self.due, now + 12)
        elif now >= self.due:
            handle.force_dht_announce()
            self.remaining -= 1
            self.due = now + 30
