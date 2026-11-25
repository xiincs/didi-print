"""图片分析服务：同步按需分析 + 后台低优先级预热。

分析结果写入 ``files.meta_json.image_report``，列表/预览/打印共用；
分析失败只记录错误标记，不阻塞文件出现和打印。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.config import Settings
from app.imagepipe.adjust import ImageAdjustment, effective_page_count
from app.imagepipe.analysis import (
    REPORT_VERSION,
    ImageReport,
    analyze_image,
    report_from_meta,
)
from app.storage.models import FileKind, FileRecord, FileStatus
from app.storage.repository import FileRepository

logger = logging.getLogger(__name__)

_SKIPPED_STATUSES = {FileStatus.FAILED, FileStatus.IGNORED, FileStatus.DELETED}


class ImageAnalysisService:
    def __init__(
        self,
        settings: Settings,
        files: FileRepository,
        *,
        on_analyzed: Callable[[str], None] | None = None,
    ) -> None:
        self.settings = settings
        self.files = files
        self.on_analyzed = on_analyzed
        self._executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="didi-image-analysis"
        )
        self._pending: set[str] = set()
        self._lock = threading.Lock()
        self._closed = False

    # ---------- 对外 ----------

    def report_for(self, record: FileRecord) -> ImageReport | None:
        return report_from_meta(record.meta)

    def analyze(self, file_id: str, *, force: bool = False) -> ImageReport | None:
        record = self.files.get(file_id)
        if record is None or record.kind is not FileKind.IMAGE:
            return None
        if record.status in _SKIPPED_STATUSES:
            return None
        if not record.workspace_path:
            return None
        path = Path(record.workspace_path)
        if not path.is_file():
            return None

        if not force:
            cached = report_from_meta(record.meta)
            if cached is not None:
                return cached
            marker = record.meta.get("image_report")
            if (
                isinstance(marker, dict)
                and marker.get("error")
                and marker.get("version") == REPORT_VERSION
            ):
                # 已经失败过，避免每次列表刷新都重试。
                return None

        try:
            report = analyze_image(path, self.settings)
        except Exception as exc:
            logger.warning("图片分析失败 %s: %s", path.name, exc)
            self.files.patch_meta(
                file_id,
                image_report={
                    "version": REPORT_VERSION,
                    "error": str(exc)[:300],
                },
            )
            return None

        adjustment = ImageAdjustment.from_meta(record.meta)
        page_count = effective_page_count(report, adjustment, self.settings)
        self.files.patch_meta(file_id, image_report=report.to_dict())
        self.files.set_status(record.id, record.status, page_count=page_count)
        return report

    def schedule(self, file_id: str) -> None:
        """后台预热；重复调度会被忽略。"""
        if self._closed:
            return
        record = self.files.get(file_id)
        if record is None or record.kind is not FileKind.IMAGE:
            return
        if record.status in _SKIPPED_STATUSES:
            return
        if report_from_meta(record.meta) is not None:
            return
        marker = record.meta.get("image_report")
        if (
            isinstance(marker, dict)
            and marker.get("error")
            and marker.get("version") == REPORT_VERSION
        ):
            return
        with self._lock:
            if file_id in self._pending:
                return
            self._pending.add(file_id)
        try:
            self._executor.submit(self._run, file_id)
        except RuntimeError:  # 解释器退出/executor 已关闭
            with self._lock:
                self._pending.discard(file_id)

    def shutdown(self) -> None:
        self._closed = True
        self._executor.shutdown(wait=False, cancel_futures=True)

    # ---------- 内部 ----------

    def _run(self, file_id: str) -> None:
        try:
            report = self.analyze(file_id)
            if report is not None and self.on_analyzed is not None:
                try:
                    self.on_analyzed(file_id)
                except Exception:
                    logger.exception("图片分析完成回调失败: %s", file_id)
        finally:
            with self._lock:
                self._pending.discard(file_id)
