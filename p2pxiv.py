"""p2pXiv のローカル Web API と MCP を一緒に起動する。"""
import argparse
import json
import os
import secrets
import stat
from contextlib import contextmanager
from pathlib import Path

import uvicorn

from api import create_app
from catalog_invite import candidates
from cli_i18n import MESSAGES
from engine import Node

HERE = Path(__file__).resolve().parent
MAX_TOKEN_BYTES = 4096


def _check_token_file(info, msg):
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    if not stat.S_ISREG(info.st_mode) or reparse or info.st_nlink != 1:
        raise ValueError(msg["token_link"])
    if os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise ValueError(msg["token_permissions"])


def token_for(root, *, lang="ja"):
    path = root / "mcp.token"
    msg = MESSAGES[lang]
    flags = getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        try:
            info = path.lstat()
        except FileNotFoundError:
            with os.fdopen(os.open(path, flags | os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
                info = os.fstat(f.fileno())
                _check_token_file(info, msg)
                f.write(secrets.token_urlsafe(32).encode("ascii"))
        _check_token_file(info, msg)
        # 検査したファイルと同じことを確認し、そのハンドルからだけ読み込む。
        with os.fdopen(os.open(path, flags | os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)), "rb") as f:
            opened = os.fstat(f.fileno())
            _check_token_file(opened, msg)
            if not os.path.samestat(info, opened):
                raise ValueError(msg["token_link"])
            raw = f.read(MAX_TOKEN_BYTES + 1)
    except OSError:
        raise ValueError(msg["token_permissions"]) from None
    value = raw.removesuffix(b"\n").removesuffix(b"\r")
    if len(raw) > MAX_TOKEN_BYTES or len(value) < 32 or not all(33 <= c <= 126 for c in value):
        raise ValueError(msg["bad_token"])
    return value.decode("ascii")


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
    options.add_argument("--mcp-read-only", action="store_true", help=msg["mcp_read_only"])
    options.add_argument("--subscribe", action="append", default=[], metavar="KEY", help=msg["subscribe"])
    options.add_argument("--starter", action="append", default=[], type=Path, metavar="FILE", help=msg["starter"])
    args = parser.parse_args()
    try:
        starters = candidates(args.starter)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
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
        try:
            token = token_for(root, lang=args.lang)
        except ValueError as exc:
            parser.error(str(exc))
        new = not (root / "library.sqlite3").exists()
        node = Node(root, args.bt_port, args.public, peers)
        try:
            node.catalogs.starters = starters
            for publisher in args.subscribe:
                try:
                    node.catalogs.subscribe(publisher)
                except ValueError as exc:
                    parser.error(str(exc))
            if new and not args.public and not args.empty:
                samples(node)
            if not node.status()["port"]:
                raise SystemExit(msg["listen"])
            print(f"p2pXiv  http://localhost:{args.port}/  MCP /mcp  ({msg[mode + '_mode']})", flush=True)
            app = create_app(node, token, lang=args.lang, mcp_read_only=args.mcp_read_only)
            uvicorn.run(app, host="127.0.0.1", port=args.port,
                        proxy_headers=False, access_log=False, log_level="warning")
        finally:
            node.close()


if __name__ == "__main__":
    main()
