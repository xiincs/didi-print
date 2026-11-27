"""应用运行时容器：装配服务、数据库与事件总线。"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import suppress
from datetime import datetime

from app import __version__
from app.agent.schemas import FileSummary
from app.agent.service import AgentService
from app.config import Settings
from app.content.custom import CustomContentAgent
from app.content.poem import PoemService
from app.content.search import DeepSeekPoemSearch, PoemSearchService
from app.content.studio import ContentStudio
from app.desktop.wechat_text import WechatDesktopReader
from app.docpipe.service import DocPipeline
from app.imagepipe.pipeline import ImagePipeline
from app.imagepipe.review_service import ImageReviewService
from app.ingest.service import IngestService
from app.paths import ensure_runtime_dirs
from app.printing.prepare import PrintPipeline
from app.printing.service import PrintService, create_printer_backend
from app.storage.db import Database
from app.storage.models import FileStatus
from app.storage.repository import (
    ChatRepository,
    FileRepository,
    PreferenceRepository,
    PrintJobRepository,
    VisibleFileCatalog,
)
from app.utils.time import utcnow
from app.watcher.service import WatchService
from app.watcher.wechat_detect import WechatDetection, detect
from app.web.events import EventBus

logger = logging.getLogger(__name__)

_CUSTOM_PROMPT_ACTOR = "system"
_CUSTOM_PROMPT_KEY = "custom_system_prompt"
_CUSTOM_PROMPT_MAX_LENGTH = 4000


class AppRuntime:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.started_at: datetime = utcnow()
        self.events = EventBus()

        self.db = Database(settings.db_path)
        self.file_repo = FileRepository(self.db)
        self.job_repo = PrintJobRepository(self.db)
        self.chat_repo = ChatRepository(self.db)
        self.preference_repo = PreferenceRepository(self.db)

        self.printer_backend = create_printer_backend(settings)
        self.print_service = PrintService(
            settings, self.printer_backend, self.job_repo, self.file_repo
        )
        self.ingest_service = IngestService(settings, self.file_repo)
        # 所有图片先由视觉 Agent 判断；不经过本地规则决策。
        self.image_review = ImageReviewService(
            settings, self.file_repo, on_updated=self._on_image_updated
        )
        self.doc_pipeline = DocPipeline(settings)
        self.image_pipeline = ImagePipeline(settings)
        self.print_pipeline = PrintPipeline(
            settings, self.doc_pipeline, self.image_pipeline
        )
        self.watcher = WatchService(
            settings, self.ingest_service, on_ingested=self._on_file_ingested
        )
        self.wechat_detection: WechatDetection | None = None
        self._print_monitor_task: asyncio.Task[None] | None = None

        poem_search = PoemSearchService(
            DeepSeekPoemSearch(settings.agent),
            require_source=settings.content.poem_require_source,
        )
        self.poem_service = PoemService(settings, poem_search)
        self.content_studio = ContentStudio(settings, self.poem_service)
        self.custom_content_agent = CustomContentAgent(
            settings, custom_prompt_provider=self.custom_system_prompt
        )
        # 只在用户点击「获取文件传输助手内容」时调用；不持续运行。
        self.wechat_text_reader = WechatDesktopReader(settings)
        self.agent_service = AgentService(
            settings,
            files=VisibleFileCatalog(self.file_repo),
            printer=self.print_service,
            content=self.content_studio,
            image_review=self.image_review,
        )

    # ---------- 生命周期 ----------

    async def start(self) -> None:
        ensure_runtime_dirs(self.settings)
        self.db.connect()
        self.db.initialize()
        self.events.attach_loop(asyncio.get_running_loop())
        await self.image_review.start()
        self.wechat_detection = detect(self.settings)

        # 默认监听微信接收目录；可用 DIDI_PRINT_WATCH=0 临时关闭。
        watch_enabled = self.settings.wechat.enabled
        override = os.getenv("DIDI_PRINT_WATCH", "").strip().lower()
        if override in {"1", "true", "yes"}:
            watch_enabled = True
        elif override in {"0", "false", "no"}:
            watch_enabled = False
        if watch_enabled:
            self.wechat_detection = self.watcher.start()
        else:
            logger.info("目录监听未启动（wechat.enabled=false 或 DIDI_PRINT_WATCH=0）")

        # Mock 后端自己维护任务状态，不需要轮询真实队列。
        if self.printer_backend.name != "mock":
            self._print_monitor_task = asyncio.create_task(self._monitor_print_jobs())

        logger.info(
            "滴滴打印后端已启动 v%s，数据目录 %s", __version__, self.settings.data_path
        )

    async def stop(self) -> None:
        if self._print_monitor_task is not None:
            self._print_monitor_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._print_monitor_task
            self._print_monitor_task = None
        self.watcher.stop()
        await self.image_review.stop()
        self.db.close()
        logger.info("滴滴打印后端已停止")

    async def _monitor_print_jobs(self) -> None:
        """轮询真实打印队列，把“已发送”推进为“完成/失败”（FR-4.5）。"""
        interval = self.settings.print.queue_poll_seconds
        while True:
            await asyncio.sleep(interval)
            try:
                changed = await self.print_service.refresh_active()
            except Exception:
                logger.exception("轮询打印任务状态失败")
                continue
            for job in changed:
                logger.info("打印任务 %s 状态更新为 %s", job.id, job.status.value)
                await self.events.publish(
                    {
                        "type": "print.updated",
                        "job_id": job.id,
                        "status": job.status.value,
                    }
                )

    # ---------- 定制打印自定义提示词 ----------

    def custom_system_prompt(self) -> str:
        value = self.preference_repo.get(_CUSTOM_PROMPT_ACTOR, _CUSTOM_PROMPT_KEY)
        if not isinstance(value, str):
            return ""
        return value.strip()[:_CUSTOM_PROMPT_MAX_LENGTH]

    def set_custom_system_prompt(self, prompt: str) -> str:
        cleaned = prompt.strip()
        if len(cleaned) > _CUSTOM_PROMPT_MAX_LENGTH:
            raise ValueError(
                f"自定义提示词最多 {_CUSTOM_PROMPT_MAX_LENGTH} 个字符。"
            )
        self.preference_repo.set(_CUSTOM_PROMPT_ACTOR, _CUSTOM_PROMPT_KEY, cleaned)
        return cleaned

    # ---------- 状态 ----------

    def file_event(self, summary: FileSummary, *, duplicate: bool = False) -> dict:
        return {
            "type": "file.ingested",
            "file": summary.model_dump(mode="json"),
            "duplicate": duplicate,
        }

    def _on_file_ingested(self, result) -> None:
        summary = FileSummary.from_record(result.record)
        self.events.publish_threadsafe(self.file_event(summary, duplicate=result.duplicate))
        if result.record.kind.value == "image":
            # 入库第一时间交给 Agent 判断，不等用户打开列表。
            self.image_review.schedule(result.record.id)

    def _on_image_updated(self, file_id: str) -> None:
        # 分类/整理状态变化：前端刷新文件列表和预览。
        self.events.publish_threadsafe({"type": "file.updated", "file_id": file_id})

    def health(self) -> dict:
        db_ok = self.db.healthy()
        return {
            "status": "ok" if db_ok else "degraded",
            "service": "didi-print",
            "version": __version__,
            "started_at": self.started_at.isoformat(),
            "components": {
                "database": db_ok,
                "printer_backend": self.settings.print.backend,
                "agent": {
                    "rules": True,
                    "llm": self.agent_service.llm_ready,
                    "api_key_present": self.agent_service.api_key_present,
                    "model": self.settings.agent.model,
                },
                "watcher": self.watcher.running,
            },
        }

    def current_wechat_detection(self) -> WechatDetection:
        return self.watcher.detection or self.wechat_detection or detect(self.settings)

    def rescan_wechat(self) -> WechatDetection:
        detection = self.watcher.rescan()
        self.wechat_detection = detection
        return detection

    def system_status(self) -> dict:
        detection = self.current_wechat_detection()
        return {
            "service": {"version": __version__, "started_at": self.started_at.isoformat()},
            "printer": self.print_service.status().model_dump(mode="json"),
            "printer_capabilities": self.print_service.capabilities().model_dump(mode="json"),
            "wechat": {
                "available": detection.available,
                "roots": [str(root) for root in detection.roots],
                "account_count": len(detection.accounts),
                "notes": detection.notes,
            },
            "agent": {
                "llm_ready": self.agent_service.llm_ready,
                "api_key_present": self.agent_service.api_key_present,
                "model": self.settings.agent.model,
                "rules_only": not self.agent_service.llm_ready,
            },
            "pending_files": self.file_repo.count(FileStatus.READY)
            + self.file_repo.count(FileStatus.DISCOVERED),
            "watcher_running": self.watcher.running,
            "lan_only": self.settings.app.lan_only,
        }
