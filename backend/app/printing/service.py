"""打印任务编排：串行提交、幂等、状态落库。"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import timedelta
from pathlib import Path

from app.config import Settings
from app.printing.base import (
    BackendJobState,
    PrinterBackend,
    PrinterCapabilities,
    PrinterError,
    PrinterStatus,
    PrintJobState,
    PrintOptions,
)
from app.printing.mock import MockPrinter
from app.printing.windows import WindowsPrinter
from app.storage.models import PrintJobRecord, PrintJobStatus
from app.storage.repository import FileRepository, PrintJobRepository
from app.utils.time import utcnow

logger = logging.getLogger(__name__)


def create_printer_backend(settings: Settings) -> PrinterBackend:
    if settings.print.backend == "windows":
        return WindowsPrinter(settings)
    return MockPrinter(settings)


_STATE_TO_STATUS = {
    BackendJobState.SUBMITTED: PrintJobStatus.SUBMITTED,
    BackendJobState.PRINTING: PrintJobStatus.SUBMITTED,
    BackendJobState.COMPLETED: PrintJobStatus.COMPLETED,
    BackendJobState.FAILED: PrintJobStatus.FAILED,
    BackendJobState.CANCELLED: PrintJobStatus.CANCELLED,
    BackendJobState.UNKNOWN: PrintJobStatus.UNKNOWN,
}


class PrintService:
    def __init__(
        self,
        settings: Settings,
        backend: PrinterBackend,
        jobs: PrintJobRepository,
        files: FileRepository,
    ) -> None:
        self.settings = settings
        self.backend = backend
        self.jobs = jobs
        self.files = files
        self._submit_lock = asyncio.Lock()

    def default_options(self) -> PrintOptions:
        defaults = self.settings.print.defaults
        return PrintOptions(
            paper=defaults.paper,
            color=defaults.color,
            duplex=defaults.duplex,
            copies=defaults.copies,
            fit=defaults.fit,
        )

    def capabilities(self) -> PrinterCapabilities:
        return self.backend.capabilities()

    def status(self) -> PrinterStatus:
        return self.backend.status()

    def list_jobs(self, limit: int = 50) -> list[PrintJobRecord]:
        return self.jobs.list_recent(limit)

    def find_by_idempotency_key(self, key: str) -> PrintJobRecord | None:
        return self.jobs.get_by_idempotency_key(key)

    def get_job(self, job_id: str) -> PrintJobRecord | None:
        return self.jobs.get(job_id)

    async def submit(
        self,
        pdf_path: Path,
        file_ids: list[str],
        options: PrintOptions,
        *,
        idempotency_key: str | None = None,
    ) -> PrintJobRecord:
        if idempotency_key:
            existing = self.jobs.get_by_idempotency_key(idempotency_key)
            if existing is not None:
                logger.info("打印任务幂等命中: %s", existing.id)
                return existing

        job_id = uuid.uuid4().hex
        # 自动探测打印机要启动 PowerShell，放到线程里避免卡住事件循环。
        printer_name = await asyncio.to_thread(lambda: self.backend.printer_name)
        record = PrintJobRecord(
            id=job_id,
            file_ids=file_ids,
            backend=self.backend.name,
            printer_name=printer_name,
            options=options.model_dump(mode="json"),
            status=PrintJobStatus.CREATED,
            idempotency_key=idempotency_key,
            created_at=utcnow(),
        )
        self.jobs.insert(record)

        async with self._submit_lock:
            try:
                state: PrintJobState = await asyncio.to_thread(
                    self.backend.submit, pdf_path, options, job_id
                )
            except PrinterError as exc:
                logger.warning("打印失败 %s: %s", job_id, exc)
                self.jobs.update_status(
                    job_id, PrintJobStatus.FAILED, error=str(exc), attempts=1
                )
                return self.jobs.get(job_id) or record
            except Exception:
                logger.exception("打印后端异常 %s", job_id)
                self.jobs.update_status(
                    job_id,
                    PrintJobStatus.FAILED,
                    error="打印程序出现异常，请检查电脑和打印机后重试。",
                    attempts=1,
                )
                return self.jobs.get(job_id) or record

            status = _STATE_TO_STATUS.get(state.state, PrintJobStatus.UNKNOWN)
            submitted_at = utcnow() if status is PrintJobStatus.SUBMITTED else None
            completed_at = (
                utcnow()
                if status in {PrintJobStatus.COMPLETED, PrintJobStatus.FAILED, PrintJobStatus.CANCELLED}
                else None
            )
            self.jobs.update_status(
                job_id,
                status,
                error=state.message if status is PrintJobStatus.FAILED else None,
                submitted_at=submitted_at,
                completed_at=completed_at,
                attempts=1,
            )
            if status is PrintJobStatus.SUBMITTED:
                self.files.mark_printed(file_ids)

        return self.jobs.get(job_id) or record

    async def refresh(self, job_id: str) -> PrintJobRecord | None:
        record = self.jobs.get(job_id)
        if record is None:
            return None
        state = await asyncio.to_thread(self.backend.job_state, job_id)
        status = _STATE_TO_STATUS.get(state.state, PrintJobStatus.UNKNOWN)
        if status is PrintJobStatus.UNKNOWN:
            # 读不到队列时保留“已发送”，不要用一次查询失败覆盖真实状态。
            return record
        completed_at = (
            utcnow()
            if status in {PrintJobStatus.COMPLETED, PrintJobStatus.FAILED, PrintJobStatus.CANCELLED}
            else record.completed_at
        )
        # 只有失败才把提示写进 error；完成文案不应出现在错误位置。
        error = state.message if status is PrintJobStatus.FAILED else None
        self.jobs.update_status(job_id, status, error=error, completed_at=completed_at)
        return self.jobs.get(job_id)

    async def refresh_active(
        self, max_age: timedelta = timedelta(minutes=30)
    ) -> list[PrintJobRecord]:
        """刷新所有在队列中的任务；没有活动任务时不碰打印机。

        超过 ``max_age`` 的历史任务不再轮询，避免打印机长期不可用时
        每隔几秒重复查询 PowerShell。
        """
        now = utcnow()
        changed: list[PrintJobRecord] = []
        for job in self.jobs.list_by_status(PrintJobStatus.SUBMITTED):
            # 切换后端（如 mock → windows）后，旧任务不能拿当前队列推断状态。
            if job.backend != self.backend.name:
                continue
            if job.submitted_at is not None and now - job.submitted_at > max_age:
                continue
            try:
                record = await self.refresh(job.id)
            except Exception:
                logger.exception("刷新打印任务 %s 状态失败", job.id)
                continue
            if record is not None and record.status is not job.status:
                changed.append(record)
        return changed

    async def cancel(self, job_id: str) -> PrintJobRecord | None:
        record = self.jobs.get(job_id)
        if record is None:
            return None
        cancelled = await asyncio.to_thread(self.backend.cancel, job_id)
        if cancelled:
            self.jobs.update_status(job_id, PrintJobStatus.CANCELLED, completed_at=utcnow())
        else:
            self.jobs.update_status(
                job_id,
                record.status,
                error="无法取消：任务可能已发送到打印机，请到打印机旁处理。",
            )
        return self.jobs.get(job_id)
