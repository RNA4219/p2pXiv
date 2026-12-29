"""目録の時刻と状態遷移。時計・待機・通信は呼び出し側が担当する。"""

from collections.abc import Iterable
from math import inf

from catalog_dht import Pointer, REANNOUNCE_SECONDS

POLL_SECONDS = 1800


class _Job:
    def __init__(self, public: bool):
        self.public = public
        self.due = 0 if public else inf
        self.state = "queued" if public else "local"
        self.failures = 0
        self.error = ""

    def fail(self, now: float, error: Exception):
        self.error = ("目録の署名・版番号・形式または容量を確認してください。"
                      if isinstance(error, ValueError) else "目録の通信に失敗しました。再試行します。")
        self.state = "retry"
        self.due = now + min(POLL_SECONDS, 60 * 2 ** min(5, self.failures))
        self.failures += 1

    def _success(self, state: str, due: float):
        self.state, self.error, self.failures, self.due = state, "", 0, due


class Subscription(_Job):
    """手渡しの参照は1回だけ使用する。端末内モードでは自動照会しない。"""

    def __init__(self, key: str, public: bool):
        super().__init__(public)
        self.key = key
        self.pointer: Pointer | None = None

    def request(self, now: float, pointer: Pointer | None):
        if pointer is not None:
            self.pointer = pointer
        elif not self.public and self.pointer is None:
            raise ValueError("端末内モードでは署名付きの参照情報と --peer が必要です。")
        elif self.state == "retry" and self.due > now:
            return
        self.due, self.state, self.error = 0, "queued", ""

    def fail(self, now: float, error: Exception):
        super().fail(now, error)
        if self.pointer is not None and not self.public:
            self.state, self.due = "error", inf
            self.error = "目録を取り込めません。署名付きの参照情報と端末内の配布元を確認してください。"
        self.pointer = None

    def success(self, now: float):
        self.pointer = None
        self._success("ready", now + POLL_SECONDS if self.public else inf)


class Announcement(_Job):
    """発行者と中継者は、再試行時も同じ署名を使用する。"""

    def __init__(self, pointer: Pointer, public: bool):
        super().__init__(public)
        self.pointer = pointer
        self.announced_at: str | None = None

    def success(self, now: float, timestamp: str):
        self.announced_at = timestamp
        self._success("announced", now + REANNOUNCE_SECONDS)


def next_job(now: float, publication: Announcement | None,
             relays: Iterable[Announcement], subscriptions: Iterable[Subscription]
             ) -> tuple[Announcement | Subscription | None, float | None]:
    """期限が来た発行、複製、購読の順に1件を選ぶ。同じ区分では期限、公開鍵の順。"""
    if publication and publication.due <= now:
        return publication, None
    relay = min(relays, key=lambda job: (job.due, job.pointer.publisher), default=None)
    if relay and relay.due <= now:
        return relay, None
    sub = min(subscriptions, key=lambda job: (job.due, job.key), default=None)
    if sub and sub.due <= now:
        return sub, None
    wake = min((job.due for job in (publication, relay, sub) if job), default=inf)
    return None, None if wake == inf else wake - now
