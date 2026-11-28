"""图片 Agent 后台队列：入库即判断，整理结果落库并通知前端。

所有图片的处理入口。模型不可用/超时/出错时只标记失败，预览和打印回退到
原图；不会用本地规则自动裁剪或增强。
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
import os
import shutil
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from openai import AsyncOpenAI

from app.config import Settings
from app.imagepipe.edit import render_layout_page_sources
from app.imagepipe.edit_plan import (
    PENDING_STATUSES,
    EditPlan,
    ImageAIResult,
    PageAIResult,
)
from app.imagepipe.editor_agent import ImageEditAgent, ImageEditAgentError
from app.storage.models import FileKind, FileRecord, FileStatus
from app.storage.repository import FileRepository

logger = logging.getLogger(__name__)

_SKIPPED_FILE_STATUSES = {FileStatus.FAILED, FileStatus.IGNORED, FileStatus.DELETED}
_TERMINAL_AI_STATUSES = {"ready", "rejected", "skipped"}
# 这些是模型输出预算/空响应问题，重跑一次通常能恢复；密钥/余额错误不重试。
_RETRYABLE_ERROR_MARKERS = (
    "长度上限",
    "模型调用失败",
)


class ImageReviewService:
    """单并发后台队列；所有图片先由 Agent 判断。"""

    def __init__(
        self,
        settings: Settings,
        files: FileRepository,
        *,
        on_updated: Callable[[str], None] | None = None,
        agent_factory: Callable[[], ImageEditAgent] | None = None,
    ) -> None:
        self.settings = settings
        self.files = files
        self.on_updated = on_updated
        self._agent_factory = agent_factory
        # 优先级队列：新入库/用户重跑优先于启动时的旧图回填。
        self._queue: asyncio.PriorityQueue[tuple[int, int, str]] | None = None
        self._seq = itertools.count()
        self._workers: list[asyncio.Task[None]] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pending: set[str] = set()
        self._lock = threading.Lock()
        self._started = False
        self._closed = False
        self._client: AsyncOpenAI | None = None

    # ------------------------------------------------------------ 生命周期

    @property
    def enabled(self) -> bool:
        # 图片 AI 只受 image.ai_review 与密钥控制；不依赖聊天 Agent 的 enabled。
        return bool(
            self.settings.image.ai_review
            and os.getenv(self.settings.agent.api_key_env, "").strip()
        )

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        if not self.enabled:
            logger.info("图片 AI 识别未启用，图片将按原图处理")
            return
        try:
            self._client = AsyncOpenAI(
                api_key=os.getenv(self.settings.agent.api_key_env, "").strip(),
                base_url=self.settings.agent.base_url or None,
                timeout=60,
            )
        except Exception:
            logger.warning("图片 Agent 客户端初始化失败，将在每次任务中重试", exc_info=True)
        self._loop = asyncio.get_running_loop()
        self._queue = asyncio.PriorityQueue()
        concurrency = max(
            1, min(6, self.settings.image.ai_concurrency)
        )
        for index in range(concurrency):
            self._workers.append(
                asyncio.create_task(
                    self._worker(index), name=f"didi-image-review-{index}"
                )
            )
        ids = await asyncio.to_thread(self._scan_unfinished)
        for file_id in ids:
            self._enqueue(file_id, force=False, mark=False, priority=10)
        logger.info("图片 AI 识别队列已启动，回填 %d 张", len(ids))

    async def stop(self) -> None:
        self._closed = True
        for task in self._workers:
            task.cancel()
        for task in self._workers:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._workers.clear()
        if self._client is not None:
            with contextlib.suppress(Exception):
                await self._client.close()
            self._client = None
        self._started = False

    def schedule(self, file_id: str, *, force: bool = False) -> None:
        """入库/列表刷新时调用；线程安全。新图片优先于启动回填。"""
        if not self.enabled or self._closed:
            return
        self._enqueue(file_id, force=force, mark=True, priority=0)

    async def rerun(self, file_id: str) -> bool:
        """用户点“AI 重新优化”：保留旧计划作为上下文，重新入队。"""
        if not self.enabled or self._loop is None or self._queue is None:
            return False
        record = self.files.get(file_id)
        if record is None or record.kind is not FileKind.IMAGE:
            return False
        with self._lock:
            if file_id in self._pending:
                return False
        previous = self.result_for(record)
        if previous is None:
            draft = ImageAIResult.new("queued", "已重新加入整理队列")
        else:
            # 不要把上一轮的 plan/pages 清掉：重跑时父 Agent 和每页子 Agent
            # 都能看到旧计划，是否沿用由它们自己决定。
            draft = replace(
                previous,
                status="queued",
                activity="已重新加入整理队列",
                error=None,
                attention=False,
                reviewed_at=ImageAIResult.new().reviewed_at,
            )
            # 旧页面只作为子 Agent 的初始计划上下文；排队阶段不显示旧的
            # 失败/黄色提示，避免 UI 把“重新整理中”误显示成“需要检查”。
            draft.pages = [
                replace(
                    page,
                    status="ready",
                    attention=False,
                    error=None,
                )
                for page in previous.pages
            ]
        self.files.patch_meta(file_id, image_ai=draft.to_dict())
        self._notify(file_id)
        self._enqueue(file_id, force=True, mark=False, priority=0)
        return True

    # ------------------------------------------------------------ 查询

    def result_for(self, record: FileRecord) -> ImageAIResult | None:
        return ImageAIResult.from_meta(record.meta)

    def is_pending(self, record: FileRecord) -> bool:
        if not self.enabled or record.kind is not FileKind.IMAGE:
            return False
        result = self.result_for(record)
        if result is None:
            return True
        return result.pending

    def pending_ids(self, records: list[FileRecord]) -> list[str]:
        return [record.id for record in records if self.is_pending(record)]

    # ------------------------------------------------------------ 队列

    def _enqueue(
        self, file_id: str, *, force: bool, mark: bool, priority: int = 0
    ) -> None:
        if not self.enabled or self._closed:
            return
        record = self.files.get(file_id)
        if record is None or record.kind is not FileKind.IMAGE:
            return
        if record.status in _SKIPPED_FILE_STATUSES:
            return
        result = self.result_for(record)
        if result is not None and not force:
            if result.status in _TERMINAL_AI_STATUSES:
                return
            if result.status == "failed":
                # 失败不自动重试，避免反复消耗额度；用户可手动重新优化。
                return
        loop = self._loop
        queue = self._queue
        if loop is None or queue is None:
            # 服务尚未启动：不要写入 queued 标记，避免永远停在排队中。
            return
        with self._lock:
            if file_id in self._pending:
                return
            self._pending.add(file_id)
        if mark and (
            result is None or result.status != "queued" or not result.activity
        ):
            self.files.patch_meta(
                file_id,
                image_ai=ImageAIResult.new(
                    "queued", "已加入整理队列"
                ).to_dict(),
            )
            self._notify(file_id)
        item = (priority, next(self._seq), file_id)
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            queue.put_nowait(item)
        else:
            loop.call_soon_threadsafe(queue.put_nowait, item)

    async def _worker(self, index: int) -> None:
        assert self._queue is not None
        while True:
            _priority, _seq, file_id = await self._queue.get()
            try:
                await self._run(file_id)
            except asyncio.CancelledError:
                with self._lock:
                    self._pending.discard(file_id)
                raise
            except Exception:
                logger.exception("图片 AI 队列任务异常: %s", file_id)
            finally:
                with self._lock:
                    self._pending.discard(file_id)
                self._queue.task_done()

    async def _run(self, file_id: str) -> None:
        record = self.files.get(file_id)
        if record is None or record.kind is not FileKind.IMAGE:
            return
        if record.status in _SKIPPED_FILE_STATUSES:
            return
        if not record.workspace_path:
            self._save_failed(file_id, "图片文件还没有准备好")
            return
        path = Path(record.workspace_path)
        if not path.is_file():
            self._save_failed(file_id, "图片文件已经不在工作区")
            return

        self._save_result(
            file_id,
            ImageAIResult.new("reviewing", "正在打开图片"),
            notify=True,
        )
        try:
            result = await self._review_once(path, record)
            if self._should_retry(result):
                logger.warning(
                    "图片 AI 未完成，自动重试一次 %s: %s",
                    record.display_name,
                    result.error,
                )
                latest = self.files.get(file_id)
                if latest is not None and latest.status not in _SKIPPED_FILE_STATUSES:
                    result = await self._review_once(path, latest)
            self._save_result(file_id, result, notify=True)
            if result.status == "failed":
                logger.warning(
                    "图片 AI 未完成 %s: %s / %s / %d 步 / %s",
                    record.display_name,
                    result.verdict,
                    result.summary,
                    result.steps,
                    result.error,
                )
            else:
                logger.info(
                    "图片 AI 完成 %s: %s / %s / %d 步",
                    record.display_name,
                    result.verdict,
                    result.summary,
                    result.steps,
                )
        except ImageEditAgentError as exc:
            logger.warning("图片 AI 失败 %s: %s", record.display_name, exc)
            previous = self.result_for(self.files.get(file_id) or record)
            result = previous or ImageAIResult.new("failed")
            result.status = "failed"
            result.error = str(exc)[:300]
            if not result.summary:
                result.summary = "AI 整理失败，按原图打印"
            self._save_result(file_id, result, notify=True)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("图片 AI 异常 %s", record.display_name)
            previous = self.result_for(self.files.get(file_id) or record)
            result = previous or ImageAIResult.new("failed")
            result.status = "failed"
            message = "图片整理出现内部错误，已保留当前处理结果。请重试或预览确认。"
            result.error = message
            result.summary = "AI 整理失败，按原图打印"
            if message not in result.warnings:
                result.warnings = [*result.warnings, message][:10]
            self._save_result(file_id, result, notify=True)

    # ------------------------------------------------------------ 落库

    async def _review_once(self, path: Path, record: FileRecord) -> ImageAIResult:
        previous = self.result_for(record)
        initial_plan = None
        if (
            previous is not None
            and previous.verdict == "printable"
            and previous.plan is not None
            and not previous.plan.is_identity
        ):
            # 重跑时保留上一轮已经确认的版面，避免从中缝/方向重来。
            initial_plan = previous.plan

        parent_agent = self._new_agent()
        parent = await parent_agent.review(
            path,
            record.display_name,
            on_draft=lambda draft: self._save_result(
                record.id, draft, notify=True
            ),
            on_activity=self._activity_reporter(record.id),
            initial_plan=initial_plan,
            mode="layout",
        )
        if parent.verdict != "printable" or parent.status != "ready":
            return parent
        return await self._review_pages(path, record, parent, previous)

    def _new_agent(self) -> ImageEditAgent:
        return (
            self._agent_factory()
            if self._agent_factory is not None
            else ImageEditAgent(self.settings, client=self._client)
        )

    def _write_layout_pages(
        self, path: Path, file_id: str, plan: EditPlan
    ) -> list[Path]:
        """切出每页 source（带安全边距，不含任何预裁）。"""
        directory = self.settings.cache_path / "image_pages" / file_id
        if directory.exists():
            shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True, exist_ok=True)
        pages = render_layout_page_sources(path, plan)
        paths: list[Path] = []
        try:
            for index, page in enumerate(pages, start=1):
                destination = directory / f"p{index}.jpg"
                page.save(destination, "JPEG", quality=95)
                paths.append(destination)
        finally:
            for page in pages:
                page.close()
        return paths

    async def _review_pages(
        self,
        path: Path,
        record: FileRecord,
        parent: ImageAIResult,
        previous: ImageAIResult | None,
    ) -> ImageAIResult:
        """切页后为每一页开独立上下文；一页的操作不会影响其他页。"""
        try:
            page_paths = await asyncio.to_thread(
                self._write_layout_pages, path, record.id, parent.plan
            )
        except Exception:
            logger.exception("图片切页预览失败，按当前版面打印: %s", record.display_name)
            parent.warnings.append("切页后的每页预览生成失败，已按当前版面保留。")
            return parent

        total = len(page_paths)
        if total == 0:
            parent.warnings.append("没有切出可整理的页面，已按当前版面保留。")
            return parent

        # 只有版面完全没变时，上一轮的页内计划才还能直接用；否则页面
        # 内容的坐标已经变了，旧计划只能算过期上下文，不能交给子 Agent。
        same_layout = previous is not None and previous.plan == parent.plan

        pages: list[PageAIResult] = []
        self._save_result(
            record.id,
            self._aggregate(parent, pages, activity="正在准备每一页"),
            notify=True,
        )

        for index, page_path in enumerate(page_paths, start=1):
            pages.append(
                PageAIResult(
                    index=index,
                    plan=EditPlan(),
                    status="optimizing",
                )
            )
            self._save_result(
                record.id,
                self._aggregate(
                    parent,
                    pages,
                    activity=f"正在整理第 {index}/{total} 页",
                ),
                notify=True,
            )

            previous_page_plan = None
            if same_layout and previous is not None:
                for page in previous.pages:
                    if page.index == index and not page.plan.is_identity:
                        previous_page_plan = page.plan
                        break

            def on_draft(
                draft: ImageAIResult,
                *,
                page_index: int = index,
            ) -> None:
                pages[page_index - 1] = PageAIResult.from_agent_result(
                    draft, index=page_index
                )
                self._save_result(
                    record.id,
                    self._aggregate(
                        parent,
                        pages,
                        activity=(
                            f"正在整理第 {page_index}/{total} 页："
                            f"{draft.activity or '看整理效果'}"
                        ),
                    ),
                    notify=True,
                )

            def on_activity(
                _status: str,
                activity: str,
                *,
                page_index: int = index,
            ) -> None:
                self._save_result(
                    record.id,
                    self._aggregate(
                        parent,
                        pages,
                        activity=(
                            f"正在整理第 {page_index}/{total} 页：{activity}"
                        ),
                    ),
                    notify=True,
                )

            try:
                page_agent = self._new_agent()
                result = await page_agent.review(
                    page_path,
                    f"{record.display_name} · 第{index}/{total}页",
                    on_draft=on_draft,
                    on_activity=on_activity,
                    initial_plan=previous_page_plan,
                    source_padding=parent.plan.page_overscan,
                    mode="page",
                    page_index=index,
                    page_count=total,
                )
                pages[index - 1] = PageAIResult.from_agent_result(
                    result, index=index
                )
            except ImageEditAgentError as exc:
                logger.warning(
                    "图片第 %d/%d 页整理失败: %s / %s",
                    index,
                    total,
                    record.display_name,
                    exc,
                )
                pages[index - 1] = PageAIResult(
                    index=index,
                    plan=EditPlan(),
                    status="failed",
                    summary="这一页整理未完成",
                    warnings=[str(exc)],
                    error=str(exc)[:300],
                )
            except Exception:
                logger.exception(
                    "图片第 %d/%d 页整理异常: %s",
                    index,
                    total,
                    record.display_name,
                )
                # 内部错误的具体异常只进日志；给家人的提示保持可读。
                message = "这一页整理出现内部错误，已保留切页原样。请重试。"
                pages[index - 1] = PageAIResult(
                    index=index,
                    plan=EditPlan(),
                    status="failed",
                    summary="这一页整理未完成",
                    warnings=[message],
                    error=message,
                )

            self._save_result(
                record.id,
                self._aggregate(
                    parent,
                    pages,
                    activity=f"第 {index}/{total} 页完成",
                ),
                notify=True,
            )

        return self._aggregate(parent, pages, final=True)

    def _aggregate(
        self,
        parent: ImageAIResult,
        pages: list[PageAIResult],
        *,
        activity: str = "",
        final: bool = False,
    ) -> ImageAIResult:
        result = replace(parent)
        result.pages = list(pages)
        result.summary = self._combined_summary(parent, pages)
        result.warnings = self._combined_warnings(parent, pages)
        result.steps = parent.steps + sum(page.steps for page in pages)
        result.elapsed_ms = parent.elapsed_ms + sum(
            page.elapsed_ms for page in pages
        )
        result.attention = bool(
            parent.attention
            or any(page.attention for page in pages)
            or any(page.status == "failed" for page in pages)
        )
        result.reviewed_at = ImageAIResult.new().reviewed_at
        if final:
            failed = any(page.status != "ready" for page in pages)
            missing = len(pages) < int(parent.plan.page_count)
            result.status = "failed" if failed or missing else "ready"
            result.activity = ""
            errors = [
                page.error
                for page in pages
                if page.status == "failed" and page.error
            ]
            if result.status == "failed":
                result.error = (
                    errors[0]
                    if errors
                    else "有页面没有完成整理，已保留当前效果。"
                )
                result.summary = "部分页面整理未完成；" + result.summary
            else:
                result.error = None
        else:
            result.status = "optimizing"
            result.activity = activity[:80]
            result.error = None
        return result

    @staticmethod
    def _combined_summary(
        parent: ImageAIResult, pages: list[PageAIResult]
    ) -> str:
        parts: list[str] = [parent.summary] if parent.summary else []
        for page in sorted(pages, key=lambda item: item.index):
            if page.summary:
                parts.append(f"第{page.index}页：{page.summary}")
        return "；".join(parts)

    @staticmethod
    def _combined_warnings(
        parent: ImageAIResult, pages: list[PageAIResult]
    ) -> list[str]:
        warnings = list(parent.warnings)
        for page in sorted(pages, key=lambda item: item.index):
            for warning in page.warnings:
                item = f"第{page.index}页：{warning}"
                if item not in warnings:
                    warnings.append(item)
            if page.status == "failed" and page.error:
                item = f"第{page.index}页整理未完成：{page.error}"
                if item not in warnings:
                    warnings.append(item)
        return warnings[:10]

    def _activity_reporter(self, file_id: str) -> Callable[[str, str], None]:
        """把 Agent 的进度写进 image_ai 并通知前端；终态后不再接受进度。"""

        def report(status: str, activity: str) -> None:
            latest = self.files.get(file_id)
            if latest is None or latest.kind is not FileKind.IMAGE:
                return
            if latest.status in _SKIPPED_FILE_STATUSES:
                return
            current = self.result_for(latest)
            if current is None:
                current = ImageAIResult.new(status, activity)
            if current.status not in PENDING_STATUSES:
                # 已经出结果（或被失败标记）后，迟到的进度不能把卡片改回“整理中”。
                return
            # 整理阶段比识别阶段更靠后，避免 classify 进度把状态降级。
            if current.status == "optimizing" and status == "reviewing":
                status = "optimizing"
            if current.status == status and current.activity == activity:
                return
            current.status = status
            current.activity = activity[:80]
            self._save_result(file_id, current, notify=True)

        return report

    def _should_retry(self, result: ImageAIResult) -> bool:
        if not self.settings.image.ai_retry_incomplete:
            return False
        if result.status != "failed" or not result.error:
            return False
        return any(marker in result.error for marker in _RETRYABLE_ERROR_MARKERS)

    def _save_failed(self, file_id: str, message: str) -> None:
        result = ImageAIResult.new("failed")
        result.error = message
        result.summary = "AI 整理失败，按原图打印"
        result.warnings = [message]
        self._save_result(file_id, result, notify=True)

    def _save_result(
        self, file_id: str, result: ImageAIResult, *, notify: bool = False
    ) -> None:
        record = self.files.get(file_id)
        if record is None:
            return
        # 终态/失败后清除进度，卡片不再显示“正在…”。
        if result.status not in PENDING_STATUSES:
            result.activity = ""
        self.files.patch_meta(file_id, image_ai=result.to_dict())
        page_count = 1
        if result.verdict == "printable" or result.status == "optimizing" and result.plan is not None:
            page_count = result.plan.page_count
        if record.page_count != page_count:
            self.files.set_status(record.id, record.status, page_count=page_count)
        if notify:
            self._notify(file_id)

    def _notify(self, file_id: str) -> None:
        if self.on_updated is None:
            return
        try:
            self.on_updated(file_id)
        except Exception:
            logger.exception("图片 AI 状态通知失败: %s", file_id)

    # ------------------------------------------------------------ 启动扫描

    def _scan_unfinished(self) -> list[str]:
        # 只回填最近 50 张，避免升级后一次性把旧图片全部重跑、堵住新作业。
        # 包含 hidden 记录：如果上次在 optimizing 时退出，要能恢复，否则会一直
        # 被打印前的 pending 检查挡住。
        records = self.files.list_recent(
            limit=50,
            statuses=[FileStatus.DISCOVERED, FileStatus.PROCESSING, FileStatus.READY],
            include_hidden_images=True,
        )
        found: list[str] = []
        for record in records:
            if record.kind is not FileKind.IMAGE:
                continue
            result = self.result_for(record)
            if result is None or result.status in {
                "queued",
                "reviewing",
                "optimizing",
            }:
                found.append(record.id)
        return found
