"""Web と MCP の共通操作。受け取ったパスを検査し、処理エラーを利用者向けに変換する。"""

import os
import re
import stat
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, BinaryIO

from starlette.concurrency import run_in_threadpool

import case_catalog
from metainfo import MAX_META, MAX_PDF, validate_name

if TYPE_CHECKING:
    from engine import Node


class Problem(Exception):
    def __init__(self, detail: str, status: int = 400):
        super().__init__(detail)
        self.status = status


def checked_paper_id(value: str) -> str:
    if not re.fullmatch(r"[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?", value):
        raise Problem("論文 ID を確認してください。")
    return value.lower()


def _filename(name: str, suffix: str) -> str:
    validate_name(name)
    if not name.lower().endswith(suffix) or not name[:-len(suffix)].strip(" ."):
        raise Problem(f"フォルダーを含まない {suffix} ファイル名を指定してください。")
    return name


def _reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _folder(path: Path) -> Path:
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or _reparse(info):
        raise Problem("入出力フォルダーにリンクは使えません。")
    return path


def _inbox(root: Path, name: str, suffix: str) -> BinaryIO:
    path = _folder(root / "inbox") / _filename(name, suffix)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or _reparse(info) or info.st_nlink != 1:
        raise Problem("inbox 直下の通常ファイルを指定してください。")
    # 読み込みは照合したハンドルからのみ行い、ユーザーのパスを再度開かない。
    stream = path.open("rb")
    try:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(info, opened) or opened.st_nlink != 1:
            raise Problem("ファイルが変更されました。再度指定してください。")
        return stream
    except BaseException:
        stream.close()
        raise


class Commands:
    def __init__(self, node: "Node"):
        self.node = node
        self.updates = case_catalog.Updates()

    async def run(self, operation, *args):
        """libtorrent・ファイル処理は HTTP のイベントループ外で実行する。"""
        try:
            return await run_in_threadpool(operation, *args)
        except KeyError:
            raise Problem("論文が見つかりません。", 404) from None
        except OSError:
            raise Problem("ファイルが見つからないか、操作できません。", 400) from None
        except ValueError as exc:
            raise Problem(str(exc)) from None
        except RuntimeError as exc:
            raise Problem(str(exc), 409) from None

    def search(self, q: str):
        if len(q) > 500:
            raise Problem("検索語は500文字以内で入力してください。")
        return {"items": self.node.search(q.strip())}

    def paper(self, operation, paper_id: str, *args):
        return operation(checked_paper_id(paper_id), *args)

    def compare_cases(self, paper_id: str, other_id: str):
        return case_catalog.compare_cases(self.node, checked_paper_id(paper_id), checked_paper_id(other_id))

    def publish(self, name: str, meta: dict, start: bool, upload: BinaryIO | None = None):
        name = _filename(name, ".pdf")
        # Web と MCP のどちらも私有の一時コピーを Node に渡す。
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            with upload or _inbox(self.node.root, name, ".pdf") as src, path.open("xb") as dst:
                while part := src.read(1024**2):
                    if dst.tell() + len(part) > MAX_PDF:
                        raise Problem("PDF の上限は100 MiBです。", 413)
                    dst.write(part)
            return self.node.publish(path, meta, start)

    def import_file(self, name: str, start: bool, upload: BinaryIO | None = None):
        name = _filename(name, ".torrent")
        with upload or _inbox(self.node.root, name, ".torrent") as src:
            data = src.read(MAX_META + 1)
        if len(data) > MAX_META:
            raise Problem(".torrent の上限は4 MiBです。", 413)
        return self.node.add(data, start)

    def magnet(self, magnet: str, start: bool):
        if not magnet.strip().lower().startswith("magnet:?"):
            raise Problem("マグネットリンクを確認してください。")
        return self.node.add(magnet.strip(), start)

    def export(self, paper_id: str):
        paper_id = checked_paper_id(paper_id)
        data = self.node.torrent(paper_id)
        path = _folder(self.node.root / "outbox") / f"{paper_id}.torrent"
        try:
            with path.open("xb") as stream:
                stream.write(data)
        except FileExistsError:
            raise Problem("outbox に同名のファイルがあります。", 409) from None
        return {"filename": path.name, "size": len(data)}
