from __future__ import annotations

import base64
import json
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from app.desktop import wechat_agent as agent_module
from app.desktop.wechat_agent import (
    AgentUnavailable,
    WechatComputerUseAgent,
    WechatTextError,
)
from app.desktop.wechat_text import OcrLine

_WINDOW = {
    "windowId": 1,
    "pid": 10,
    "title": "微信",
    "bundleId": "Weixin.exe",
    "bounds": {"x": 100, "y": 100, "width": 1000, "height": 800},
    "isFocused": True,
    "minimized": False,
    "isOnScreen": True,
    "kind": "main",
}


class _FakeToolCall:
    def __init__(self, name: str, arguments: dict | None = None, call_id: str = "c1"):
        self.id = call_id
        self.function = SimpleNamespace(
            name=name, arguments=json.dumps(arguments or {}, ensure_ascii=False)
        )

    def model_dump(self, **_kwargs):
        return {
            "id": self.id,
            "type": "function",
            "function": {
                "name": self.function.name,
                "arguments": self.function.arguments,
            },
        }


def _response(*calls: _FakeToolCall, content: str = ""):
    message = SimpleNamespace(content=content, tool_calls=list(calls))
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


class _FakeCompletions:
    def __init__(self, responses):
        self.responses = list(responses)
        self.last_kwargs: dict | None = None

    async def create(self, **kwargs):
        self.last_kwargs = kwargs
        if not self.responses:
            raise AssertionError("模型调用次数超出测试预期")
        return self.responses.pop(0)


class _FakeClient:
    def __init__(self, responses):
        self.chat = SimpleNamespace(completions=_FakeCompletions(responses))


class _FakeSkill:
    def __init__(self, clipboard: str = ""):
        self.clipboard = clipboard
        self.calls: list[tuple[str, dict]] = []

    async def text(self, name: str, arguments=None, **_kwargs):
        if name == "get_display_size":
            return '{"width": 1920, "height": 1080}'
        if name == "list_windows":
            return json.dumps({"windows": [_WINDOW]})
        if name == "read_clipboard":
            return self.clipboard
        return ""

    async def call(self, name: str, arguments=None, **_kwargs):
        self.calls.append((name, arguments or {}))
        return "", []

    async def image(self, name: str, arguments):
        buffer = BytesIO()
        Image.new("RGB", (400, 300), "white").save(buffer, format="PNG")
        return base64.b64encode(buffer.getvalue()).decode(), "image/png"


class _WindowlessSkill(_FakeSkill):
    """一开始没有微信窗口；open_application/launch 后窗口出现。"""

    def __init__(self) -> None:
        super().__init__()
        self.windows: list[dict] = []

    async def text(self, name: str, arguments=None, **_kwargs):
        if name == "list_windows":
            self.calls.append((name, arguments or {}))
            return json.dumps({"windows": self.windows})
        return await super().text(name, arguments, **_kwargs)

    async def call(self, name: str, arguments=None, **_kwargs):
        self.calls.append((name, arguments or {}))
        if name == "open_application":
            self.windows = [_WINDOW]
        return "", []


async def test_agent_finishes_with_fresh_clipboard(settings, monkeypatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    settings.agent.enabled = True
    skill = _FakeSkill("一、口算\n1 + 1 = 2")
    client = _FakeClient([_response(_FakeToolCall("finish"))])
    values = iter([10, 11, 11, 11])
    monkeypatch.setattr(agent_module, "_clipboard_sequence", lambda: next(values, 11))
    monkeypatch.setattr(
        agent_module,
        "_ocr_png",
        lambda path: [
            OcrLine(text="文件传输助手", x=10, y=10, width=100, height=20)
        ],
    )

    agent = WechatComputerUseAgent(settings, skill, client=client)
    text = await agent.run()

    assert text == "一、口算\n1 + 1 = 2"
    assert client.chat.completions.last_kwargs["reasoning_effort"] == "none"


async def test_agent_step_limit_does_not_accept_search_keyword(
    settings, monkeypatch
) -> None:
    # 回归：搜索词会被粘贴进剪贴板；步数耗尽时不能把它当成“已复制”。
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setattr(agent_module, "_USER_ACTIVE_INITIAL_WAIT", 0)
    monkeypatch.setattr(agent_module, "minimize_wechat_window", lambda: False)
    settings.agent.enabled = True
    settings.wechat.desktop_read.agent_max_steps = 4
    skill = _FakeSkill("文件传输助手")
    client = _FakeClient(
        [_response(_FakeToolCall("list_windows")) for _ in range(4)]
    )
    values = iter([10] + [11] * 20)
    monkeypatch.setattr(
        agent_module, "_clipboard_sequence", lambda: next(values, 11)
    )

    agent = WechatComputerUseAgent(settings, skill, client=client)
    with pytest.raises(WechatTextError, match="没有完成复制"):
        await agent.run()


async def test_agent_type_resets_clipboard_baseline(settings, monkeypatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    settings.agent.enabled = True
    agent = WechatComputerUseAgent(
        settings, _FakeSkill(), client=_FakeClient([])
    )
    agent._screen = (1920, 1080)
    await agent._refresh_windows()
    monkeypatch.setattr(agent_module, "_clipboard_sequence", lambda: 9)

    result = await agent._tool_type({"text": "文件传输助手"})

    assert json.loads(result.text)["ok"] is True
    assert agent._before_sequence == 9


async def test_agent_nudges_when_clipboard_did_not_change(settings, monkeypatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setattr(agent_module, "_USER_ACTIVE_INITIAL_WAIT", 0)
    monkeypatch.setattr(agent_module, "minimize_wechat_window", lambda: False)
    settings.agent.enabled = True
    skill = _FakeSkill("旧的剪贴板")
    client = _FakeClient(
        [
            _response(_FakeToolCall("finish")),
            _response(_FakeToolCall("finish")),
        ]
    )
    monkeypatch.setattr(agent_module, "_clipboard_sequence", lambda: 10)

    agent = WechatComputerUseAgent(settings, skill, client=client)
    with pytest.raises(WechatTextError, match="不是纯文字"):
        await agent.run()


async def test_agent_requires_api_key(settings, monkeypatch) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    settings.agent.enabled = True
    agent = WechatComputerUseAgent(settings, _FakeSkill())

    assert agent.available is False
    with pytest.raises(AgentUnavailable):
        await agent.run()


async def test_agent_rejects_unsafe_tools(settings, monkeypatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    settings.agent.enabled = True
    skill = _FakeSkill()
    agent = WechatComputerUseAgent(settings, skill, client=_FakeClient([]))
    agent._screen = (1920, 1080)

    typed = await agent._tool_type({"text": "把作业发给我"})
    assert json.loads(typed.text)["ok"] is False

    enter = await agent._tool_key({"combo": "return"})
    assert json.loads(enter.text)["ok"] is False

    other_app = await agent._tool_open_application({"app": "notepad.exe"})
    assert json.loads(other_app.text)["ok"] is False

    outside = await agent._tool_click({"x": 5000, "y": 10, "button": "left"})
    assert json.loads(outside.text)["ok"] is False

    not_wechat = await agent._tool_click({"x": 10, "y": 10, "button": "left"})
    assert json.loads(not_wechat.text)["ok"] is False


async def test_list_windows_distinguishes_windowless_process(
    settings, monkeypatch
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    settings.agent.enabled = True
    skill = _WindowlessSkill()
    agent = WechatComputerUseAgent(settings, skill, client=_FakeClient([]))
    agent._screen = (1920, 1080)
    monkeypatch.setattr(
        agent_module,
        "_wechat_processes",
        lambda: [{"pid": 1, "name": "Weixin.exe"}],
    )
    monkeypatch.setattr(agent_module, "wechat_window_state", lambda: (None, False))

    result = await agent._tool_list_windows({})
    payload = json.loads(result.text)

    assert payload["tray_window"] is None
    assert "没有任何微信窗口" in payload["hint"]
    assert "启动微信" in payload["hint"]


async def test_list_windows_reports_real_tray_window(settings, monkeypatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    settings.agent.enabled = True
    skill = _WindowlessSkill()
    agent = WechatComputerUseAgent(settings, skill, client=_FakeClient([]))
    agent._screen = (1920, 1080)
    monkeypatch.setattr(
        agent_module,
        "_wechat_processes",
        lambda: [{"pid": 1, "name": "Weixin.exe"}],
    )
    monkeypatch.setattr(agent_module, "wechat_window_state", lambda: (99, False))

    result = await agent._tool_list_windows({})
    payload = json.loads(result.text)

    assert payload["tray_window"] == {"hwnd": 99, "visible": False}
    assert "系统托盘" in payload["hint"]


async def test_open_application_starts_wechat_when_process_has_no_window(
    settings, monkeypatch
) -> None:
    # 回归：进程在、但没有窗口时不能只“唤出”，必须尝试启动微信。
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    settings.agent.enabled = True
    skill = _WindowlessSkill()
    agent = WechatComputerUseAgent(settings, skill, client=_FakeClient([]))
    monkeypatch.setattr(agent_module, "_wechat_pids", lambda: {123})
    monkeypatch.setattr(agent_module, "wechat_window_state", lambda: (None, False))
    monkeypatch.setattr(agent_module, "_running_wechat_exe", lambda: "")

    async def fake_find(_skill):
        return "C:/Weixin/Weixin.exe"

    monkeypatch.setattr(agent_module, "find_wechat_executable", fake_find)
    launched: list[tuple[str, bool]] = []

    def fake_launch(exe: str, *, allow_existing_process: bool = False) -> bool:
        launched.append((exe, allow_existing_process))
        skill.windows = [_WINDOW]
        return True

    monkeypatch.setattr(agent_module, "launch_wechat_cold", fake_launch)

    result = await agent._tool_open_application({"app": "微信"})
    payload = json.loads(result.text)

    assert payload["ok"] is True
    assert payload["launched"] is True
    assert launched == [("C:/Weixin/Weixin.exe", True)]


async def test_open_application_only_wakes_real_tray_window(
    settings, monkeypatch
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    settings.agent.enabled = True
    skill = _WindowlessSkill()
    agent = WechatComputerUseAgent(settings, skill, client=_FakeClient([]))
    monkeypatch.setattr(agent_module, "_wechat_pids", lambda: {123})
    monkeypatch.setattr(agent_module, "wechat_window_state", lambda: (99, False))
    monkeypatch.setattr(agent_module, "restore_wechat_window", lambda: None)
    launched: list[str] = []
    monkeypatch.setattr(
        agent_module,
        "launch_wechat_cold",
        lambda exe, **_kwargs: launched.append(exe) or False,
    )

    async def key_restores(name, arguments=None, **_kwargs):
        skill.calls.append((name, arguments or {}))
        if name == "key":
            skill.windows = [_WINDOW]
        return "", []

    skill.call = key_restores

    result = await agent._tool_open_application({"app": "微信"})
    payload = json.loads(result.text)

    assert payload["ok"] is True
    assert payload["wake_method"] == "hotkey"
    assert launched == []
