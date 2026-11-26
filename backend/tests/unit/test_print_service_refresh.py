from __future__ import annotations

from app.printing.base import (
    BackendJobState,
    PrinterCapabilities,
    PrinterStatus,
    PrintJobState,
    PrintOptions,
)
from app.printing.service import PrintService
from app.storage.db import Database
from app.storage.models import PrintJobRecord, PrintJobStatus
from app.storage.repository import FileRepository, PrintJobRepository
from app.utils.time import utcnow


class FakeBackend:
    """只返回固定队列状态的打印后端，用于测试任务状态推进。"""

    name = "fake"
    printer_name = "假打印机"

    def __init__(self, state: BackendJobState, message: str = "") -> None:
        self.state = state
        self.message = message

    def capabilities(self) -> PrinterCapabilities:
        return PrinterCapabilities(backend=self.name)

    def status(self) -> PrinterStatus:
        return PrinterStatus(backend=self.name)

    def submit(self, pdf_path, options: PrintOptions, job_id: str) -> PrintJobState:
        return PrintJobState(job_id=job_id, state=self.state, message=self.message)

    def cancel(self, job_id: str) -> bool:
        return False

    def job_state(self, job_id: str) -> PrintJobState:
        return PrintJobState(job_id=job_id, state=self.state, message=self.message)


def _service(settings, backend: FakeBackend) -> PrintService:
    db = Database(settings.db_path)
    db.connect()
    db.initialize()
    return PrintService(settings, backend, PrintJobRepository(db), FileRepository(db))


def _insert_submitted(service: PrintService) -> None:
    service.jobs.insert(
        PrintJobRecord(
            id="job-1",
            file_ids=[],
            backend="fake",
            options={},
            status=PrintJobStatus.SUBMITTED,
            created_at=utcnow(),
            submitted_at=utcnow(),
        )
    )


async def test_refresh_marks_completed_without_error(settings) -> None:
    service = _service(
        settings, FakeBackend(BackendJobState.COMPLETED, "打印队列已清空，请到打印机旁确认纸张。")
    )
    _insert_submitted(service)

    record = await service.refresh("job-1")

    assert record is not None
    assert record.status is PrintJobStatus.COMPLETED
    assert record.error is None
    assert record.completed_at is not None


async def test_refresh_unknown_keeps_submitted(settings) -> None:
    service = _service(settings, FakeBackend(BackendJobState.UNKNOWN, "读不到队列"))
    _insert_submitted(service)

    record = await service.refresh("job-1")

    assert record is not None
    assert record.status is PrintJobStatus.SUBMITTED


async def test_refresh_failed_records_error(settings) -> None:
    service = _service(settings, FakeBackend(BackendJobState.FAILED, "打印机卡纸了"))
    _insert_submitted(service)

    record = await service.refresh("job-1")

    assert record is not None
    assert record.status is PrintJobStatus.FAILED
    assert record.error == "打印机卡纸了"


async def test_refresh_active_only_reports_status_changes(settings) -> None:
    service = _service(settings, FakeBackend(BackendJobState.COMPLETED, "完成"))
    _insert_submitted(service)

    changed = await service.refresh_active()

    assert [record.id for record in changed] == ["job-1"]
    assert changed[0].status is PrintJobStatus.COMPLETED

    # 任务已完成，下一轮不再属于活动任务。
    assert await service.refresh_active() == []


async def test_refresh_active_skips_jobs_from_other_backends(settings) -> None:
    service = _service(settings, FakeBackend(BackendJobState.COMPLETED, "完成"))
    service.jobs.insert(
        PrintJobRecord(
            id="job-mock",
            file_ids=[],
            backend="mock",
            options={},
            status=PrintJobStatus.SUBMITTED,
            created_at=utcnow(),
            submitted_at=utcnow(),
        )
    )

    assert await service.refresh_active() == []
    record = service.jobs.get("job-mock")
    assert record is not None and record.status is PrintJobStatus.SUBMITTED
