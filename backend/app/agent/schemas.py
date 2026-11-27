"""Agent 输入/输出结构。LLM 与规则引擎共用同一套回复格式。"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from app.printing.base import PrintOptions
from app.storage.models import FileRecord


class Intent(StrEnum):
    LIST_FILES = "list_files"
    PRINT = "print"
    PREVIEW = "preview"
    CANCEL = "cancel"
    STATUS = "status"
    HELP = "help"
    CONTENT = "content"
    CONFIRM = "confirm"
    DENY = "deny"
    UNKNOWN = "unknown"


class AgentAction(StrEnum):
    NONE = "none"
    SHOW_FILES = "show_files"
    SHOW_PREVIEW = "show_preview"
    SHOW_CONFIRM = "show_confirm"
    SUBMIT_PRINT = "submit_print"
    CANCEL_PRINT = "cancel_print"
    SHOW_STATUS = "show_status"
    SHOW_HELP = "show_help"
    ASK_CLARIFY = "ask_clarify"
    CONTENT_SEARCH = "content_search"


class FileSummary(BaseModel):
    """给 Agent/前端看的文件信息，不含微信绝对路径。"""

    id: str
    name: str
    kind: str
    pages: int | None = None
    size_mb: float
    received_at: str
    status: str
    ai_status: str | None = None
    verdict: str | None = None

    @classmethod
    def from_record(cls, record: FileRecord) -> FileSummary:
        ai = record.meta.get("image_ai")
        ai_status = ai.get("status") if isinstance(ai, dict) else None
        verdict = ai.get("verdict") if isinstance(ai, dict) else None
        return cls(
            id=record.id,
            name=record.display_name,
            kind=record.kind.value,
            pages=record.page_count,
            size_mb=round(record.size_bytes / (1024 * 1024), 1),
            received_at=record.discovered_at.isoformat(),
            status=record.status.value,
            ai_status=ai_status,
            verdict=verdict,
        )


class AgentReply(BaseModel):
    """一次对话的结果；message 必须是可以直接念给家人听的中文。"""

    message: str = Field(description="给家人的简短中文回复，不使用技术术语。")
    intent: Intent = Field(default=Intent.UNKNOWN, description="识别到的用户意图。")
    action: AgentAction = Field(
        default=AgentAction.NONE,
        description="前端需要执行的界面动作；没有动作时用 none。",
    )
    file_ids: list[str] = Field(default_factory=list, description="本次涉及的文件 ID。")
    options: PrintOptions | None = Field(default=None, description="待确认的打印参数。")
    requires_confirmation: bool = Field(
        default=False, description="是否必须先让用户确认才能打印。"
    )
    confirmation_token: str | None = Field(
        default=None,
        description="服务端生成的确认令牌；模型不得自行编造，未确认时为空。",
    )
    data: dict[str, Any] = Field(default_factory=dict, description="附加展示数据。")
