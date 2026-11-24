"""把候选文件安全复制进 Agent 工作区，并写入 SQLite。

原则：微信原文件只读；同一 SHA-256 只入库一次；不删除、不修改源目录。
"""

from __future__ import annotations

import logging
import re
import shutil
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.config import Settings
from app.ingest.dedupe import sha256_file
from app.ingest.sniff import sniff
from app.storage.models import FileRecord, FileStatus
from app.storage.repository import FileRepository
from app.utils.time import utcnow

logger = logging.getLogger(__name__)

_INVALID_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


class IngestError(ValueError):
    """入库被拒绝，消息可直接展示给家人。"""


@dataclass(frozen=True)
class IngestResult:
    record: FileRecord
    duplicate: bool


def safe_filename(name: str) -> str:
    base = Path(name).name
    base = _INVALID_FILENAME.sub("_", base).strip(" .")
    if not base:
        base = "file"
    stem, suffix = Path(base).stem, Path(base).suffix
    if stem.upper() in _RESERVED_NAMES:
        stem = f"_{stem}"
    if len(stem) > 100:
        stem = stem[:100]
    return f"{stem}{suffix}"


class IngestService:
    def __init__(self, settings: Settings, files: FileRepository) -> None:
        self.settings = settings
        self.files = files

    def find_by_source(self, source: Path) -> FileRecord | None:
        """按微信原文件路径查重（图片有 _h/_t 变体，单靠 SHA 不够）。"""
        return self.files.get_by_source_path(str(source.resolve()))

    def ingest(
        self,
        source: Path,
        *,
        origin: str = "inbox",
        discovered_at: datetime | None = None,
        source_path: Path | None = None,
        meta: dict[str, object] | None = None,
    ) -> IngestResult:
        source = source.resolve()
        if source.suffix.lower() == ".dat":
            raise IngestError(
                "微信图片缓存（.dat）解码尚未经过实测验证，请让老师/家人发送原图，"
                "或把文件复制到打印收件箱。"
            )

        max_bytes = self.settings.storage.max_file_mb * 1024 * 1024
        result = sniff(source, max_bytes=max_bytes)
        if not result.ok:
            raise IngestError(result.reason or "文件校验未通过")

        digest = sha256_file(source)
        existing = self.files.get_by_sha(digest)
        if existing is not None:
            logger.info("重复文件已忽略: %s", source.name)
            return IngestResult(existing, duplicate=True)

        file_id = uuid.uuid4().hex
        display_name = safe_filename(source.name)
        workspace = self.settings.workspace_path / file_id
        workspace.mkdir(parents=True, exist_ok=True)
        target = workspace / display_name

        try:
            shutil.copy2(source, target)
        except OSError as exc:
            raise IngestError(f"无法复制文件：{exc}") from exc

        now = utcnow()
        record = FileRecord(
            id=file_id,
            source_path=str((source_path or source).resolve()),
            workspace_path=str(target),
            sha256=digest,
            display_name=display_name,
            kind=result.kind,
            size_bytes=result.size_bytes,
            page_count=1 if result.kind.value == "image" else None,
            status=FileStatus.DISCOVERED,
            discovered_at=discovered_at or now,
            updated_at=now,
            meta={
                "origin": origin,
                "source_suffix": source.suffix.lower(),
                **(meta or {}),
            },
        )
        try:
            self.files.insert(record)
        except sqlite3.IntegrityError:
            # 并发发现同一文件：以数据库中先到的那条为准。
            shutil.rmtree(workspace, ignore_errors=True)
            existing = self.files.get_by_sha(digest)
            if existing is not None:
                return IngestResult(existing, duplicate=True)
            raise

        logger.info("文件入库: %s -> %s", source, target)
        return IngestResult(record, duplicate=False)

    def scan_inbox(self) -> list[IngestResult]:
        """扫描备用收件箱（非递归），忽略无法处理的文件并记录原因。"""
        inbox = self.settings.inbox_path
        if not inbox.exists():
            return []
        results: list[IngestResult] = []
        for path in sorted(inbox.iterdir()):
            if not path.is_file():
                continue
            try:
                results.append(self.ingest(path, origin="inbox"))
            except IngestError as exc:
                logger.warning("收件箱文件被跳过 %s: %s", path.name, exc)
        return results
