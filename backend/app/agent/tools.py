"""PydanticAI 工具白名单。

工具只通过 AgentDeps 访问受控服务；没有任意路径、shell 或网络下载能力。
"""

from __future__ import annotations

from pydantic_ai import Agent, RunContext

from app.agent.deps import AgentDeps
from app.agent.prompts import HELP_TEXT
from app.agent.schemas import AgentReply, FileSummary
from app.printing.base import ColorMode, DuplexMode, PrintOptions
from app.storage.models import FileStatus

_TERMINAL_STATUSES = {FileStatus.FAILED, FileStatus.IGNORED, FileStatus.DELETED}


def _catalog(ctx: RunContext[AgentDeps], limit: int = 20):
    files = [
        record
        for record in ctx.deps.files.list_recent(limit=limit)
        if record.status not in _TERMINAL_STATUSES
    ]
    return files


def register_tools(agent: Agent[AgentDeps, AgentReply]) -> None:
    @agent.tool
    def list_recent_files(ctx: RunContext[AgentDeps], limit: int = 10) -> list[FileSummary]:
        """列出最近收到、可以打印的文件；用于回答“有什么文件/待打印什么”。"""
        return [FileSummary.from_record(record) for record in _catalog(ctx, limit)]

    @agent.tool
    def get_file_info(ctx: RunContext[AgentDeps], file_id: str) -> dict:
        """查看某个文件的页数、类型、大小和到达时间。file_id 必须来自文件列表。"""
        record = ctx.deps.files.get(file_id)
        if record is None:
            return {"found": False, "message": "没有找到这个文件。"}
        return {"found": True, "file": FileSummary.from_record(record).model_dump(mode="json")}

    @agent.tool
    def get_printer_status(ctx: RunContext[AgentDeps]) -> dict:
        """查询打印机是否在线、是否缺纸/卡纸以及队列情况。"""
        status = ctx.deps.printer.status()
        return status.model_dump(mode="json")

    @agent.tool
    def prepare_print(
        ctx: RunContext[AgentDeps],
        file_ids: list[str],
        copies: int = 1,
        color: str = "mono",
        duplex: str = "simplex",
        paper: str = "A4",
        allow_pending: bool = False,
    ) -> dict:
        """为一次打印生成确认令牌，但不会真的打印。

        当家人明确说“打印…”时调用。file_ids 必须来自 list_recent_files；
        参数只接受 mono|color、simplex|duplex、A4|A5。
        如果返回 needs_pending_choice=true，说明还有图片在 AI 整理：先问家人
        “等它完成还是直接打印当前效果”；家人选择直接打印时，再带
        allow_pending=true 调用一次。
        返回后需要把文件和设置复述给家人，并使用 action=show_confirm 等待确认。
        """
        files = [record for file_id in file_ids if (record := ctx.deps.files.get(file_id))]
        if not files:
            return {"ok": False, "message": "没有找到要打印的文件，请先选择文件。"}

        pending = [
            record
            for record in files
            if ctx.deps.image_review is not None
            and ctx.deps.image_review.is_pending(record)
        ]
        if pending and not allow_pending:
            return {
                "ok": False,
                "needs_pending_choice": True,
                "pending_count": len(pending),
                "pending_file_ids": [record.id for record in pending],
                "pending_names": [record.display_name for record in pending],
                "message": (
                    f"还有 {len(pending)} 张图片正在 AI 整理。"
                    "请先问家人：等整理完成再打印，还是按当前效果直接打印？"
                    "家人选择直接打印时，带 allow_pending=true 再调用 prepare_print。"
                ),
            }

        try:
            color_mode = ColorMode(color)
        except ValueError:
            color_mode = ColorMode.MONO
        try:
            duplex_mode = DuplexMode(duplex)
        except ValueError:
            duplex_mode = DuplexMode.SIMPLEX
        options = PrintOptions(
            paper=paper if paper in {"A4", "A5"} else "A4",
            color=color_mode,
            duplex=duplex_mode,
            copies=max(1, min(int(copies), 99)),
        )
        token = ctx.deps.state.propose_confirmation(
            [record.id for record in files], options
        )
        total_pages = (
            sum(record.page_count or 0 for record in files)
            if all(record.page_count is not None for record in files)
            else None
        )
        return {
            "ok": True,
            "confirmation_token": token,
            "file_ids": [record.id for record in files],
            "files": [FileSummary.from_record(record).model_dump(mode="json") for record in files],
            "options": options.model_dump(mode="json"),
            "total_pages": total_pages,
            "pending_count": len(pending),
            "message": (
                "已生成确认令牌，请让家人确认后再打印。"
                + (
                    f"注意：其中 {len(pending)} 张图片的 AI 整理尚未完成，"
                    "将按当前效果打印。"
                    if pending
                    else ""
                )
            ),
        }

    @agent.tool
    def cancel_pending(ctx: RunContext[AgentDeps]) -> dict:
        """取消当前待确认的打印，不删除任何文件。"""
        ctx.deps.state.reset()
        return {"ok": True, "message": "已取消这次打印。"}

    @agent.tool_plain
    def get_help() -> str:
        """返回使用说明，用于“帮助/怎么用/你会什么”。"""
        return HELP_TEXT

    @agent.tool
    async def search_poems(ctx: RunContext[AgentDeps], query: str) -> dict:
        """联网检索古诗原文与来源。仅在家人要求打印古诗/注音内容时使用。

        query 只放古诗标题、作者或首句，不要包含姓名、学校等无关个人信息。
        返回结果必须带 source_url 才可继续；没有结果时如实说明。
        """
        if ctx.deps.content is None:
            return {"ok": False, "message": "古诗检索尚未接入。"}
        result = await ctx.deps.content.search_poems(query)
        return {
            "ok": True,
            "query": result.query,
            "notes": result.notes,
            "hits": [
                {
                    "index": index,
                    "title": hit.title,
                    "author": hit.author,
                    "dynasty": hit.dynasty,
                    "lines": hit.lines,
                    "source_url": hit.source_url,
                    "source_name": hit.source_name,
                    "variant_note": hit.variant_note,
                }
                for index, hit in enumerate(result.hits[:5])
            ],
        }
