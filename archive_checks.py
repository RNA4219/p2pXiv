"""保存済み ZIP を直列に照合し、検証結果と配布可否をまとめて記録する。"""
import os
import sqlite3
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from metainfo import sha256

ARCHIVE_ERRORS = {
    "missing": "保存したZIPが見つかりません。",
    "mismatch": "ZIPのSHA-256が一致しません。配布を停止しました。",
    "unreadable": "ZIPを読み取れません。保存先を確認してください。",
}


def _check_archive(path: Path, expected: str, size: int) -> str:
    """ZIPを展開せず、照合中にファイルが変わった場合も成功扱いしない。"""
    try:
        before = path.lstat()
        if path.is_symlink() or not path.is_file():
            return "unreadable"
        if before.st_size != size or sha256(path) != expected:
            return "mismatch"
        after = path.lstat()
        if not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns or after.st_size != size:
            return "unreadable"
        return "verified"
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "unreadable"


class ArchiveChecks:
    """起動・終了時を除き呼び出し側が Node のロックを保持する。ワーカーはファイルだけを読む。"""

    def __init__(self, db: sqlite3.Connection, resolve_path: Callable[[str, str], Path]):
        self._db = db
        self._resolve_path = resolve_path
        db.execute("""CREATE TABLE IF NOT EXISTS archive_checks (
            id TEXT PRIMARY KEY, saved_at TEXT, checked_at TEXT NOT NULL, result TEXT NOT NULL)""")
        self._records = {}
        self._jobs: dict[str, Future[str]] = {}
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="p2pxiv-zip")

    def register(self, key: str, expected: str) -> None:
        check = self._db.execute("SELECT * FROM archive_checks WHERE id=?", (key,)).fetchone()
        self._records[key] = dict(expected=expected, saved_at=check["saved_at"] if check else None,
                                  checked_at=check["checked_at"] if check else None,
                                  result=check["result"] if check else "pending")

    def __contains__(self, key: str) -> bool:
        return key in self._records

    def can_recheck(self, key: str, verified: bool) -> bool:
        return key in self and bool(verified or self._records[key]["checked_at"])

    def checking(self, key: str) -> bool:
        return key in self._jobs

    def view(self, key: str) -> dict | None:
        if key not in self:
            return None
        record = self._records[key].copy()
        if self.checking(key):
            record["result"] = "checking"
        return record

    def require_startable(self, key: str) -> None:
        if key in self:
            error = ARCHIVE_ERRORS.get(self._records[key]["result"])
            if error:
                raise ValueError(error)

    def submit(self, key: str, name: str, size: int) -> None:
        """転送を一時停止した後で予約する。保存先の検査もワーカー側で行う。"""
        expected = self._records[key]["expected"]
        self._jobs[key] = self._pool.submit(self._read, key, name, expected, size)

    def _read(self, key, name, expected, size):
        try:
            path = self._resolve_path(key, name)
        except (OSError, ValueError, RuntimeError):
            return "unreadable"
        return _check_archive(path, expected, size)

    def completed(self) -> Iterator[tuple[str, bool]]:
        """照合結果の永続化が済んだ順に、識別子と成功可否を呼び出し側へ返す。"""
        for key, job in list(self._jobs.items()):
            if not job.done():
                continue
            result = "unreadable" if job.exception() else job.result()
            self._save(key, result)
            del self._jobs[key]
            yield key, result == "verified"

    def _save(self, key: str, result: str) -> None:
        record = self._records[key]
        now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        ok = result == "verified"
        saved = record["saved_at"] or (now if ok else None)
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            self._db.execute("INSERT OR REPLACE INTO archive_checks VALUES (?,?,?,?)", (key, saved, now, result))
            if ok:
                self._db.execute("UPDATE papers SET verified=1,digest=?,error='' WHERE id=?",
                                 (record["expected"], key))
            else:
                self._db.execute("UPDATE papers SET verified=0,active=0,digest='',error=? WHERE id=?",
                                 (ARCHIVE_ERRORS[result], key))
        record.update(result=result, saved_at=saved, checked_at=now)

    def close(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=True)
