"""標準 .torrent と magnet の読み書き。書誌情報は info 辞書の外側に置く。"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

import libtorrent as lt

MAX_META = 4 * 1024**2
MAX_PDF = 100 * 1024**2
MAX_DATA = 2 * 1024**3
PIECE = 256 * 1024
LIMITS = dict(title=300, authors=300, abstract=4000, category=80, license=100, doi=200)
AUDIT_SEED = re.compile(rb"https://jimoto-llm\.org/mirror-audit\.science/seed/[0-9a-f]{64}\.zip")


def metadata(fields: dict, fallback: str) -> dict:
    result = {}
    for key, limit in LIMITS.items():
        value = fields.get(key) or ""
        if not isinstance(value, str) or len(value) > limit or "\x00" in value:
            raise ValueError(f"{key} を {limit} 文字以内で入力してください。")
        value.encode("utf-8")
        result[key] = value.strip()
    result["title"] = result["title"] or fallback[:300]
    result["category"] = result["category"] or "未分類"
    return result


def validate_name(name: str) -> None:
    path = PureWindowsPath(name)
    if (not name.strip() or name in (".", "..") or name.endswith((" ", "."))
            or any(ord(c) < 32 or c in '/\\:*?"<>|' for c in name)
            or path.is_reserved() or len(name.encode()) > 240):
        raise ValueError("使用できないファイル名が含まれます。")


def check_files(ti: lt.torrent_info) -> list[dict]:
    if not 0 < ti.total_size() <= MAX_DATA or not 0 < ti.num_files() <= 2048:
        raise ValueError("1件の上限は2 GiB、2,048ファイルです。")
    storage = ti.files()
    files = []
    seen = set()
    for index in range(ti.num_files()):
        flags = storage.file_flags(index)
        if flags & lt.file_storage.flag_symlink:
            raise ValueError("シンボリックリンクを含むTorrentは扱えません。")
        parts = storage.file_path(index).replace("\\", "/").split("/")
        for part in parts:
            validate_name(part)
        name = "/".join(parts)
        if name.casefold() in seen or len(parts) > 32:
            raise ValueError("ファイル名の重複または深すぎる階層があります。")
        seen.add(name.casefold())
        if not flags & lt.file_storage.flag_pad_file:
            files.append({"name": name, "size": storage.file_size(index)})
    if not files:
        raise ValueError("Torrentにファイルがありません。")
    return files


def identifier(hashes: lt.info_hash_t) -> str:
    if hashes.has_v1():
        return str(hashes.v1)
    if hashes.has_v2():
        return str(hashes.v2)
    raise ValueError("Torrentの識別子がありません。")


def read_torrent(raw: bytes):
    if not 0 < len(raw) <= MAX_META:
        raise ValueError(".torrent は4 MiB以内で指定してください。")
    try:
        ti = lt.torrent_info(raw)
        body = lt.bdecode(raw)
        if not isinstance(body, dict) or b"info" not in body:
            raise ValueError
    except Exception:
        raise ValueError("正しい .torrent ファイルを選択してください。") from None
    files = check_files(ti)
    fallback = ti.name()
    if fallback.lower().endswith(".pdf"):
        fallback = fallback[:-4]
    try:
        meta = metadata(json.loads(body[b"p2pxiv"]), fallback)
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
        meta = metadata({}, fallback)
    return ti, files, meta


def audit_web_seeds(raw: bytes, ti: lt.torrent_info) -> list[str]:
    """検査済みの単一 ZIP だけに、BEP 19 の固定配布先を1件許可する。"""
    if ti.num_files() != 1 or not ti.name().endswith(".zip"):
        return []
    body = lt.bdecode(raw)
    # files があれば、実ファイルが1個でも BEP 19 ではディレクトリ配布になる。
    if b"files" in body[b"info"] or ti.files().file_path(0) != ti.name():
        return []
    urls = body.get(b"url-list")
    # パーサーによる正規化やパーセント復号の前のバイト列で照合する。
    for url in urls if isinstance(urls, list) else [urls]:
        if isinstance(url, bytes) and AUDIT_SEED.fullmatch(url):
            return [url.decode("ascii")]
    return []


def archive_digest(seeds: list[str], name: str) -> str:
    """地元LLMの単一ZIPで、配布URLとファイル名が同じハッシュを示す場合だけ扱う。"""
    if seeds and re.fullmatch(r"[0-9a-f]{64}\.zip", name) and seeds[0].endswith("/" + name):
        return name[:-4]
    return ""


def read_magnet(uri: str):
    if not isinstance(uri, str) or len(uri) > 8192 or not uri.startswith("magnet:?"):
        raise ValueError("magnet:? から始まるリンクを指定してください。")
    try:
        parsed = lt.parse_magnet_uri(uri)
        key = identifier(parsed.info_hashes)
    except Exception:
        raise ValueError("マグネットリンクの識別子を確認してください。") from None
    return parsed, metadata({}, parsed.name or key)


def trackers(urls):
    result = []
    for url in urls:
        try:
            split = urlsplit(url)
            if (split.scheme in ("https", "http", "udp") and split.hostname
                    and not split.username and not split.password and len(url) <= 2048):
                result.append(url)
        except ValueError:
            pass
    return list(dict.fromkeys(result))[:32]


def create_pdf(path: Path, fields: dict) -> tuple[bytes, str]:
    validate_name(path.name)
    if (path.suffix.lower() != ".pdf" or not path.is_file()
            or path.is_symlink() or not 0 < path.stat().st_size <= MAX_PDF):
        raise ValueError("100 MiB以下のPDFを選択してください。")
    meta = metadata(fields, path.stem)
    digest = hashlib.sha256()
    pieces = bytearray()
    length = 0
    with path.open("rb") as stream:
        while block := stream.read(PIECE):
            if not length and not block.startswith(b"%PDF-"):
                raise ValueError("PDFの先頭を確認できません。")
            length += len(block)
            if length > MAX_PDF:
                raise ValueError("PDFは100 MiBまでです。")
            digest.update(block)
            # BEP 3 のピース検証用。ライブラリでのファイル照合は SHA-256。
            pieces.extend(hashlib.sha1(block, usedforsecurity=False).digest())
    info = {b"name": path.name.encode(), b"piece length": PIECE,
            b"pieces": bytes(pieces), b"length": length}
    return lt.bencode({b"info": info, b"created by": b"p2pXiv",
                       b"p2pxiv": json.dumps(meta, ensure_ascii=False).encode()}), digest.hexdigest()


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
