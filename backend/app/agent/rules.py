"""确定性规则兜底。

打印关键路径不依赖 LLM：常见指令在断网、欠费、模型超时时仍然可用。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from app.agent.state import ConversationState, SessionStage
from app.printing.base import ColorMode, DuplexMode, Orientation

_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}

_CONFIRM_WORDS = {
    "确认", "确定", "打印", "打印吧", "开始打印", "好的", "好", "可以", "行", "嗯", "是",
}
_DENY_WORDS = {"不", "不要", "不打了", "不用", "不用了", "算了", "取消"}
_CONTENT_WORDS = ("古诗", "注音", "拼音版", "田字格", "口算", "课程表", "单词表")
_SUBJECT_WORDS = ("数学", "语文", "英语", "物理", "化学", "生物", "历史", "地理", "试卷", "作业")

_COPIES_RE = re.compile(r"(\d+|[零〇一二两三四五六七八九十]+)\s*份")
_INDEX_RE = re.compile(r"第\s*(\d+|[零〇一二两三四五六七八九十]+)\s*(?:张|个|份|页)?")


class RuleKind(StrEnum):
    HELP = "help"
    STATUS = "status"
    CANCEL = "cancel"
    CONFIRM = "confirm"
    DENY = "deny"
    LIST = "list"
    PREVIEW = "preview"
    PRINT = "print"
    CONTENT = "content"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class RuleMatch:
    kind: RuleKind
    copies: int | None = None
    color: ColorMode | None = None
    duplex: DuplexMode | None = None
    orientation: Orientation | None = None
    paper: str | None = None
    file_query: str | None = None
    raw: str = ""


def parse_count(text: str) -> int | None:
    text = text.strip()
    if not text:
        return None
    if text.isdigit():
        value = int(text)
        return value if 1 <= value <= 999 else None
    if text in _CN_DIGITS and text not in {"零", "〇"}:
        return _CN_DIGITS[text]
    if "十" in text:
        left, _, right = text.partition("十")
        tens = _CN_DIGITS.get(left, 1) if left else 1
        ones = _CN_DIGITS.get(right, 0) if right else 0
        if left and left not in _CN_DIGITS:
            return None
        if right and right not in _CN_DIGITS:
            return None
        value = tens * 10 + ones
        return value if 1 <= value <= 999 else None
    return None


def _contains_any(message: str, words: tuple[str, ...]) -> bool:
    return any(word in message for word in words)


def _last_position(message: str, candidates: dict[str, int]) -> int | None:
    found = [(message.rfind(word), value) for word, value in candidates.items() if word in message]
    if not found:
        return None
    return max(found, key=lambda item: item[0])[1]


def _extract_options(
    message: str,
) -> tuple[
    int | None,
    ColorMode | None,
    DuplexMode | None,
    str | None,
    Orientation | None,
]:
    copies = None
    if match := _COPIES_RE.search(message):
        copies = parse_count(match.group(1))

    color_value = _last_position(message, {"彩色": 1, "彩印": 1, "黑白": 0})
    color = None
    if color_value is not None:
        color = ColorMode.COLOR if color_value else ColorMode.MONO

    duplex_value = _last_position(message, {"双面": 1, "单面": 0})
    duplex = None
    if duplex_value is not None:
        duplex = DuplexMode.DUPLEX if duplex_value else DuplexMode.SIMPLEX

    orientation_value = _last_position(
        message,
        {"横向": 1, "横版": 1, "横着打": 1, "纵向": 0, "竖版": 0, "竖着打": 0},
    )
    orientation = None
    if orientation_value is not None:
        orientation = (
            Orientation.LANDSCAPE if orientation_value else Orientation.PORTRAIT
        )

    paper = None
    if "A5" in message.upper():
        paper = "A5"
    elif "A4" in message.upper():
        paper = "A4"
    return copies, color, duplex, paper, orientation


def _extract_file_query(message: str) -> str | None:
    if _contains_any(message, ("最新", "最后", "刚发", "刚收", "最近的")):
        return "latest"
    if _contains_any(message, ("全部", "所有", "每张", "每个", "都打")):
        return "all"
    if _contains_any(message, ("这些", "这几个", "刚才的")):
        return "selected"
    if match := _INDEX_RE.search(message):
        number = parse_count(match.group(1))
        if number:
            return f"index:{number}"
    for word in _SUBJECT_WORDS:
        if word in message:
            return f"name:{word}"
    return None


class RuleEngine:
    def match(self, message: str, state: ConversationState) -> RuleMatch:
        text = re.sub(r"\s+", " ", message).strip()
        compact = text.replace("，", "").replace("。", "").replace("！", "").replace("!", "")

        if not compact:
            return RuleMatch(RuleKind.UNKNOWN, raw=text)

        if _contains_any(compact, ("帮助", "怎么用", "使用说明", "你会什么")) or compact.lower() == "help":
            return RuleMatch(RuleKind.HELP, raw=text)

        if _contains_any(
            compact, ("取消", "别打印", "停止打印", "算了", "不用了", "不要了")
        ):
            return RuleMatch(RuleKind.CANCEL, raw=text)

        if state.stage is SessionStage.AWAIT_CONFIRM:
            if compact in _DENY_WORDS:
                return RuleMatch(RuleKind.DENY, raw=text)
            if compact in _CONFIRM_WORDS or "确认打印" in compact or "开始打印" in compact:
                return RuleMatch(RuleKind.CONFIRM, raw=text)

        if _contains_any(compact, ("状态", "打完了", "打印好了", "到哪了", "进度", "打印机好", "连上了吗")):
            return RuleMatch(RuleKind.STATUS, raw=text)

        if _contains_any(compact, ("有什么文件", "待打印", "文件列表", "有哪些文件", "看看文件", "打印记录")):
            return RuleMatch(RuleKind.LIST, raw=text)

        if _contains_any(compact, ("预览", "看一眼", "给我看看")) and not _contains_any(
            compact, ("打印",)
        ):
            return RuleMatch(
                RuleKind.PREVIEW, file_query=_extract_file_query(compact), raw=text
            )

        if _contains_any(compact, _CONTENT_WORDS):
            return RuleMatch(RuleKind.CONTENT, raw=text)

        if _COPIES_RE.fullmatch(compact) or re.fullmatch(
            r"(?:改成|打|打印|来)?\s*(?:\d+|[零〇一二两三四五六七八九十]+)\s*份", compact
        ):
            copies, color, duplex, paper, orientation = _extract_options(compact)
            return RuleMatch(
                RuleKind.PRINT,
                copies=copies,
                color=color,
                duplex=duplex,
                orientation=orientation,
                paper=paper,
                file_query="selected" if state.selected_file_ids else "latest",
                raw=text,
            )

        print_hit = (
            "打印" in compact
            or "只打" in compact
            or re.search(r"打第\s*(?:\d+|[零〇一二两三四五六七八九十]+)\s*(?:张|个|份|页)?", compact)
            is not None
            or re.search(r"打(?:一|两|二|三|\d+)?(?:份|张)", compact) is not None
            or re.search(r"(?:帮我|给我|来)\s*(?:一|两|二|三|\d+)?\s*份", compact) is not None
        )
        if print_hit:
            copies, color, duplex, paper, orientation = _extract_options(compact)
            return RuleMatch(
                RuleKind.PRINT,
                copies=copies,
                color=color,
                duplex=duplex,
                orientation=orientation,
                paper=paper,
                file_query=_extract_file_query(compact),
                raw=text,
            )

        return RuleMatch(RuleKind.UNKNOWN, raw=text)
