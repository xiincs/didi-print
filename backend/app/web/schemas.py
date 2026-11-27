"""HTTP DTO。刻意不包含微信绝对路径等敏感字段。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.content.models import CustomDocument, PoemOptions, PoemSearchHit
from app.imagepipe.adjust import ImageAdjustment, normalize_corners
from app.imagepipe.edit_plan import (
    ImageAIResult,
    ai_revision,
    resolve_effective_plan,
)
from app.printing.base import PrinterCapabilities, PrinterStatus, PrintOptions
from app.storage.models import ChatMessageRecord, FileRecord, PrintJobRecord


class ImageSummaryOut(BaseModel):
    analyzed: bool = True
    needs_attention: bool = False
    issue_count: int = 0
    confirm_count: int = 0
    page_count: int | None = None
    mode: Literal["auto", "original"] = "auto"
    summary: str = ""
    revision: str = ""
    # 图片 AI 分类/整理状态；前端据此显示“识别中/无需优化/非学习内容”等。
    ai_status: str = "queued"
    # 后台 Agent 正在做什么（“正在裁掉纸边外的背景…”），处理完成后为空。
    activity: str = ""
    verdict: str | None = None
    reason: str = ""
    warnings: list[str] = Field(default_factory=list)
    hidden: bool = False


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
    # 图片 AI 摘要；文档为 None。
    image: ImageSummaryOut | None = None

    @classmethod
    def from_record(
        cls, record: FileRecord, *, review_enabled: bool = True
    ) -> FileOut:
        session = record.meta.get("wechat_session")
        adjustment = ImageAdjustment.from_meta(record.meta)
        ai = ImageAIResult.from_meta(record.meta)
        image: ImageSummaryOut | None = None
        if record.kind.value == "image":
            effective = resolve_effective_plan(record.meta)
            status = ai.status if ai is not None else (
                "queued" if review_enabled else "skipped"
            )
            verdict = ai.verdict if ai is not None else None
            warnings = list(ai.warnings) if ai is not None else []
            if adjustment.mode == "original":
                summary = "按原图打印"
            elif effective.manual_override:
                summary = " · ".join(effective.actions)
            elif ai is None:
                summary = "AI 识别中" if review_enabled else "AI 识别未启用，按原图打印"
            elif status in {"queued", "reviewing", "optimizing"}:
                if ai.activity:
                    summary = ai.activity
                elif status == "queued":
                    summary = "排队等待整理"
                elif status == "optimizing":
                    summary = "AI 整理中"
                else:
                    summary = "AI 识别中"
            elif verdict == "other":
                summary = "非学习内容"
            elif verdict == "clean":
                summary = "白底黑字数字图，无需优化"
            elif verdict == "unreadable":
                summary = "建议重拍"
            elif verdict == "uncertain":
                summary = "请预览确认"
            elif status == "failed":
                summary = ai.summary or (
                    "AI 识别失败，按原图打印"
                    if ai.plan.is_identity
                    else "AI 整理未完成，按当前效果打印"
                )
            else:
                summary = ai.summary or " · ".join(effective.actions)
            needs_attention = bool(ai and ai.needs_attention)
            confirm_count = sum(
                1
                for warning in warnings
                if any(word in warning for word in ("重拍", "模糊", "太暗", "切"))
            )
            if verdict in {"unreadable", "uncertain"}:
                confirm_count = max(1, confirm_count)
            image = ImageSummaryOut(
                analyzed=bool(ai is not None and verdict is not None),
                needs_attention=needs_attention,
                issue_count=len(warnings),
                confirm_count=confirm_count,
                page_count=effective.page_count,
                mode="original" if adjustment.mode == "original" else "auto",
                summary=summary,
                revision=ai_revision(record.sha256, record.meta),
                ai_status=status,
                activity=ai.activity if ai is not None else "",
                verdict=verdict,
                reason=ai.reason if ai is not None else "",
                warnings=warnings,
                hidden=bool(ai is not None and ai.hidden),
            )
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
            image=image,
        )


class ImageIssueOut(BaseModel):
    code: str
    severity: Literal["notice", "confirm"] = "notice"
    message: str


class ImageReportOut(BaseModel):
    file_id: str
    analyzed: bool = False
    doc_type: str = "photo"
    width: int = 0
    height: int = 0
    blur_score: float | None = None
    brightness: float = 0
    page_count: int = 1
    mode: Literal["auto", "original"] = "auto"
    rotation: int = 0
    crop: bool = False
    split: bool = False
    # 没有检测到中缝时，宽横图仍允许手动拆成两页。
    split_available: bool = False
    # 用户手动四角（归一化，TL/TR/BR/BL）与 Agent 裁剪四角，供前端编辑器使用。
    corners: list[list[float]] | None = None
    detected_corners: list[list[float]] | None = None
    revision: str = ""
    actions: list[str] = Field(default_factory=list)
    issues: list[ImageIssueOut] = Field(default_factory=list)
    needs_attention: bool = False
    suggested: dict[str, Any] = Field(default_factory=dict)
    # Agent 分类与整理状态。
    ai_status: str = "queued"
    # 当前这一步在做什么；完成后为空。
    activity: str = ""
    verdict: str | None = None
    reason: str = ""
    summary: str = ""
    warnings: list[str] = Field(default_factory=list)
    ai_pending: bool = False
    hidden: bool = False


class ImageAdjustmentIn(BaseModel):
    mode: Literal["auto", "original"] | None = None
    rotation: Literal[0, 90, 180, 270] | None = None
    crop: Literal["auto", "none"] | None = None
    split: Literal["auto", "always", "never"] | None = None
    # 传空数组表示清除手动四角，恢复自动检测。
    corners: list[list[float]] | None = None

    @field_validator("corners")
    @classmethod
    def _validate_corners(
        cls, value: list[list[float]] | None
    ) -> list[list[float]] | None:
        if value is None or value == []:
            return value
        normalized = normalize_corners(value)
        if normalized is None:
            raise ValueError("四角必须是四个不交叉、面积有效的点")
        return normalized


class FileListOut(BaseModel):
    files: list[FileOut] = Field(default_factory=list)
    hidden_image_count: int = 0


class FilePagesOut(BaseModel):
    page_count: int
    kind: str


class WechatDetectionOut(BaseModel):
    available: bool
    roots: list[str] = Field(default_factory=list)
    account_count: int = 0
    notes: list[str] = Field(default_factory=list)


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
    # 图片还在 AI 整理时，用户选择“直接打印当前效果”后置 true。
    allow_pending: bool = False


class PrintDirectRequest(BaseModel):
    """首页“开始打印”：不做二次确认，直接提交。"""

    file_ids: list[str] = Field(min_length=1, max_length=20)
    options: PrintOptions = Field(default_factory=PrintOptions)
    idempotency_key: str | None = None
    allow_pending: bool = False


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
    # 通过聊天触发“获取文件传输助手内容”时，返回本次读取的原文。
    wechat_text: str | None = None
    wechat_char_count: int | None = None


class WechatTextCaptureOut(BaseModel):
    text: str
    char_count: int
    document: CustomDocument
    render_id: str
    preview_url: str
    warnings: list[str] = Field(default_factory=list)


class CustomPromptIn(BaseModel):
    prompt: str = Field(default="", max_length=4000)


class CustomPromptOut(BaseModel):
    prompt: str = ""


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
