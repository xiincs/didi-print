"""Agent 依赖注入：只暴露白名单能力，工具不能访问文件系统或 shell。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.agent.state import ConversationState
from app.content.models import Poem, PoemOptions, PoemSearchResult, RenderedDocument
from app.printing.base import (
    PrinterCapabilities,
    PrinterStatus,
    PrintOptions,
)
from app.storage.models import FileRecord


class FileCatalog(Protocol):
    def list_recent(self, limit: int = 50) -> list[FileRecord]: ...

    def get(self, file_id: str) -> FileRecord | None: ...


class PrinterGateway(Protocol):
    def status(self) -> PrinterStatus: ...

    def capabilities(self) -> PrinterCapabilities: ...

    def default_options(self) -> PrintOptions: ...


class ContentGateway(Protocol):
    async def search_poems(self, query: str) -> PoemSearchResult: ...

    def render_poem_pdf(
        self, poem: Poem, options: PoemOptions
    ) -> tuple[Path, RenderedDocument]: ...


class ImageReviewGateway(Protocol):
    def is_pending(self, record: FileRecord) -> bool: ...


@dataclass
class AgentDeps:
    files: FileCatalog
    printer: PrinterGateway
    state: ConversationState
    content: ContentGateway | None = None
    image_review: ImageReviewGateway | None = None
