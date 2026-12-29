"""公開回線試験の CLI を HTTP 通信なしで通す。"""
import json
from types import SimpleNamespace

import pytest

from tools import catalog_trial as trial

KEY, HASH, PAPER = "a" * 64, "b" * 40, "c" * 40
TRIAL = "abcdef1234567890"
BASE = "/api/catalog"
COLD = dict(network="public", explicit_peers=0, publisher="", subscriptions=[])
ISSUED = dict(COLD, publisher=KEY, seq=2, infohash=HASH, publishing=True, publication_state="announced")
STOPPED = dict(ISSUED, publishing=False, publication_state="stopped")
PAPERS = {"items": [{"id": PAPER, "status": "paused", "title": "PRIVATE"}]}
SUB = dict(pubkey=KEY, seq=2, infohash=HASH, state="ready", source="dht", replicate=False, seeding=False)
QUEUED = dict(SUB, seq=None, infohash="", state="queued", source="")
REPLICATE = dict(pubkey=KEY, enabled=True, network="public")


def stamp(second):
    return f"2026-12-29T00:00:{second:02}+00:00"


def replica(second):
    return dict(SUB, replicate=True, seeding=True, replica_state="announced", replica_announced_at=stamp(second))


def subscribed(sub):
    return dict(COLD, subscriptions=[sub])


@pytest.fixture
def execute(tmp_path, monkeypatch):
    replies = []

    class FakeConnection:
        def __init__(self, host, port, timeout):
            assert (host, port, timeout) == ("127.0.0.1", 8765, 10)

        def request(self, method, path, body=None, headers=None):
            target, expected, self.response = replies.pop(0)
            assert path == target
            assert method == ("GET" if expected is None else "POST")
            if expected is not None:
                assert json.loads(body) == expected
                assert headers["X-P2PXiv"] == "1"

        def getresponse(self):
            body = json.dumps(dict(self.response, ignored="PRIVATE")).encode()
            return SimpleNamespace(status=200, read=lambda limit: body[:limit])

        def close(self):
            pass

    monkeypatch.setattr(trial.http.client, "HTTPConnection", FakeConnection)
    monkeypatch.setattr(trial.time, "sleep", lambda _: pytest.fail("unexpected retry"))

    def invoke(stage, device, second, responses, *, consent=True, success=True):
        replies.extend(responses)
        monkeypatch.setattr(trial, "stamp", lambda: stamp(second))
        output = tmp_path / f"{stage}-{device}.json"
        argv = [stage, "--device", device, "--line", "L" + str("ABCDE".index(device) + 1),
                "--trial", TRIAL, "--pubkey", KEY, "--out", str(output)]
        if device == "A":
            argv.extend(["--paper", PAPER])
        if consent:
            argv.append("--accept-public-trial")
        assert trial.main(argv) == (0 if success else 1)
        assert not replies
        if not consent:
            assert not output.exists()
            return
        raw = output.read_text(encoding="utf-8")
        assert "PRIVATE" not in raw and PAPER not in raw
        return json.loads(raw)

    return invoke


def join(sub=SUB, initial=QUEUED):
    return [(BASE, None, COLD), ("/api/papers", None, {"items": []}),
            (BASE + "/subscribe", {"pubkey": KEY}, subscribed(initial)), (BASE, None, subscribed(sub))]


@pytest.fixture
def records(execute):
    active = subscribed(replica(2))
    refreshed = subscribed(replica(4))
    return [
        execute("publish", "A", 1, [(BASE, None, STOPPED), ("/api/papers", None, PAPERS),
                                    (BASE + "/publish", dict(ids=[PAPER], network="public", recommendations=[]), ISSUED),
                                    (BASE, None, ISSUED)]),
        execute("relay", "B", 2, join() + [(BASE + "/replicate", REPLICATE, active), (BASE, None, active)]),
        execute("stop", "A", 3, [(BASE, None, ISSUED), ("/api/papers", None, PAPERS), (BASE + "/stop", {}, STOPPED)]),
        execute("confirm", "B", 5, [(BASE, None, refreshed), ("/api/papers", None, {"items": []}), (BASE, None, refreshed)]),
        execute("observe", "C", 6, join()),
    ]


def test_three_and_five_declared_devices(records, tmp_path, capsys):
    capsys.readouterr()
    assert trial.main(["summary", *map(str, tmp_path.glob("*.json"))]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["devices_reported"] == result["lines_reported"] == 3
    assert result["seconds_after_stop"] == 3
    assert not result["pdf_checked"] and not result["independently_verified"]
    records.extend([dict(records[4], device="D", line="L4"), dict(records[4], device="E", line="L5")])
    assert trial.summary(records)["readers"] == 3


@pytest.mark.parametrize("index,patch", [
    (0, {"seq": 3}), (4, {"trial": "0" * 16}), (4, {"infohash": "0" * 40}), (4, {"pubkey": "0" * 64}),
    (4, {"source": "manual"}), (4, {"started": stamp(4)}), (4, {"line": "L1"}), (1, {"ok": False}),
    (3, {"replica_announced_at": stamp(2)}), (3, {"device": "D"}), (3, {"started": stamp(1)}),
])
def test_no_credit_for_mismatched_reports(records, index, patch):
    records[index].update(patch)
    with pytest.raises(trial.TrialError):
        trial.summary(records)


def test_requires_consent_then_rejects_local_or_explicit_peers(execute):
    execute("publish", "A", 1, [], consent=False, success=False)
    for device, state in [("B", dict(COLD, network="local")), ("C", dict(COLD, explicit_peers=1))]:
        assert not execute("observe", device, 1, [(BASE, None, state)], success=False)["ok"]


def test_no_manual_or_cached_pointer_or_log_overwrite(execute):
    row = execute("observe", "C", 1, join(dict(SUB, source="manual")), success=False)
    assert not row["ok"] and execute("observe", "C", 2, [], success=False) == row
    assert not execute("observe", "D", 1, join(initial=SUB)[:-1], success=False)["ok"]
