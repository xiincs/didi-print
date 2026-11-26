"""目录监听服务：事件驱动 + 稳定检测 + 去重入库。"""

from __future__ import annotations

import fnmatch
import logging
import os
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any

from watchdog.events import (
    FileCreatedEvent,
    FileMovedEvent,
    FileSystemEvent,
    FileSystemEventHandler,
)
from watchdog.observers import Observer

from app.config import Settings
from app.ingest.service import IngestError, IngestResult, IngestService
from app.ingest.sniff import ALLOWED_EXTENSIONS
from app.ingest.wechat_image import WechatImageDecoder
from app.watcher.stability import wait_until_stable
from app.watcher.wechat_detect import WechatDetection, detect

logger = logging.getLogger(__name__)

_SKIP_NAMES = {"desktop.ini", "thumbs.db"}
_SUPPORTED_SUFFIXES = {
    ".pdf", ".doc", ".docx", ".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".dat"
}

# 微信真正存放“收到的文件”的目录（相对账号目录）。
# 4.x：msg/file；3.x：FileStorage/File。
_FILE_SUBDIRS = ("msg/file", "FileStorage/File")
# 图片缓存目录：4.x 是 msg/attach/<会话>/<月份>/Img/*.dat；
# 3.x 是 FileStorage/MsgAttach/<会话>/Image/<月份>/*.dat 或 FileStorage/Image/<月份>/*.dat。
_IMAGE_SUBDIRS = ("msg/attach", "FileStorage/MsgAttach", "FileStorage/Image")
_IMAGE_DIR_NAMES = {"img", "image"}

# 兜底监听整个微信根目录时要绕开的缓存/小程序目录，避免把广告图当作业。
_EXCLUDED_PARTS = {"applet", "cache", "temp", "thumb", "video", "emoticon"}

# 微信/杀毒软件会批量读取历史文件，只更新访问时间；watchdog 会把它当成
# modified 事件。真正的“新收到”文件修改时间就是落盘时间，因此实时事件
# 只接受最近一天内写入的微信文件，旧文件只由启动回填按 scan_days 处理。
_LIVE_MAX_AGE_SECONDS = 24 * 60 * 60


def _is_excluded(path: Path, base: Path | None = None) -> bool:
    """判断文件是否位于缓存/小程序目录中。

    只看监听根目录以下的相对路径，避免把 Windows 临时目录里的
    ``AppData\\Local\\Temp`` 误判成微信缓存。
    """
    parts = path.parts
    if base is not None:
        try:
            parts = path.relative_to(base).parts
        except ValueError:
            parts = path.parts
    return any(part.lower() in _EXCLUDED_PARTS for part in parts[:-1])


def _has_image_component(path: Path) -> bool:
    """路径自身或最近三层父目录里是否有 Img/Image（兼容 4.x/3.x 布局）。"""
    names = [
        name.lower()
        for name in [path.name, *(parent.name for parent in list(path.parents)[:3])]
    ]
    if any(name in _EXCLUDED_PARTS for name in names):
        return False
    return any(name in _IMAGE_DIR_NAMES for name in names)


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
        self._handler = _Handler(self)
        self._file_targets: list[Path] = []
        self._image_targets: list[Path] = []
        self._watches: dict[str, Any] = {}
        self._fixed_watch_keys: set[str] = set()
        self._watch_lock = Lock()
        self._rescan_lock = Lock()
        self._stop_event = Event()
        self._rescan_thread: Thread | None = None
        self._notes_signature: tuple[str, ...] = ()
        self.image_decoder = WechatImageDecoder(
            settings.cache_path / "wechat_image_keys.json",
            ffmpeg_path=settings.wechat.ffmpeg_path,
        )
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="didi-watch")
        self._pending: dict[str, Future[None]] = {}
        self._lock = Lock()

    @property
    def running(self) -> bool:
        return self._observer is not None

    def start(self) -> WechatDetection:
        if self._observer is not None:
            return self.detection or WechatDetection()

        self._stop_event.clear()
        detection = detect(self.settings)
        self.detection = detection
        self._log_detection(detection)
        self._file_targets, self._image_targets = self._content_dirs(detection)

        observer = Observer()
        self._observer = observer
        watched = 0
        for target in self._file_targets:
            if self._schedule(str(target), recursive=True):
                watched += 1
                logger.info("监听微信目录: %s", target)
        for target in self._image_targets:
            if self._schedule(str(target), recursive=True):
                watched += 1
                logger.info("监听微信图片目录: %s", target)

        inbox = self.settings.inbox_path
        inbox.mkdir(parents=True, exist_ok=True)
        if self._schedule(str(inbox), recursive=False):
            self._fixed_watch_keys.add(os.path.normcase(str(inbox)))
        logger.info("监听打印收件箱: %s", inbox)

        if watched == 0:
            logger.warning("没有可监听的微信目录；仅使用收件箱兜底")
        observer.start()
        self._backfill()
        self._backfill_images()
        self._start_rescan_loop()
        return detection

    def stop(self) -> None:
        self._stop_event.set()
        if self._rescan_thread is not None:
            self._rescan_thread.join(timeout=2)
            self._rescan_thread = None
        if self._observer is not None:
            self._observer.stop()
            self._observer.join(timeout=5)
            self._observer = None
        with self._watch_lock:
            self._watches.clear()
            self._fixed_watch_keys.clear()
        self._executor.shutdown(wait=False, cancel_futures=True)

    def rescan(self) -> WechatDetection:
        """重新探测微信目录；运行中新增/失效的目录即时生效。

        新电脑常见顺序是“应用先开机自启、微信后登录”，或微信把文件保存
        位置改到 OneDrive/其他盘；只在启动时探测一次会一直看不到文件。
        """
        with self._rescan_lock:
            detection = detect(self.settings)
            self.detection = detection
            self._log_detection(detection)
            self._file_targets, self._image_targets = self._content_dirs(detection)
            if self._observer is None:
                return detection

            added_files, added_images = self._sync_watches()
            if added_files:
                self._backfill(added_files)
            if added_images:
                self._backfill_images(added_images)
            return detection

    def _schedule(self, path: str, *, recursive: bool) -> bool:
        key = os.path.normcase(path)
        with self._watch_lock:
            if key in self._watches or self._observer is None:
                return False
            try:
                watch = self._observer.schedule(
                    self._handler, path, recursive=recursive
                )
            except (OSError, ValueError) as exc:
                logger.warning("无法监听 %s: %s", path, exc)
                return False
            self._watches[key] = watch
            return True

    def _sync_watches(self) -> tuple[list[Path], list[Path]]:
        """把监听目标同步到当前探测结果，返回新增的文件/图片目录。"""
        added_files = [
            target
            for target in self._file_targets
            if self._schedule(str(target), recursive=True)
        ]
        for target in added_files:
            logger.info("发现新的微信目录，开始监听: %s", target)
        added_images = [
            target
            for target in self._image_targets
            if self._schedule(str(target), recursive=True)
        ]
        for target in added_images:
            logger.info("发现新的微信图片目录，开始监听: %s", target)

        current = {
            os.path.normcase(str(path))
            for path in (*self._file_targets, *self._image_targets)
        }
        with self._watch_lock:
            stale = [
                (key, watch)
                for key, watch in self._watches.items()
                if key not in current and key not in self._fixed_watch_keys
            ]
            for key, watch in stale:
                self._watches.pop(key, None)
                try:
                    self._observer.unschedule(watch)  # type: ignore[union-attr]
                except (KeyError, OSError):
                    continue
                logger.info("停止监听已失效的微信目录: %s", key)
        return added_files, added_images

    def _start_rescan_loop(self) -> None:
        interval = self.settings.wechat.rescan_seconds
        if interval <= 0:
            return
        self._rescan_thread = Thread(
            target=self._rescan_loop,
            name="didi-wechat-rescan",
            daemon=True,
        )
        self._rescan_thread.start()

    def _rescan_loop(self) -> None:
        interval = self.settings.wechat.rescan_seconds
        while not self._stop_event.wait(interval):
            try:
                self.rescan()
            except Exception:
                logger.exception("重新探测微信目录失败")

    def _log_detection(self, detection: WechatDetection) -> None:
        signature = tuple(detection.notes)
        if signature == self._notes_signature:
            return
        self._notes_signature = signature
        for note in detection.notes:
            logger.info("微信探测: %s", note)

    def submit(self, path: Path, *, assume_stable: bool = False) -> None:
        if not self._should_process(path, assume_stable=assume_stable):
            return
        key = str(path)
        with self._lock:
            future = self._pending.get(key)
            if future is not None and not future.done():
                return
            self._pending[key] = self._executor.submit(
                self._process, path, assume_stable
            )

    def _is_image_dat(self, path: Path) -> bool:
        if path.stem.lower().endswith(("_t", "_h")):
            return False
        if not any(path.is_relative_to(target) for target in self._image_targets):
            return False
        return _has_image_component(path)

    @staticmethod
    def _recently_written(path: Path) -> bool:
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return False
        return time.time() - mtime <= _LIVE_MAX_AGE_SECONDS

    def _should_process(self, path: Path, *, assume_stable: bool = False) -> bool:
        name = path.name
        lower = name.lower()
        if lower in _SKIP_NAMES or name.startswith("~$"):
            return False
        suffix = path.suffix.lower()
        if suffix == ".dat":
            if not self.settings.wechat.decode_dat_images:
                return False
            if not self._is_image_dat(path):
                return False
            return assume_stable or self._recently_written(path)

        base = next(
            (target for target in self._file_targets if path.is_relative_to(target)), None
        )
        if base is not None:
            if _is_excluded(path, base):
                return False
            if not assume_stable and not self._recently_written(path):
                return False
        if any(fnmatch.fnmatch(lower, pattern.lower()) for pattern in self.settings.wechat.ignore_globs):
            return False
        return suffix in _SUPPORTED_SUFFIXES

    def _await_stable(self, path: Path, assume_stable: bool) -> bool:
        stable_seconds = self.settings.wechat.stable_seconds
        if assume_stable:
            stable_seconds = min(stable_seconds, 1.0)
        return wait_until_stable(path, stable_seconds=stable_seconds)

    def _process(self, path: Path, assume_stable: bool = False) -> None:
        try:
            if path.suffix.lower() == ".dat":
                self._process_image(path, assume_stable)
                return
            # 回填时文件通常已落盘；仍做一次短稳定检测，避免复制半截文件。
            if not self._await_stable(path, assume_stable):
                return
            # 访问时间变化也会触发 modified 事件；同一路径同一大小说明已经
            # 入库过，不必再完整读一遍算 SHA。
            existing = self.ingest.find_by_source(path)
            if existing is not None:
                try:
                    if existing.size_bytes == path.stat().st_size:
                        return
                except OSError:
                    return
            discovered_at = None
            if assume_stable:
                # 回填的是微信里已有的文件：用文件时间排序，避免全按“现在”排。
                try:
                    discovered_at = datetime.fromtimestamp(
                        path.stat().st_mtime, tz=UTC
                    )
                except OSError:
                    discovered_at = None
            result = self.ingest.ingest(
                path, origin="wechat", discovered_at=discovered_at
            )
            if self.on_ingested is not None:
                self.on_ingested(result)
        except IngestError as exc:
            logger.warning("文件未入库 %s: %s", path, exc)
        except Exception:
            logger.exception("监听处理失败: %s", path)
        finally:
            with self._lock:
                self._pending.pop(str(path), None)

    def _process_image(self, path: Path, assume_stable: bool) -> None:
        try:
            if not self._await_stable(path, assume_stable):
                return
            # 同一张图的 _h/_t 变体共用 base 路径；已入库就不再解码。
            if self.ingest.find_by_source(path) is not None:
                return
            decoded = self.image_decoder.decode_base(path)
            if decoded is None:
                logger.debug("跳过不可解码的微信图片: %s", path)
                return

            temp_dir = self.settings.cache_path / "wechat_images"
            temp_dir.mkdir(parents=True, exist_ok=True)
            temp = temp_dir / decoded.name
            temp.write_bytes(decoded.data)
            session = ""
            parents = list(path.parents)
            if len(parents) > 3 and parents[3].name.lower() in {"attach", "msgattach"}:
                session = parents[2].name
            try:
                result = self.ingest.ingest(
                    temp,
                    origin="wechat_image",
                    discovered_at=datetime.fromtimestamp(decoded.mtime, tz=UTC),
                    source_path=path,
                    meta={
                        "wechat_group": path.stem,
                        "wechat_session": session,
                    },
                )
                if self.on_ingested is not None:
                    self.on_ingested(result)
            finally:
                temp.unlink(missing_ok=True)
        except IngestError as exc:
            logger.warning("微信图片未入库 %s: %s", path, exc)
        except Exception:
            logger.exception("微信图片处理失败: %s", path)
        finally:
            with self._lock:
                self._pending.pop(str(path), None)

    def _content_dirs(
        self, detection: WechatDetection
    ) -> tuple[list[Path], list[Path]]:
        """只监听真正存放文件/图片的子目录，避免递归缓存产生噪音。

        自动探测到的根目录如果不符合已知结构，就不整棵递归监听（否则会把
        小程序缓存、广告图当作业）；只有用户显式配置的目录才退回整根监听。
        """
        configured = {
            os.path.normcase(str(self.settings.resolve_path(path)))
            for path in self.settings.wechat.watch_dirs
        }
        file_targets: list[Path] = []
        image_targets: list[Path] = []
        for root in detection.roots:
            found_files = False
            try:
                accounts = [path for path in root.iterdir() if path.is_dir()]
            except OSError as exc:
                logger.warning("无法读取微信目录 %s: %s", root, exc)
                accounts = []
            for account in accounts:
                for relative in _FILE_SUBDIRS:
                    candidate = account / relative
                    if candidate.is_dir():
                        file_targets.append(candidate)
                        found_files = True
                for relative in _IMAGE_SUBDIRS:
                    candidate = account / relative
                    if candidate.is_dir():
                        image_targets.append(candidate)
            if found_files:
                continue
            if os.path.normcase(str(root)) in configured:
                file_targets.append(root)
            else:
                logger.warning("未在 %s 找到微信文件子目录，跳过自动监听", root)
        return _dedupe_paths(file_targets), _dedupe_paths(image_targets)

    def _backfill(self, targets: list[Path] | None = None) -> None:
        """启动时把微信目录里最近收到的文件补进列表。

        只读取文件时间与大小；数量由 ``wechat.scan_limit`` 和
        ``wechat.scan_days`` 限制，避免一次复制大量历史文件。
        """
        if not self.settings.wechat.scan_existing:
            return
        limit = self.settings.wechat.scan_limit
        if limit <= 0:
            return
        days = self.settings.wechat.scan_days
        cutoff = time.time() - days * 86400 if days > 0 else None

        candidates: list[tuple[float, Path]] = []
        seen: set[str] = set()
        for target in (self._file_targets if targets is None else targets):
            for dirpath, _dirnames, filenames in os.walk(target):
                for filename in filenames:
                    if Path(filename).suffix.lower() not in ALLOWED_EXTENSIONS:
                        continue
                    path = Path(dirpath) / filename
                    if _is_excluded(path, target):
                        continue
                    try:
                        mtime = path.stat().st_mtime
                    except OSError:
                        continue
                    if cutoff is not None and mtime < cutoff:
                        continue
                    key = os.path.normcase(str(path))
                    if key in seen:
                        continue
                    seen.add(key)
                    candidates.append((mtime, path))

        candidates.sort(key=lambda item: item[0], reverse=True)
        selected = candidates[:limit]
        for _, path in selected:
            self.submit(path, assume_stable=True)
        window = f"最近 {days} 天内" if days > 0 else "全部历史文件"
        if candidates:
            logger.info(
                "启动回填：%s发现 %d 个文件，入库最新 %d 个",
                window,
                len(candidates),
                len(selected),
            )
        else:
            logger.info("启动回填：%s没有发现可入库的微信文件", window)

    def _backfill_images(self, targets: list[Path] | None = None) -> None:
        """回填最近的微信图片；优先使用原图，跳过表情/实况等 wxgf 容器。"""
        if not self.settings.wechat.scan_existing:
            return
        if not self.settings.wechat.decode_dat_images:
            return
        limit = self.settings.wechat.scan_limit
        if limit <= 0:
            return
        days = self.settings.wechat.scan_days
        cutoff = time.time() - days * 86400 if days > 0 else None

        candidates: list[tuple[float, Path]] = []
        seen: set[str] = set()
        for target in (self._image_targets if targets is None else targets):
            for dirpath, _dirnames, filenames in os.walk(target):
                if not _has_image_component(Path(dirpath)):
                    continue
                for filename in filenames:
                    lower = filename.lower()
                    if not lower.endswith(".dat"):
                        continue
                    if Path(filename).stem.endswith(("_t", "_h")):
                        continue
                    path = Path(dirpath) / filename
                    if not self._is_image_dat(path):
                        continue
                    try:
                        mtime = path.stat().st_mtime
                    except OSError:
                        continue
                    if cutoff is not None and mtime < cutoff:
                        continue
                    key = os.path.normcase(str(path))
                    if key in seen:
                        continue
                    seen.add(key)
                    candidates.append((mtime, path))

        candidates.sort(key=lambda item: item[0], reverse=True)
        selected = candidates[:limit]
        for _, path in selected:
            self.submit(path, assume_stable=True)
        window = f"最近 {days} 天内" if days > 0 else "全部历史图片"
        if candidates:
            logger.info(
                "启动回填：%s发现 %d 张微信图片，尝试入库最新 %d 张",
                window,
                len(candidates),
                len(selected),
            )
        else:
            logger.info("启动回填：%s没有发现微信图片", window)


def _dedupe_paths(paths: list[Path]) -> list[Path]:
    seen: set[str] = set()
    result: list[Path] = []
    for path in paths:
        key = os.path.normcase(str(path))
        if key in seen:
            continue
        seen.add(key)
        result.append(path)
    return result
