from __future__ import annotations

from datetime import timedelta

from app.agent.schemas import AgentAction, Intent
from app.agent.service import AgentService
from app.printing.base import (
    PrinterCapabilities,
    PrinterStatus,
    PrintOptions,
)
from app.storage.models import FileKind, FileRecord, FileStatus
from app.utils.time import utcnow


class FakeFiles:
    def __init__(self, files: list[FileRecord]) -> None:
        self._files = files

    def list_recent(self, limit: int = 50) -> list[FileRecord]:
        return self._files[:limit]

    def get(self, file_id: str) -> FileRecord | None:
        return next((file for file in self._files if file.id == file_id), None)


class FakePrinter:
    def status(self) -> PrinterStatus:
        return PrinterStatus(
            backend="mock",
            printer_name="模拟打印机",
            state="online",
            message="模拟打印机在线",
            queue_jobs=0,
        )

    def capabilities(self) -> PrinterCapabilities:
        return PrinterCapabilities(
            backend="mock",
            printer_name="模拟打印机",
            online=True,
            supports_color=False,
            supports_duplex=False,
            papers=["A4"],
            source="mock",
        )

    def default_options(self) -> PrintOptions:
        return PrintOptions()


def make_file(file_id: str, name: str, *, seconds_ago: int = 0, pages: int = 2) -> FileRecord:
    now = utcnow() - timedelta(seconds=seconds_ago)
    return FileRecord(
        id=file_id,
        source_path=f"C:/fake/{file_id}.pdf",
        workspace_path=None,
        sha256=file_id * 8,
        display_name=name,
        kind=FileKind.PDF,
        size_bytes=1024,
        page_count=pages,
        status=FileStatus.READY,
        discovered_at=now,
        updated_at=now,
    )


def build_service(settings, files: list[FileRecord]) -> AgentService:
    return AgentService(settings, files=FakeFiles(files), printer=FakePrinter())


async def test_list_and_confirm_flow(settings, monkeypatch) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    files = [make_file("a" * 32, "数学作业.pdf"), make_file("b" * 32, "语文作业.pdf", seconds_ago=300)]
    service = build_service(settings, files)

    listing = await service.handle("有什么文件", "s1")
    assert listing.action is AgentAction.SHOW_FILES
    assert "数学作业.pdf" in listing.message

    confirmation = await service.handle("打印", "s1")
    assert confirmation.action is AgentAction.SHOW_CONFIRM
    assert confirmation.requires_confirmation
    assert confirmation.confirmation_token
    assert confirmation.file_ids == ["a" * 32]
    assert "A4" in confirmation.message

    submitted = await service.handle("确认", "s1")
    assert submitted.action is AgentAction.SUBMIT_PRINT
    assert submitted.intent is Intent.CONFIRM
    assert submitted.confirmation_token == confirmation.confirmation_token


async def test_ambiguous_name_asks(settings, monkeypatch) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    files = [
        make_file("a" * 32, "数学作业一.pdf"),
        make_file("b" * 32, "数学作业二.pdf", seconds_ago=10),
    ]
    service = build_service(settings, files)
    reply = await service.handle("打印数学作业", "s2")
    assert reply.action is AgentAction.SHOW_FILES
    assert "找到 2 个" in reply.message
    assert reply.confirmation_token is None


async def test_unsupported_color_falls_back(settings, monkeypatch) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    service = build_service(settings, [make_file("a" * 32, "作业.pdf")])
    reply = await service.handle("打印彩色", "s3")
    assert reply.action is AgentAction.SHOW_CONFIRM
    assert reply.options is not None
    assert reply.options.color.value == "mono"
    assert "不支持彩色" in reply.message
