"""持久化模型（与页面 DTO 分离，避免把微信绝对路径泄露给前端）。"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class FileKind(StrEnum):
    PDF = "pdf"
    WORD = "word"
    IMAGE = "image"
    OTHER = "other"


class FileStatus(StrEnum):
    DISCOVERED = "discovered"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"
    IGNORED = "ignored"
    DELETED = "deleted"


class PrintJobStatus(StrEnum):
    CREATED = "created"
    SUBMITTED = "submitted"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    FAILED = "failed"
    UNKNOWN = "unknown"


class FileRecord(BaseModel):
    id: str
    source_path: str
    workspace_path: str | None = None
    sha256: str
    display_name: str
    kind: FileKind
    size_bytes: int
    page_count: int | None = None
    status: FileStatus = FileStatus.DISCOVERED
    error: str | None = None
    discovered_at: datetime
    updated_at: datetime
    last_printed_at: datetime | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class PrintJobRecord(BaseModel):
    id: str
    file_ids: list[str]
    backend: str
    printer_name: str = ""
    options: dict[str, Any] = Field(default_factory=dict)
    status: PrintJobStatus = PrintJobStatus.CREATED
    error: str | None = None
    idempotency_key: str | None = None
    created_at: datetime
    submitted_at: datetime | None = None
    completed_at: datetime | None = None
    attempts: int = 0


class ChatMessageRecord(BaseModel):
    id: str
    session_id: str
    role: str
    content: str
    created_at: datetime
    meta: dict[str, Any] = Field(default_factory=dict)


class PreferenceRecord(BaseModel):
    actor: str
    key: str
    value: Any
    updated_at: datetime
