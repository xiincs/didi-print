from __future__ import annotations

from app.agent.rules import RuleEngine, RuleKind, parse_count
from app.agent.state import ConversationState, SessionStage
from app.printing.base import ColorMode, DuplexMode


def test_parse_count() -> None:
    assert parse_count("1") == 1
    assert parse_count("两") == 2
    assert parse_count("十二") == 12
    assert parse_count("二十") == 20
    assert parse_count("零") is None
    assert parse_count("9999") is None


def test_help_and_content() -> None:
    engine = RuleEngine()
    state = ConversationState("t")
    assert engine.match("帮助", state).kind is RuleKind.HELP
    assert engine.match("打印《静夜思》注音版", state).kind is RuleKind.CONTENT


def test_print_options() -> None:
    engine = RuleEngine()
    state = ConversationState("t")
    match = engine.match("打印两份，彩色，双面，A5", state)
    assert match.kind is RuleKind.PRINT
    assert match.copies == 2
    assert match.color is ColorMode.COLOR
    assert match.duplex is DuplexMode.DUPLEX
    assert match.paper == "A5"


def test_file_references() -> None:
    engine = RuleEngine()
    state = ConversationState("t")
    assert engine.match("只打第2张", state).file_query == "index:2"
    assert engine.match("打印数学作业", state).file_query == "name:数学"
    assert engine.match("打印全部", state).file_query == "all"


def test_confirmation_only_after_proposal() -> None:
    engine = RuleEngine()
    state = ConversationState("t")
    assert engine.match("确认", state).kind is not RuleKind.CONFIRM

    state.propose_confirmation([], state.options)
    assert state.stage is SessionStage.AWAIT_CONFIRM
    assert engine.match("确认", state).kind is RuleKind.CONFIRM
    assert engine.match("取消", state).kind is RuleKind.CANCEL
    assert engine.match("不打了", state).kind is RuleKind.DENY


def test_token_invalidation() -> None:
    state = ConversationState("t")
    token = state.propose_confirmation(["a"], state.options)
    assert state.token_valid(token)
    state.set_options(state.options.model_copy(update={"copies": 2}))
    assert not state.token_valid(token)
