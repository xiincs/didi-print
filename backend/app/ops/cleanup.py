"""保留策略：清理 Agent 工作区与缓存，绝不删除微信原文件。"""

from __future__ import annotations

import logging
import shutil
from datetime import timedelta
from pathlib import Path

from app.config import Settings
from app.content.poem import PoemCache
from app.storage.models import FileStatus
from app.storage.repository import FileRepository
from app.utils.time import utcnow

logger = logging.getLogger(__name__)


class CleanupService:
    def __init__(self, settings: Settings, files: FileRepository) -> None:
        self.settings = settings
        self.files = files

    def purge_old_files(self) -> int:
        cutoff = utcnow() - timedelta(days=self.settings.storage.retention_days)
        removed = 0
        for record in self.files.list_recent(limit=10_000):
            if record.discovered_at >= cutoff:
                continue
            if record.status in {FileStatus.DELETED, FileStatus.FAILED}:
                continue
            if record.workspace_path:
                workspace = Path(record.workspace_path).parent
                shutil.rmtree(workspace, ignore_errors=True)
            preview = self.settings.preview_path / f"{record.id}.png"
            preview.unlink(missing_ok=True)
            shutil.rmtree(
                self.settings.cache_path / "image_pages" / record.id,
                ignore_errors=True,
            )
            self.files.set_status(record.id, FileStatus.DELETED)
            removed += 1
        if removed:
            logger.info("清理过期文件 %d 个", removed)
        return removed

    def purge_caches(self) -> int:
        cache = PoemCache(
            self.settings.cache_path / "content" / "poems",
            cache_days=self.settings.content.cache_days,
        )
        removed = cache.purge_expired()
        if removed:
            logger.info("清理过期内容缓存 %d 个", removed)
        return removed
