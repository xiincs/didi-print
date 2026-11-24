"""目录监听服务：事件驱动 + 稳定检测 + 去重入库。"""

from __future__ import annotations

import fnmatch
import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from threading import Lock

from watchdog.events import (
    FileCreatedEvent,
    FileMovedEvent,
    FileSystemEvent,
    FileSystemEventHandler,
)
from watchdog.observers import Observer

from app.config import Settings
from app.ingest.service import IngestError, IngestResult, IngestService
from app.watcher.stability import wait_until_stable
from app.watcher.wechat_detect import WechatDetection, detect

logger = logging.getLogger(__name__)

_SKIP_NAMES = {"desktop.ini", "thumbs.db"}
_SUPPORTED_SUFFIXES = {
    ".pdf", ".doc", ".docx", ".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".dat"
}


class _Handler(FileSystemEventHandler):
    def __init__(self, owner: WatchService) -> None:
        self.owner = owner

    def on_created(self, event: FileSystemEvent) -> None:
        if isinstance(event, FileCreatedEvent) and not event.is_directory:
            self.owner.submit(Path(event.src_path))

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self.owner.submit(Path(event.src_path))

    def on_moved(self, event: FileSystemEvent) -> None:
        if isinstance(event, FileMovedEvent) and not event.is_directory:
            self.owner.submit(Path(event.dest_path))


class WatchService:
    """只负责发现与入库；预处理/打印由后续流水线消费数据库记录。"""

    def __init__(
        self,
        settings: Settings,
        ingest: IngestService,
        on_ingested: Callable[[IngestResult], None] | None = None,
    ) -> None:
        self.settings = settings
        self.ingest = ingest
        self.on_ingested = on_ingested
        self.detection: WechatDetection | None = None
        self._observer: Observer | None = None  # type: ignore[valid-type]
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="didi-watch")
        self._pending: dict[str, Future[None]] = {}
        self._lock = Lock()

    @property
    def running(self) -> bool:
        return self._observer is not None

    def start(self) -> WechatDetection:
        if self._observer is not None:
            return self.detection or WechatDetection()

        detection = detect(self.settings)
        self.detection = detection

        observer = Observer()
        handler = _Handler(self)
        watched = 0
        for root in detection.roots:
            if not root.exists():
                continue
            observer.schedule(handler, str(root), recursive=True)
            watched += 1
            logger.info("监听微信目录: %s", root)

        inbox = self.settings.inbox_path
        inbox.mkdir(parents=True, exist_ok=True)
        observer.schedule(handler, str(inbox), recursive=False)
        logger.info("监听打印收件箱: %s", inbox)

        if watched == 0:
            logger.warning("没有可监听的微信目录；仅使用收件箱兜底")
        observer.start()
        self._observer = observer
        return detection

    def stop(self) -> None:
        if self._observer is not None:
            self._observer.stop()
            self._observer.join(timeout=5)
            self._observer = None
        self._executor.shutdown(wait=False, cancel_futures=True)

    def submit(self, path: Path) -> None:
        if not self._should_process(path):
            return
        key = str(path)
        with self._lock:
            future = self._pending.get(key)
            if future is not None and not future.done():
                return
            self._pending[key] = self._executor.submit(self._process, path)

    def _should_process(self, path: Path) -> bool:
        name = path.name
        lower = name.lower()
        if lower in _SKIP_NAMES or name.startswith("~$"):
            return False
        if any(fnmatch.fnmatch(lower, pattern.lower()) for pattern in self.settings.wechat.ignore_globs):
            return False
        return path.suffix.lower() in _SUPPORTED_SUFFIXES

    def _process(self, path: Path) -> None:
        try:
            if not wait_until_stable(path, stable_seconds=self.settings.wechat.stable_seconds):
                return
            result = self.ingest.ingest(path, origin="wechat")
            if self.on_ingested is not None:
                self.on_ingested(result)
        except IngestError as exc:
            logger.warning("文件未入库 %s: %s", path, exc)
        except Exception:
            logger.exception("监听处理失败: %s", path)
        finally:
            with self._lock:
                self._pending.pop(str(path), None)
