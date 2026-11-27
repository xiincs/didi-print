"""对话编排：确定性规则优先，复杂表达交给 PydanticAI，失败时回退规则。"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import timedelta

from app.agent.brain import build_agent
from app.agent.deps import AgentDeps, ContentGateway, FileCatalog, PrinterGateway
from app.agent.model import LlmUnavailable, build_deepseek_model
from app.agent.prompts import HELP_TEXT
from app.agent.rules import RuleEngine, RuleKind, RuleMatch
from app.agent.schemas import AgentAction, AgentReply, FileSummary, Intent
from app.agent.state import ConversationState, SessionStage, SessionStore
from app.config import Settings
from app.printing.base import ColorMode, DuplexMode, Orientation, PrintOptions
from app.storage.models import FileRecord, FileStatus

logger = logging.getLogger(__name__)

_TERMINAL_STATUSES = {FileStatus.FAILED, FileStatus.IGNORED, FileStatus.DELETED}
_CAPABILITIES_TTL = 60.0


@dataclass
class _Resolution:
    files: list[FileRecord] = field(default_factory=list)
    candidates: list[FileRecord] = field(default_factory=list)
    message: str = ""


def _format_file_line(index: int, record: FileRecord) -> str:
    pages = f"{record.page_count} 页" if record.page_count else "页数待确认"
    size_mb = round(record.size_bytes / (1024 * 1024), 1)
    when = record.discovered_at.astimezone().strftime("%H:%M")
    return f"{index}. {record.display_name}（{pages}，{size_mb} MB，{when}）"


def _format_names(files: list[FileRecord]) -> str:
    names = [record.display_name for record in files]
    if not names:
        return "（无）"
    if len(names) <= 2:
        return "、".join(names)
    return f"{names[0]} 等 {len(names)} 个文件"


class AgentService:
    def __init__(
        self,
        settings: Settings,
        *,
        files: FileCatalog | None = None,
        printer: PrinterGateway | None = None,
        content: ContentGateway | None = None,
        image_review: object | None = None,
    ) -> None:
        self.settings = settings
        self.agent_settings = settings.agent
        self.files = files
        self.printer = printer
        self.content = content
        self.image_review = image_review
        self.rules = RuleEngine()
        self.sessions = SessionStore()
        self._agent = None
        self._history: dict[str, list] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._caps_cache: tuple[float, object] | None = None

    # ---------- 对外状态 ----------

    @property
    def api_key_present(self) -> bool:
        return bool(os.getenv(self.agent_settings.api_key_env, "").strip())

    @property
    def llm_ready(self) -> bool:
        return (
            self.agent_settings.enabled
            and self.api_key_present
            and self.files is not None
            and self.printer is not None
        )

    def state_for(self, session_id: str) -> ConversationState:
        return self.sessions.get_or_create(session_id)

    # ---------- 主流程 ----------

    async def handle(self, message: str, session_id: str = "default") -> AgentReply:
        lock = self._locks.setdefault(session_id, asyncio.Lock())
        async with lock:
            state = self.sessions.get_or_create(session_id)
            try:
                reply = await self._handle_locked(message, state)
            except Exception:
                logger.exception("对话处理失败 session=%s", session_id)
                reply = AgentReply(
                    message="我刚才没处理成功，请再试一次；文件不会丢失。",
                    intent=Intent.UNKNOWN,
                    action=AgentAction.ASK_CLARIFY,
                )
            logger.info(
                "chat session=%s intent=%s action=%s",
                session_id,
                reply.intent.value,
                reply.action.value,
            )
            return reply

    async def _handle_locked(self, message: str, state: ConversationState) -> AgentReply:
        match = self.rules.match(message, state)

        if match.kind is RuleKind.CONFIRM:
            if state.stage is SessionStage.AWAIT_CONFIRM and state.token_valid(
                state.confirmation_token
            ):
                return AgentReply(
                    message="好的，正在把文件发送到打印机，请稍等。",
                    intent=Intent.CONFIRM,
                    action=AgentAction.SUBMIT_PRINT,
                    file_ids=list(state.selected_file_ids),
                    options=state.options,
                    confirmation_token=state.confirmation_token,
                )
            return AgentReply(
                message="这次确认已经过期了。请重新说“打印”，我会再确认一次。",
                intent=Intent.CONFIRM,
                action=AgentAction.ASK_CLARIFY,
            )

        if match.kind is RuleKind.DENY:
            state.reset()
            return AgentReply(
                message="好，这次不打了。需要时再跟我说。",
                intent=Intent.DENY,
                action=AgentAction.NONE,
            )

        if match.kind is RuleKind.CANCEL:
            state.reset()
            return AgentReply(
                message="已取消这次待确认的打印，文件还在。",
                intent=Intent.CANCEL,
                action=AgentAction.CANCEL_PRINT,
            )

        if match.kind is RuleKind.HELP:
            return AgentReply(
                message=HELP_TEXT, intent=Intent.HELP, action=AgentAction.SHOW_HELP
            )

        if match.kind is RuleKind.STATUS:
            return self._status_reply()

        if match.kind is RuleKind.LIST:
            return self._list_reply()

        if match.kind is RuleKind.PREVIEW:
            return self._preview_reply(match, state)

        if match.kind is RuleKind.CONTENT:
            # 个性化内容统一走“定制打印”页，首页只负责文件打印。
            return AgentReply(
                message=(
                    "古诗注音等个性化打印已经移到左侧“定制打印”页面。"
                    "在那里可以先搜索原文、调整拼音和字号，预览满意后再打印。"
                ),
                intent=Intent.CONTENT,
                action=AgentAction.CONTENT_SEARCH,
                data={"query": match.raw, "path": "/content"},
            )

        if match.kind is RuleKind.PRINT:
            return self._print_reply(match, state)

        if self.llm_ready:
            return await self._run_llm(message, state)

        if state.stage is SessionStage.AWAIT_CONFIRM:
            return AgentReply(
                message="要现在打印吗？说“确认”或“取消”。",
                intent=Intent.UNKNOWN,
                action=AgentAction.ASK_CLARIFY,
            )
        return AgentReply(
            message=(
                "我还没完全听懂。可以说“打印”“打印最新”“打印两份”"
                "“状态”或“帮助”。"
            ),
            intent=Intent.UNKNOWN,
            action=AgentAction.ASK_CLARIFY,
        )

    # ---------- 规则回复 ----------

    def _recent_files(self, limit: int = 50) -> list[FileRecord]:
        if self.files is None:
            return []
        return [
            record
            for record in self.files.list_recent(limit=limit)
            if record.status not in _TERMINAL_STATUSES
        ]

    def _list_reply(self) -> AgentReply:
        files = self._recent_files(limit=10)
        if not files:
            return AgentReply(
                message=(
                    "现在还没有待打印的文件。把作业发到微信，或放进打印收件箱，"
                    "我马上帮你排好。"
                ),
                intent=Intent.LIST_FILES,
                action=AgentAction.SHOW_FILES,
                data={"files": []},
            )
        lines = "\n".join(_format_file_line(index, record) for index, record in enumerate(files, 1))
        return AgentReply(
            message=f"最近收到 {len(files)} 个文件：\n{lines}\n要打印哪个？",
            intent=Intent.LIST_FILES,
            action=AgentAction.SHOW_FILES,
            data={"files": [FileSummary.from_record(record).model_dump(mode="json") for record in files]},
        )

    def _status_reply(self) -> AgentReply:
        if self.printer is None:
            return AgentReply(
                message="打印机模块还没有接入，暂时查不到状态。",
                intent=Intent.STATUS,
                action=AgentAction.SHOW_STATUS,
            )
        status = self.printer.status()
        message = status.message or "打印机状态未知。"
        if status.queue_jobs is not None:
            message += f"队列里还有 {status.queue_jobs} 个任务。"
        pending = len(self._recent_files(limit=50))
        if pending:
            message += f"还有 {pending} 个文件待打印。"
        return AgentReply(
            message=message,
            intent=Intent.STATUS,
            action=AgentAction.SHOW_STATUS,
            data={"printer": status.model_dump(mode="json")},
        )

    def _preview_reply(self, match: RuleMatch, state: ConversationState) -> AgentReply:
        files = self._recent_files()
        if not files:
            return AgentReply(
                message="现在还没有可以预览的文件。",
                intent=Intent.PREVIEW,
                action=AgentAction.SHOW_FILES,
            )
        resolution = self._resolve_files(match.file_query or "latest", state, files, single=True)
        if resolution.message:
            return AgentReply(
                message=resolution.message,
                intent=Intent.PREVIEW,
                action=AgentAction.SHOW_FILES,
                data={"files": [FileSummary.from_record(r).model_dump(mode="json") for r in resolution.candidates]},
            )
        record = resolution.files[0]
        return AgentReply(
            message=f"正在打开预览：{record.display_name}",
            intent=Intent.PREVIEW,
            action=AgentAction.SHOW_PREVIEW,
            file_ids=[record.id],
            data={"file": FileSummary.from_record(record).model_dump(mode="json")},
        )

    # ---------- 打印确认 ----------

    def _print_reply(self, match: RuleMatch, state: ConversationState) -> AgentReply:
        if self.printer is None:
            return AgentReply(
                message="打印模块还没有接入，暂时不能打印。",
                intent=Intent.PRINT,
                action=AgentAction.NONE,
            )
        files = self._recent_files()
        if not files:
            return AgentReply(
                message=(
                    "现在还没有待打印的文件。先把作业发到微信，"
                    "或放进打印收件箱，我马上帮你排好。"
                ),
                intent=Intent.PRINT,
                action=AgentAction.SHOW_FILES,
            )

        query = match.file_query or "latest"
        resolution = self._resolve_files(query, state, files)
        if resolution.message:
            return AgentReply(
                message=resolution.message,
                intent=Intent.PRINT,
                action=AgentAction.SHOW_FILES,
                data={
                    "files": [
                        FileSummary.from_record(record).model_dump(mode="json")
                        for record in resolution.candidates
                    ]
                },
            )

        base_options = (
            state.options
            if query == "selected" and state.selected_file_ids
            else self.printer.default_options()
        )
        options, warnings = self._apply_options(base_options, match)

        token = state.propose_confirmation([record.id for record in resolution.files], options)
        pages_known = all(record.page_count is not None for record in resolution.files)
        total_pages = (
            sum(record.page_count or 0 for record in resolution.files) if pages_known else None
        )
        page_text = f"共 {total_pages} 页" if total_pages is not None else "页数待转换后确认"
        color_text = "彩色" if options.color is ColorMode.COLOR else "黑白"
        duplex_text = "双面" if options.duplex is DuplexMode.DUPLEX else "单面"
        orientation_text = (
            "横向" if options.orientation is Orientation.LANDSCAPE else "纵向"
        )
        message = (
            f"准备打印：{_format_names(resolution.files)}；{page_text}；"
            f"{options.paper}、{orientation_text}、{color_text}、{duplex_text}、"
            f"{options.copies} 份。\n确认后发送到打印机。"
        )
        if total_pages is not None and total_pages > self.settings.print.max_pages_without_confirm:
            message += f"\n这次任务较大（{total_pages} 页），请再确认是否继续。"
        if warnings:
            message += "\n" + "；".join(warnings)

        return AgentReply(
            message=message,
            intent=Intent.PRINT,
            action=AgentAction.SHOW_CONFIRM,
            file_ids=[record.id for record in resolution.files],
            options=options,
            requires_confirmation=True,
            confirmation_token=token,
            data={
                "files": [
                    FileSummary.from_record(record).model_dump(mode="json")
                    for record in resolution.files
                ],
                "total_pages": total_pages,
                "warnings": warnings,
            },
        )

    def _apply_options(
        self, base: PrintOptions, match: RuleMatch
    ) -> tuple[PrintOptions, list[str]]:
        patch: dict[str, object] = {}
        if match.copies is not None:
            patch["copies"] = match.copies
        if match.color is not None:
            patch["color"] = match.color
        if match.duplex is not None:
            patch["duplex"] = match.duplex
        if match.orientation is not None:
            patch["orientation"] = match.orientation
        if match.paper is not None:
            patch["paper"] = match.paper
        options = base.model_copy(update=patch)

        warnings: list[str] = []
        capabilities = self._capabilities()
        if capabilities is not None:
            if options.color is ColorMode.COLOR and capabilities.supports_color is False:
                options = options.model_copy(update={"color": ColorMode.MONO})
                warnings.append("这台打印机不支持彩色，已改为黑白")
            if options.duplex is DuplexMode.DUPLEX and capabilities.supports_duplex is False:
                options = options.model_copy(update={"duplex": DuplexMode.SIMPLEX})
                warnings.append("这台打印机不支持自动双面，已改为单面")
            if capabilities.papers and options.paper not in capabilities.papers:
                warnings.append(f"打印机未报告支持 {options.paper}，请确认纸张设置")
        return options, warnings

    def _capabilities(self):
        if self.printer is None:
            return None
        now = time.monotonic()
        if self._caps_cache and now - self._caps_cache[0] < _CAPABILITIES_TTL:
            return self._caps_cache[1]
        try:
            capabilities = self.printer.capabilities()
        except Exception:
            logger.warning("读取打印机能力失败", exc_info=True)
            return None
        self._caps_cache = (now, capabilities)
        return capabilities

    def _resolve_files(
        self,
        query: str,
        state: ConversationState,
        recent: list[FileRecord],
        *,
        single: bool = False,
    ) -> _Resolution:
        if not recent:
            return _Resolution(message="现在还没有待打印的文件。")

        if query in {"latest", ""} or query is None:
            if single:
                return _Resolution(files=[recent[0]])
            cutoff = recent[0].discovered_at - timedelta(seconds=120)
            return _Resolution(files=[record for record in recent if record.discovered_at >= cutoff])

        if query == "all":
            return _Resolution(files=recent if not single else [recent[0]])

        if query == "selected" and state.selected_file_ids:
            selected = [record for record in recent if record.id in set(state.selected_file_ids)]
            if selected:
                return _Resolution(files=selected if not single else [selected[0]])

        if query.startswith("index:"):
            try:
                index = int(query.split(":", 1)[1])
            except ValueError:
                return _Resolution(message="没听清是第几个，请说“第 2 张”。")
            if not 1 <= index <= len(recent):
                return _Resolution(
                    message=f"现在只有 {len(recent)} 个文件，没有第 {index} 个。",
                    candidates=recent,
                )
            return _Resolution(files=[recent[index - 1]])

        if query.startswith("name:"):
            keyword = query.split(":", 1)[1]
            matches = [record for record in recent if keyword in record.display_name]
            if not matches:
                return _Resolution(
                    message=f"没有找到文件名包含“{keyword}”的文件。",
                    candidates=recent,
                )
            if len(matches) > 1:
                lines = "\n".join(_format_file_line(index, record) for index, record in enumerate(matches, 1))
                return _Resolution(
                    message=f"找到 {len(matches)} 个包含“{keyword}”的文件：\n{lines}\n请说第几个。",
                    candidates=matches,
                )
            return _Resolution(files=[matches[0]])

        return _Resolution(files=[recent[0]])

    # ---------- LLM ----------

    def _ensure_agent(self):
        if self._agent is not None:
            return self._agent
        if not self.agent_settings.enabled:
            raise LlmUnavailable("Agent 已在配置中关闭。")
        model = build_deepseek_model(self.agent_settings)
        self._agent = build_agent(model, self.agent_settings)
        return self._agent

    async def _run_llm(self, message: str, state: ConversationState) -> AgentReply:
        if self.files is None or self.printer is None:
            raise LlmUnavailable("Agent 依赖未接入。")
        try:
            agent = self._ensure_agent()
            deps = AgentDeps(
                files=self.files,
                printer=self.printer,
                state=state,
                content=self.content,
                image_review=self.image_review,
            )
            history = self._history.get(state.session_id) or None
            result = await asyncio.wait_for(
                agent.run(message, deps=deps, message_history=history),
                timeout=self.agent_settings.timeout_seconds,
            )
            reply = result.output
            reply = self._validate_llm_reply(reply, state)
            messages = list(result.all_messages())
            keep = self.agent_settings.max_history_messages
            self._history[state.session_id] = messages[-keep:] if keep else []
            return reply
        except LlmUnavailable as exc:
            logger.info("LLM 不可用: %s", exc)
            return AgentReply(
                message=(
                    "我现在只能理解简单的打印指令；可以说“打印”“打印两份”"
                    "“取消”或“状态”。"
                ),
                intent=Intent.UNKNOWN,
                action=AgentAction.ASK_CLARIFY,
            )
        except TimeoutError:
            logger.warning("LLM 超时")
            return AgentReply(
                message="我这次想得有点久。可以先说“打印”或“打印最新”，我马上处理。",
                intent=Intent.UNKNOWN,
                action=AgentAction.ASK_CLARIFY,
            )
        except Exception:
            logger.exception("LLM 调用失败")
            return AgentReply(
                message="网络或模型暂时不可用；可以先说“打印”或“打印最新”。",
                intent=Intent.UNKNOWN,
                action=AgentAction.ASK_CLARIFY,
            )

    @staticmethod
    def _validate_llm_reply(reply: AgentReply, state: ConversationState) -> AgentReply:
        if reply.action is AgentAction.SHOW_CONFIRM:
            if state.stage is SessionStage.AWAIT_CONFIRM and state.token_valid(
                state.confirmation_token
            ):
                return reply.model_copy(
                    update={
                        "confirmation_token": state.confirmation_token,
                        "requires_confirmation": True,
                        "file_ids": list(state.selected_file_ids),
                        "options": state.options,
                    }
                )
            return AgentReply(
                message="还没选好要打印的文件，请告诉我要打哪个，或说“打印最新”。",
                intent=reply.intent,
                action=AgentAction.ASK_CLARIFY,
            )
        if reply.action is AgentAction.SUBMIT_PRINT and not state.token_valid(
            reply.confirmation_token
        ):
            return AgentReply(
                message="为了安全，请先确认要打印的文件和设置，再开始打印。",
                intent=reply.intent,
                action=AgentAction.ASK_CLARIFY,
            )
        return reply
