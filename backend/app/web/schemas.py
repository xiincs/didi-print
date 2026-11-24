"""HTTP DTO。刻意不包含微信绝对路径等敏感字段。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.content.models import CustomDocument, PoemOptions, PoemSearchHit
from app.printing.base import PrinterCapabilities, PrinterStatus, PrintOptions
from app.storage.models import ChatMessageRecord, FileRecord, PrintJobRecord


class FileOut(BaseModel):
    id: str
    name: str
    kind: str
    pages: int | None = None
    size_mb: float
    received_at: datetime
    status: str
    thumbnail_url: str
    # 微信图片的会话哈希（opaque），用于前端把同一会话的连续图片归组。
    group_key: str | None = None

    @classmethod
    def from_record(cls, record: FileRecord) -> FileOut:
        session = record.meta.get("wechat_session")
        return cls(
            id=record.id,
            name=record.display_name,
            kind=record.kind.value,
            pages=record.page_count,
            size_mb=round(record.size_bytes / (1024 * 1024), 1),
            received_at=record.discovered_at,
            status=record.status.value,
            thumbnail_url=f"/api/files/{record.id}/thumbnail",
            group_key=session if isinstance(session, str) and session else None,
        )


class FileListOut(BaseModel):
    files: list[FileOut] = Field(default_factory=list)


class FilePagesOut(BaseModel):
    page_count: int
    kind: str


class WechatSessionOut(BaseModel):
    key: str
    image_count: int
    latest_at: datetime | None = None
    latest_file_id: str | None = None
    accepted: bool = False


class WechatSessionsOut(BaseModel):
    accepted: list[str] = Field(default_factory=list)
    sessions: list[WechatSessionOut] = Field(default_factory=list)
    hidden_count: int = 0


class AcceptedSessionsIn(BaseModel):
    keys: list[str] = Field(default_factory=list, max_length=50)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str = Field(default="default", max_length=128)


class ChatHistoryItem(BaseModel):
    id: str
    role: str
    content: str
    created_at: datetime

    @classmethod
    def from_record(cls, record: ChatMessageRecord) -> ChatHistoryItem:
        return cls(
            id=record.id,
            role=record.role,
            content=record.content,
            created_at=record.created_at,
        )


class ChatHistoryOut(BaseModel):
    messages: list[ChatHistoryItem] = Field(default_factory=list)


class PrinterOut(BaseModel):
    status: PrinterStatus
    capabilities: PrinterCapabilities


class PrintSubmitRequest(BaseModel):
    session_id: str = "default"
    file_ids: list[str] = Field(min_length=1)
    options: PrintOptions
    confirmation_token: str = Field(min_length=8)
    idempotency_key: str | None = None


class PrintDirectRequest(BaseModel):
    """首页“开始打印”：不做二次确认，直接提交。"""

    file_ids: list[str] = Field(min_length=1, max_length=20)
    options: PrintOptions = Field(default_factory=PrintOptions)
    idempotency_key: str | None = None


class ContentSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=200)


class ContentSearchOut(BaseModel):
    query: str
    hits: list[PoemSearchHit] = Field(default_factory=list)
    notes: str = ""


class ContentRenderRequest(BaseModel):
    poem: PoemSearchHit
    options: PoemOptions = Field(default_factory=PoemOptions)


class ContentRenderOut(BaseModel):
    render_id: str
    title: str
    preview_url: str
    source_url: str
    source_name: str = ""
    warnings: list[str] = Field(default_factory=list)


class ContentPrintRequest(BaseModel):
    options: PrintOptions = Field(default_factory=PrintOptions)
    idempotency_key: str | None = None


class CustomRenderRequest(BaseModel):
    document: CustomDocument


class CustomChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    current_document: CustomDocument | None = None


class CustomChatOut(BaseModel):
    reply: str
    document: CustomDocument
    render_id: str
    preview_url: str
    warnings: list[str] = Field(default_factory=list)


class PrintJobOut(BaseModel):
    id: str
    file_ids: list[str]
    backend: str
    printer_name: str
    status: str
    error: str | None = None
    created_at: datetime
    submitted_at: datetime | None = None
    completed_at: datetime | None = None

    @classmethod
    def from_record(cls, record: PrintJobRecord) -> PrintJobOut:
        return cls(
            id=record.id,
            file_ids=record.file_ids,
            backend=record.backend,
            printer_name=record.printer_name,
            status=record.status.value,
            error=record.error,
            created_at=record.created_at,
            submitted_at=record.submitted_at,
            completed_at=record.completed_at,
        )
