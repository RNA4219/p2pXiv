"""目録の配布の寿命を管理する。発行鍵と発行用 DB に触れるのは Publication だけ。"""

import hashlib
import json
import os
import secrets
import sqlite3
import stat
from contextlib import ExitStack
from dataclasses import asdict

import catalog_transfer as transfer
from catalog_dht import Pointer, public_key, sign_pointer, verify_pointer
from catalog_format import build_catalog
from catalog_jobs import Announcement


def _secret(path, *, create):
    flags = getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        before = path.lstat()
    except FileNotFoundError:
        if not create:
            raise ValueError("発行鍵が見つかりません。バックアップから復元してください。") from None
        with os.fdopen(os.open(path, flags | os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
            f.write(secrets.token_bytes(32))
            before = os.fstat(f.fileno())
    if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("発行鍵には通常ファイルが必要です。")
    with os.fdopen(os.open(path, flags | os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)), "rb") as f:
        actual = os.fstat(f.fileno())
        if (not os.path.samestat(before, actual) or actual.st_nlink != 1
                or os.name == "posix" and (actual.st_mode & 0o077 or actual.st_uid != os.geteuid())):
            raise ValueError("発行鍵の所有者とアクセス権を確認してください。")
        seed = f.read(33)
    if len(seed) != 32:
        raise ValueError("発行鍵の形式が正しくありません。")
    return seed


class _Seed:
    """配布中の Torrent と、その版の再告知を一緒に置き換える。"""

    def __init__(self, node, pointer, raw):
        self.job = Announcement(pointer, node.public)
        self.resources = ExitStack()
        self.resources.enter_context(transfer.seed(node, raw))

    def close(self):
        self.resources.close()


class Publication:
    def __init__(self, node):
        self.node = node
        self.pointer: Pointer | None = None
        self._seed: _Seed | None = None
        self.has_relations = False
        self.restore_error = ""
        self.db = sqlite3.connect(node.root / "catalog-publication.sqlite3", check_same_thread=False)
        try:
            self.db.execute("""CREATE TABLE IF NOT EXISTS publication(
                id INTEGER PRIMARY KEY CHECK (id=1), pointer TEXT NOT NULL, raw BLOB NOT NULL, active INTEGER NOT NULL)""")
            row = self.db.execute("SELECT pointer,raw,active FROM publication").fetchone()
            if row:
                self._restore(*row)
        except BaseException:
            self.db.close()
            raise

    def _restore(self, encoded, raw, active):
        pointer = Pointer(**json.loads(encoded))
        self.pointer = verify_pointer(pointer, publisher=pointer.publisher)
        try:
            self.has_relations = bool(json.loads(raw).get("relations"))
        except (ValueError, AttributeError, RecursionError):
            self.has_relations = False
        if active:
            try:
                if transfer.make_torrent(raw)[0] != self.pointer.infohash:
                    raise ValueError("保存済みの目録と署名が一致しません。")
                self._seed = _Seed(self.node, self.pointer, raw)
            except (ValueError, OSError, RuntimeError):
                self.restore_error = "目録の配信を再開できません。保存先と容量を確認してください。"

    @property
    def announcement(self):
        return self._seed.job if self._seed else None

    def status(self):
        p, job = self.pointer, self.announcement
        return dict(publisher=p.publisher if p else "", magnet=p.magnet if p else "",
                    seq=p.seq if p else None, infohash=p.infohash if p else "",
                    publishing=self._seed is not None, has_relations=self.has_relations,
                    publication_state=job.state if job else "stopped",
                    publication_error=job.error if job else self.restore_error)

    def publish(self, items, recommendations, relations, subscriptions):
        sk = _secret(self.node.root / "catalog.key", create=self.pointer is None)
        pk = public_key(sk)
        if self.pointer and pk != self.pointer.publisher:
            raise ValueError("既存の発行者と異なる鍵です。")
        if pk in subscriptions:
            raise ValueError("自身の公開鍵は購読から外してください。")
        raw = build_catalog(pk, items, recommendations, relations=relations)
        ih, _ = transfer.make_torrent(raw)
        if self._seed and self.pointer.infohash == ih:
            return
        seq = 1 if self.pointer is None else self.pointer.seq + (ih != self.pointer.infohash)
        pointer = sign_pointer(sk, ih, seq)
        with self.node.lock:
            self.node._ensure_space(2 * len(raw))
        # DB 確定までは現行版を保持し、失敗時には候補だけを解放する。
        candidate = _Seed(self.node, pointer, raw)
        try:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO publication VALUES (1,?,?,1)",
                                (json.dumps(asdict(pointer)), raw))
        except BaseException:
            candidate.close()
            raise
        old, self._seed = self._seed, candidate
        self.pointer = pointer
        self.has_relations = bool(relations)
        self.restore_error = ""
        if old:
            old.close()

    def _release(self):
        old, self._seed = self._seed, None
        if old:
            old.close()

    def stop(self):
        with self.db:
            self.db.execute("UPDATE publication SET active=0")
        self._release()
        self.restore_error = ""

    def close(self):
        # 通常終了では active を変更しない。次回起動時に配布を再開する。
        try:
            self._release()
        finally:
            self.db.close()


def verified_snapshot(store, key):
    row = store.snapshot(key)
    if row is None:
        return None, None
    seq, infohash, signature, raw, digest = row
    pointer = verify_pointer(Pointer(key, "", seq, infohash, signature), publisher=key)
    if hashlib.sha256(raw).hexdigest() != digest or transfer.make_torrent(raw)[0] != infohash:
        raise ValueError("目録の複製を検証できません。")
    return pointer, raw


class Replica:
    """購読者が許可した1件だけを保持する。未受信・配布中・開始失敗を区別する。"""

    def __init__(self):
        self._seed: _Seed | None = None
        self.error = ""

    @property
    def announcement(self):
        return self._seed.job if self._seed else None

    def restore(self, node, key):
        try:
            pointer, raw = verified_snapshot(node.catalog_store, key)
        except (ValueError, OSError, RuntimeError):
            self._fail()
            return
        if pointer:
            self.replace(node, pointer, raw)
        else:
            self.error = ""

    def replace(self, node, pointer, raw):
        try:
            if self._seed and self.announcement.pointer.infohash == pointer.infohash:
                self._seed.job = Announcement(pointer, node.public)
            else:
                old, self._seed = self._seed, _Seed(node, pointer, raw)
                if old:
                    old.close()
            self.error = ""
        except (ValueError, OSError, RuntimeError):
            self._fail()

    def _fail(self):
        self.close()
        self.error = "目録の複製を開始できません。保存先と空き容量を確認してください。"

    def close(self):
        old, self._seed = self._seed, None
        if old:
            old.close()


def replica_status(replica: Replica | None):
    job = replica.announcement if replica else None
    error = replica.error if replica else ""
    state = "error" if error else "queued" if replica else "stopped"
    return dict(replicate=replica is not None, seeding=job is not None,
                replica_state=job.state if job else state,
                replica_error=job.error if job else error,
                replica_announced_at=job.announced_at if job else None)
