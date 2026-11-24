"""会话状态机：IDLE → FILES_DETECTED → AWAIT_CONFIRM → PRINTING → DONE/ERROR。

确认令牌绑定文件与参数版本；任何变化都会使旧令牌失效，避免打印错版本。
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum

from app.printing.base import PrintOptions
from app.utils.time import utcnow

CONFIRM_TOKEN_TTL = timedelta(minutes=10)


class SessionStage(StrEnum):
    IDLE = "idle"
    FILES_DETECTED = "files_detected"
    AWAIT_CONFIRM = "await_confirm"
    PRINTING = "printing"
    DONE = "done"
    ERROR = "error"


@dataclass
class ConversationState:
    session_id: str
    stage: SessionStage = SessionStage.IDLE
    selected_file_ids: list[str] = field(default_factory=list)
    options: PrintOptions = field(default_factory=PrintOptions)
    confirmation_token: str | None = None
    confirmation_created_at: datetime | None = None
    version: int = 0
    updated_at: datetime = field(default_factory=utcnow)

    def _touch(self) -> None:
        self.version += 1
        self.updated_at = utcnow()

    def set_selection(self, file_ids: list[str]) -> None:
        self.selected_file_ids = list(file_ids)
        if self.stage in {SessionStage.IDLE, SessionStage.DONE, SessionStage.ERROR}:
            self.stage = SessionStage.FILES_DETECTED
        self._invalidate_token()
        self._touch()

    def set_options(self, options: PrintOptions) -> None:
        self.options = options
        self._invalidate_token()
        self._touch()

    def _invalidate_token(self) -> None:
        self.confirmation_token = None
        self.confirmation_created_at = None

    def propose_confirmation(self, file_ids: list[str], options: PrintOptions) -> str:
        self.selected_file_ids = list(file_ids)
        self.options = options
        self.stage = SessionStage.AWAIT_CONFIRM
        self.confirmation_token = uuid.uuid4().hex
        self.confirmation_created_at = utcnow()
        self._touch()
        return self.confirmation_token

    def token_valid(self, token: str | None) -> bool:
        if not token or token != self.confirmation_token:
            return False
        if self.confirmation_created_at is None:
            return False
        return utcnow() - self.confirmation_created_at <= CONFIRM_TOKEN_TTL

    def mark_submitted(self) -> None:
        self.stage = SessionStage.PRINTING
        self._invalidate_token()
        self._touch()

    def mark_done(self) -> None:
        self.stage = SessionStage.DONE
        self._invalidate_token()
        self._touch()

    def mark_error(self) -> None:
        self.stage = SessionStage.ERROR
        self._invalidate_token()
        self._touch()

    def reset(self) -> None:
        self.selected_file_ids = []
        self.options = PrintOptions()
        self.stage = SessionStage.IDLE
        self._invalidate_token()
        self._touch()


class SessionStore:
    def __init__(self) -> None:
        self._items: dict[str, ConversationState] = {}
        self._lock = threading.RLock()

    def get_or_create(self, session_id: str) -> ConversationState:
        with self._lock:
            state = self._items.get(session_id)
            if state is None:
                state = ConversationState(session_id=session_id)
                self._items[session_id] = state
            return state

    def get(self, session_id: str) -> ConversationState | None:
        with self._lock:
            return self._items.get(session_id)

    def prune(self, max_idle: timedelta = timedelta(hours=12)) -> int:
        cutoff = utcnow() - max_idle
        with self._lock:
            stale = [key for key, state in self._items.items() if state.updated_at < cutoff]
            for key in stale:
                self._items.pop(key, None)
        return len(stale)
