"""p2pXiv のローカル Web API と MCP を一緒に起動する。"""
import argparse
import json
import os
import secrets
from contextlib import contextmanager
from pathlib import Path

import uvicorn

from api import create_app
from engine import Node

HERE = Path(__file__).resolve().parent


def token_for(root):
    path = root / "mcp.token"
    if path.is_symlink():
        raise ValueError("トークンの保存先にリンクは使えません。")
    if not path.exists():
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
            f.write(secrets.token_urlsafe(32))
    value = path.read_text(encoding="ascii").strip()
    if len(value) < 32:
        raise ValueError("MCP トークンが不正です。")
    return value


@contextmanager
def exclusive(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / "node.lock").open("a+b") as f:
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit("この保存先は別のノードが使用中です。") from None
        yield


def samples(node):
    directory = HERE / "examples"
    entries = json.loads((directory / "catalog.json").read_text(encoding="utf-8"))
    for number, item in reversed(list(enumerate(entries))):
        node.publish(directory / item["file"], item, start=number < 2, sample=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default=8765, type=int, help="ローカル HTTP のポート")
    parser.add_argument("--bt-port", default=0, type=int, help="BitTorrent のポート。0 で自動選択")
    parser.add_argument("--data", type=Path, help="ノード専用のデータフォルダー")
    parser.add_argument("--peer", action="append", default=[], metavar="IP:PORT",
                        help="既知のピア。複数指定可。ローカルモードでは同一端末のみ")
    parser.add_argument("--public", action="store_true", help="公開 BitTorrent ネットワークに参加する")
    parser.add_argument("--empty", action="store_true", help="初回のサンプル登録を省略する")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 0 <= args.bt_port <= 65535:
        parser.error("ポート番号を確認してください。")
    peers = []
    for text in args.peer:
        address, _, port = text.rpartition(":")
        if not address or not port.isdigit():
            parser.error("--peer の指定を確認してください。")
        peers.append((address.strip("[]"), int(port)))
    root = (args.data or HERE / ("data-public" if args.public else "data")).resolve()
    with exclusive(root):
        mode = "public" if args.public else "local"
        mode_file = root / "network"
        if not mode_file.exists():
            if args.public and (root / "library.sqlite3").exists():
                parser.error("外部配布には新しい専用フォルダーを用意してください。")
            mode_file.write_text(mode, encoding="ascii")
        if mode_file.read_text(encoding="ascii") != mode:
            parser.error("ネットワークの種類が異なります。別の保存先を指定してください。")
        token = token_for(root)
        new = not (root / "library.sqlite3").exists()
        node = Node(root, args.bt_port, args.public, peers)
        try:
            if new and not args.public and not args.empty:
                samples(node)
            if not node.status()["port"]:
                raise SystemExit("BitTorrent の待ち受けに失敗しました。別のポートを選択してください。")
            print(f"p2pXiv  http://localhost:{args.port}/  MCP /mcp  ({mode})", flush=True)
            uvicorn.run(create_app(node, token), host="127.0.0.1", port=args.port,
                        proxy_headers=False, access_log=False, log_level="warning")
        finally:
            node.close()


if __name__ == "__main__":
    main()
