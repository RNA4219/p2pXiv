"""p2pXiv のローカル Web API と MCP を一緒に起動する。"""
import argparse
import json
import os
import secrets
from contextlib import contextmanager
from pathlib import Path

import uvicorn

from api import create_app
from cli_i18n import MESSAGES
from engine import Node

HERE = Path(__file__).resolve().parent


def token_for(root, *, lang="ja"):
    path = root / "mcp.token"
    if path.is_symlink():
        raise ValueError(MESSAGES[lang]["token_link"])
    if not path.exists():
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
            f.write(secrets.token_urlsafe(32))
    value = path.read_text(encoding="ascii").strip()
    if len(value) < 32:
        raise ValueError(MESSAGES[lang]["bad_token"])
    return value


@contextmanager
def exclusive(root, *, lang="ja"):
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
            raise SystemExit(MESSAGES[lang]["busy"]) from None
        yield


def samples(node):
    directory = HERE / "examples"
    entries = json.loads((directory / "catalog.json").read_text(encoding="utf-8"))
    for number, item in reversed(list(enumerate(entries))):
        node.publish(directory / item["file"], item, start=number < 2, sample=True)


def main():
    # --help が --lang の手前にあっても、指定された言語で表示する。
    selector = argparse.ArgumentParser(add_help=False)
    selector.add_argument("--lang", choices=MESSAGES, default="ja")
    selected, _ = selector.parse_known_args()
    msg = MESSAGES[selected.lang]

    class Formatter(argparse.HelpFormatter):
        def add_usage(self, usage, actions, groups, prefix=None):
            super().add_usage(usage, actions, groups, prefix=msg["usage"] + ": ")

    parser = argparse.ArgumentParser(description=msg["description"], add_help=False, formatter_class=Formatter)
    options = parser.add_argument_group(msg["options"])
    options.add_argument("-h", "--help", action="help", help=msg["help"])
    options.add_argument("--lang", choices=MESSAGES, default="ja", help=msg["lang"])
    options.add_argument("--port", default=8765, type=int, help=msg["port"])
    options.add_argument("--bt-port", default=0, type=int, help=msg["bt_port"])
    options.add_argument("--data", type=Path, help=msg["data"])
    options.add_argument("--peer", action="append", default=[], metavar="IP:PORT", help=msg["peer"])
    options.add_argument("--public", action="store_true", help=msg["public"])
    options.add_argument("--empty", action="store_true", help=msg["empty"])
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 0 <= args.bt_port <= 65535:
        parser.error(msg["bad_port"])
    peers = []
    for text in args.peer:
        address, _, port = text.rpartition(":")
        if not address or not port.isdigit():
            parser.error(msg["bad_peer"])
        peers.append((address.strip("[]"), int(port)))
    root = (args.data or HERE / ("data-public" if args.public else "data")).resolve()
    with exclusive(root, lang=args.lang):
        mode = "public" if args.public else "local"
        mode_file = root / "network"
        if not mode_file.exists():
            if args.public and (root / "library.sqlite3").exists():
                parser.error(msg["new_folder"])
            mode_file.write_text(mode, encoding="ascii")
        if mode_file.read_text(encoding="ascii") != mode:
            parser.error(msg["wrong_mode"])
        token = token_for(root, lang=args.lang)
        new = not (root / "library.sqlite3").exists()
        node = Node(root, args.bt_port, args.public, peers)
        try:
            if new and not args.public and not args.empty:
                samples(node)
            if not node.status()["port"]:
                raise SystemExit(msg["listen"])
            print(f"p2pXiv  http://localhost:{args.port}/  MCP /mcp  ({msg[mode + '_mode']})", flush=True)
            uvicorn.run(create_app(node, token, lang=args.lang), host="127.0.0.1", port=args.port,
                        proxy_headers=False, access_log=False, log_level="warning")
        finally:
            node.close()


if __name__ == "__main__":
    main()
