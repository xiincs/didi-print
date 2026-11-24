"""白名单与轻量魔数校验。

微信收到的文件名不可信：先看扩展名，再看文件头；不符合白名单的一律拒绝。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.storage.models import FileKind

ALLOWED_EXTENSIONS: dict[str, FileKind] = {
    ".pdf": FileKind.PDF,
    ".doc": FileKind.WORD,
    ".docx": FileKind.WORD,
    ".jpg": FileKind.IMAGE,
    ".jpeg": FileKind.IMAGE,
    ".png": FileKind.IMAGE,
    ".heic": FileKind.IMAGE,
    ".heif": FileKind.IMAGE,
    ".webp": FileKind.IMAGE,
}

DENIED_EXTENSIONS = {
    ".exe", ".bat", ".cmd", ".com", ".scr", ".msi", ".dll", ".ps1", ".vbs", ".js",
    ".jar", ".lnk", ".reg", ".hta", ".zip", ".rar", ".7z", ".tar", ".gz",
}

# 压缩包暂不自动解压：安全风险，提示家人解压后重发。
ARCHIVE_EXTENSIONS = {".zip", ".rar", ".7z"}


@dataclass(frozen=True)
class SniffResult:
    ok: bool
    kind: FileKind
    size_bytes: int
    reason: str = ""


def _magic_ok(path: Path, kind: FileKind) -> bool:
    try:
        with path.open("rb") as fp:
            head = fp.read(32)
    except OSError:
        return False
    if not head:
        return False

    match kind:
        case FileKind.PDF:
            return head.startswith(b"%PDF-")
        case FileKind.IMAGE:
            return (
                head.startswith(b"\xff\xd8\xff")          # JPEG
                or head.startswith(b"\x89PNG\r\n\x1a\n")  # PNG
                or (head.startswith(b"RIFF") and head[8:12] == b"WEBP")
                or (head[4:8] == b"ftyp" and head[8:12] in {
                    b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1"
                })                                        # HEIC/HEIF
            )
        case FileKind.WORD:
            return head.startswith(b"PK\x03\x04") or head.startswith(b"\xd0\xcf\x11\xe0")
        case _:
            return False


def sniff(path: Path, *, max_bytes: int) -> SniffResult:
    if not path.exists() or not path.is_file():
        return SniffResult(False, FileKind.OTHER, 0, "文件不存在或不是普通文件")

    suffix = path.suffix.lower()
    size = path.stat().st_size

    if suffix in DENIED_EXTENSIONS:
        hint = "压缩包请先解压后重发" if suffix in ARCHIVE_EXTENSIONS else "该类型文件不允许处理"
        return SniffResult(False, FileKind.OTHER, size, hint)
    kind = ALLOWED_EXTENSIONS.get(suffix)
    if kind is None:
        return SniffResult(False, FileKind.OTHER, size, "暂不支持这种文件类型")
    if size <= 0:
        return SniffResult(False, kind, 0, "文件是空的（0 字节）")
    if size > max_bytes:
        limit_mb = max_bytes // (1024 * 1024)
        return SniffResult(False, kind, size, f"文件超过 {limit_mb} MB 限制")
    if not _magic_ok(path, kind):
        return SniffResult(False, kind, size, "文件内容与扩展名不一致，已拒绝")
    return SniffResult(True, kind, size)
