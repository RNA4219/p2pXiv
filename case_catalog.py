"""検証した地元LLMのZIPとC++の目録エンジンをつなぐ。検索時は通信しない。"""
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import threading
import time
from urllib.parse import quote

BIN = Path(__file__).resolve().parent / "native" / "build" / (
    "p2pxiv-catalog.exe" if os.name == "nt" else "p2pxiv-catalog")
PROJECT = "https://github.com/King-of-Jimoto/Human-Slop-Papers"
MANIFEST = "/mirror-audit.science/seed/human-slop-papers/changes.json"
_MAX = 1024 * 1024
_slots = threading.BoundedSemaphore(2)


def checked_zip(node, key):
    # 呼び出し元からパスを受け取らない。検証後に差し替えられたファイルも拒否。
    with node.lock:
        row = node._row(key)
        files = node.files[key]
        if not row["verified"] or row["error"] or len(files) != 1:
            raise ValueError("受信済みの事例ZIPを指定してください。")
        name = files[0]["name"]
        if not re.fullmatch(r"[0-9a-f]{64}\.zip", name) or not 0 < files[0]["size"] <= 32 * _MAX:
            raise ValueError("事例ZIPのファイル名またはサイズが不正です。")
        path = node._path(key, name)
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != files[0]["size"]
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("事例ZIPの保存状態を確認してください。")
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())) or hashlib.file_digest(
                stream, "sha256").hexdigest() != name[:-4]:
            raise ValueError("事例ZIPのSHA-256が一致しません。")
    return path


def _run(op, path, **args):
    if not BIN.is_file():
        raise RuntimeError("p2pXiv の目録エンジンをビルドしてください。")
    data = json.dumps(dict(op=op, path=str(path), **args), ensure_ascii=False).encode("utf-8")
    if not _slots.acquire(timeout=2):
        raise RuntimeError("目録の処理中です。少し待って再度お試しください。")
    try:
        proc = subprocess.run([str(BIN)], input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if proc.returncode:
            raise ValueError("事例目録を読み取れません。")
        return json.loads(proc.stdout)
    except (subprocess.TimeoutExpired, json.JSONDecodeError):
        raise ValueError("事例目録の処理に失敗しました。") from None
    finally:
        _slots.release()


def search_cases(node, key, q, repro_kind, status, limit, offset):
    result = _run("search", checked_zip(node, key), q=q.strip(), repro_kind=repro_kind,
                  status=status, limit=limit, offset=offset)
    commit = result.get("commit", "")
    for item in result["items"]:
        if re.fullmatch("[0-9a-f]{40}", commit):
            item["case_url"] = f"{PROJECT}/tree/{commit}/" + quote(item["folder"], safe="")
    return dict(result, id=key, offset=offset)


def compare_cases(node, key, other):
    return _run("diff", checked_zip(node, key), new_path=str(checked_zip(node, other)))


class Updates:
    """利用者が確認したときだけ、地元LLMの固定URLから識別情報を取得する。"""
    def __init__(self):
        self.lock = threading.Lock()
        self.latest = None
        self.retry = 0.0

    @staticmethod
    def _fetch():
        conn = http.client.HTTPSConnection("jimoto-llm.org", timeout=6)
        try:
            conn.request("GET", MANIFEST, headers={"User-Agent": "p2pXiv/1", "Accept": "application/json"})
            r = conn.getresponse()
            if r.status != 200:
                raise ValueError
            raw = r.read(_MAX + 1)
            if len(raw) > _MAX:
                raise ValueError
            data = json.loads(raw)
            if (not isinstance(data, dict) or data.get("schema") != 1
                    or not re.fullmatch("[0-9a-f]{40}", data["commit"])
                    or not re.fullmatch("[0-9a-f]{64}", data["sha256"])
                    or not isinstance(data["manifest"], dict) or not data["manifest"]
                    or not all(re.fullmatch("[0-9a-f]{8}", v) for v in data["manifest"].values())):
                raise ValueError
            return data
        finally:
            conn.close()

    def check(self, node, key):
        if not node.public:
            raise ValueError("オンラインの更新確認は公開モードでのみ利用できます。")
        path = checked_zip(node, key)
        with self.lock:
            if time.monotonic() >= self.retry:
                self.latest = None
                self.retry = time.monotonic() + 60
                try:
                    self.latest = self._fetch()
                except (OSError, http.client.HTTPException, KeyError, TypeError, ValueError, RecursionError):
                    raise RuntimeError("更新情報を取得できません。後でもう一度確認してください。") from None
                self.retry = time.monotonic() + 300
            data = self.latest
        if data is None:
            raise RuntimeError("更新確認の再試行を待っています。")
        diff = _run("diff", path, new_manifest=data["manifest"])
        return dict(diff, current=path.stem == data["sha256"], commit=data["commit"],
                    sha256=data["sha256"])
