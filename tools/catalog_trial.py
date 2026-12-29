"""3〜5台の公開回線試験。各端末のループバック API のみ操作し、記録は手元で照合する。"""
import argparse
import http.client
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

STAGES = ("publish", "relay", "stop", "confirm", "observe")
FIELDS = {"trial", "device", "line", "stage", "pubkey", "started", "finished", "ok",
          "seq", "infohash", "source", "replica_announced_at"}


class TrialError(Exception):
    """公開できる固定メッセージだけを表示する。"""


def require(ok, message="試験記録の項目が不正です。"):
    if not ok:
        raise TrialError(message)


def stamp():
    return datetime.now(timezone.utc).isoformat()


def utc(value):
    result = datetime.fromisoformat(value)
    require(result.tzinfo is not None and result.utcoffset().total_seconds() == 0)
    return result


def identity(row):
    require(re.fullmatch("[0-9a-f]{16}", row["trial"]), "試行 ID は16桁の小文字16進数です。")
    require(re.fullmatch("[0-9a-f]{64}", row["pubkey"]), "既知の試験公開鍵を指定してください。")
    require(re.fullmatch("[A-E]", row["device"]) and re.fullmatch("L[1-5]", row["line"]))
    require(row["stage"] in STAGES)


def edition(row):
    require(type(row["seq"]) is int and 0 <= row["seq"] < 2**63)
    require(re.fullmatch("[0-9a-f]{40}", row["infohash"]))
    return row["seq"], row["infohash"]


def request(port, path="/api/catalog", data=None):
    # HTTPConnection は環境のプロキシを参照せず、リダイレクトも追わない。
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        if data is None:
            conn.request("GET", path)
        else:
            conn.request("POST", path, json.dumps(data), {"Content-Type": "application/json", "X-P2PXiv": "1"})
        response = conn.getresponse()
        require(response.status == 200, "端末内 API が操作を受け付けませんでした。")
        payload = response.read(1024 * 1024 + 1)
        require(len(payload) <= 1024 * 1024, "試験専用の保存先を確認してください。")
        return json.loads(payload)
    finally:
        conn.close()


def run(args):
    key, stage = args.pubkey, args.stage
    deadline = time.monotonic() + args.timeout

    def status(action="", **body):
        state = request(args.port, "/api/catalog" + action, body if action else None)
        require(state["network"] == "public" and type(state.get("explicit_peers")) is int
                and state["explicit_peers"] == 0, "公開モードかつ --peer 未指定の対応版が必要です。")
        return state

    def poll(test):
        while True:
            value = test(status())
            if value:
                return value
            require(time.monotonic() < deadline, "確認が時間切れになりました。各端末の状態を確認してください。")
            time.sleep(3)

    def subscription(state):
        subs = state["subscriptions"]
        require(len(subs) == 1 and subs[0]["pubkey"] == key, "試験用の購読先が一致しません。")
        return subs[0]

    def ready(state):
        sub = subscription(state)
        if sub["state"] == "ready":
            require(sub.get("source") == "dht", "DHT からの取得を確認できませんでした。")
            return sub

    def announcing(state):
        sub = ready(state)
        if sub and sub["replicate"] is True and sub["seeding"] is True and sub["replica_state"] == "announced":
            utc(sub["replica_announced_at"])
            return sub

    state = status()
    papers = request(args.port, "/api/papers")["items"]
    if stage in ("publish", "stop"):
        require(state["publisher"] == key and not state["subscriptions"], "試験用発行者の公開鍵を確認してください。")
        require(len(papers) == 1 and papers[0]["id"] == args.paper and papers[0]["status"] == "paused",
                "一時停止中の試験用 PDF 1件だけを登録してください。")
        if stage == "publish":
            require(state["publishing"] is False, "前の発行を停止してください。")
            issued = status("/publish", network="public", ids=[args.paper], recommendations=[])
            result = poll(lambda s: s if s["publishing"] and s["publication_state"] == "announced" else None)
            require(edition(issued) == edition(result))
        else:
            require(state["publishing"] is True and state["publication_state"] == "announced")
            result = status("/stop")
            require(result["publishing"] is False and result["publication_state"] == "stopped")
            require(edition(state) == edition(result))
        require(result["publisher"] == key)
        return result

    require(not papers and not state["publisher"], "購読側には空の試験環境が必要です。")
    if stage == "confirm":
        return poll(announcing)
    require(not state["subscriptions"], "新規の試験環境が必要です。")
    initial = subscription(status("/subscribe", pubkey=key))
    require(initial["seq"] is None and not initial["infohash"], "以前の取得履歴が残っています。")
    result = poll(ready)
    require(result["replicate"] is False and result["seeding"] is False)
    if stage == "relay":
        status("/replicate", pubkey=key, enabled=True, network="public")
        replica = poll(announcing)
        require(edition(result) == edition(replica))
        return replica
    return result


def record(args):
    row = {field: getattr(args, field) for field in ("trial", "device", "line", "stage", "pubkey")}
    identity(row)
    require(args.accept_public_trial, "試験専用データと公開通信への同意が必要です。")
    require(1 <= args.port <= 65535 and 1 <= args.timeout <= 7200)
    if args.stage in ("publish", "stop"):
        require(re.fullmatch("[0-9a-f]{40}(?:[0-9a-f]{24})?", args.paper), "試験用の論文 ID が必要です。")
    # 操作前に排他作成。API の応答全体やエラー本文、IP、論文 ID は記録しない。
    with args.out.open("x", encoding="utf-8") as out:
        row.update(started=stamp(), ok=False)
        try:
            result = run(args)
            seq, infohash = edition(result)
            row.update(seq=seq, infohash=infohash, source=result.get("source", "") if args.stage not in ("publish", "stop") else "",
                       replica_announced_at=result["replica_announced_at"] if args.stage in ("relay", "confirm") else None,
                       ok=True)
        finally:
            row["finished"] = stamp()
            json.dump(row, out, ensure_ascii=False)
    return row


def summary(rows):
    require(5 <= len(rows) <= 9, "発行・中継・停止・再告知・新規購読の記録が必要です。")
    groups = {stage: {} for stage in STAGES}
    lines, versions = {}, set()
    for row in rows:
        require(row.get("ok") is True and set(row) == FIELDS)
        identity(row)
        versions.add((row["trial"], row["pubkey"], *edition(row)))
        stage, device = row["stage"], row["device"]
        require(device not in groups[stage] and lines.setdefault(device, row["line"]) == row["line"])
        require(utc(row["started"]) <= utc(row["finished"]))
        require(row["source"] == ("" if stage in ("publish", "stop") else "dht"))
        if stage in ("relay", "confirm"):
            require(utc(row["replica_announced_at"]) <= utc(row["finished"]))
        else:
            require(row["replica_announced_at"] is None)
        groups[stage][device] = row
    require(len(versions) == 1, "試行 ID・公開鍵・版・info hash が一致しません。")
    pub, relays, stop, confirms, readers = (groups[k] for k in STAGES)
    require(len(pub) == 1 and pub.keys() == stop.keys() and relays and relays.keys() == confirms.keys() and readers)
    require(3 <= len(lines) <= 5 and len(lines) == len(set(lines.values())) == 1 + len(relays) + len(readers),
            "役割の重複がない3〜5台と、それぞれ異なる自己申告回線が必要です。")
    first, last = next(iter(pub.values())), next(iter(stop.values()))
    stopped = utc(last["finished"])
    for device, relay in relays.items():
        require(utc(first["finished"]) <= utc(relay["started"]) <= utc(relay["finished"]) <= utc(last["started"]),
                "発行・中継・停止の順序が不正です。")
        require(utc(relay["started"]) <= utc(relay["replica_announced_at"]))
        require(stopped <= utc(confirms[device]["started"]) and stopped < utc(confirms[device]["replica_announced_at"]),
                "発行停止後の再告知が未確認です。")
    after = max(utc(c["finished"]) for c in confirms.values())
    observed = min(utc(r["started"]) for r in readers.values())
    require(after <= observed, "再告知の確認後に新規購読してください。")
    return dict(result="records_match", trial=first["trial"], pubkey=first["pubkey"], seq=first["seq"],
                infohash=first["infohash"], devices_reported=len(lines), lines_reported=len(set(lines.values())),
                relays=len(relays), readers=len(readers), seconds_after_stop=int((observed - stopped).total_seconds()),
                independently_verified=False, pdf_checked=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="stage", required=True)
    for stage in STAGES:
        cmd = commands.add_parser(stage)
        for name in ("trial", "device", "line", "pubkey"):
            cmd.add_argument("--" + name, required=True)
        cmd.add_argument("--accept-public-trial", action="store_true")
        cmd.add_argument("--out", required=True, type=Path)
        cmd.add_argument("--port", type=int, default=8765)
        cmd.add_argument("--timeout", type=int, default=600)
        if stage in ("publish", "stop"):
            cmd.add_argument("--paper", required=True)
    commands.add_parser("summary").add_argument("files", nargs="+", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.stage == "summary":
            require(all(path.stat().st_size <= 4096 for path in args.files))
            result = summary([json.loads(path.read_text(encoding="utf-8")) for path in args.files])
        else:
            result = record(args)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except TrialError as exc:
        print(str(exc), file=sys.stderr)
    except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError, AttributeError):
        print("試験用 API と記録形式、出力先が未使用かを確認してください。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
