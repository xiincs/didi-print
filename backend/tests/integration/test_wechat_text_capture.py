from __future__ import annotations

import asyncio
import sys

import pytest
from fastapi.testclient import TestClient

from app.content.models import CustomDraft
from app.content.wechat_text import build_wechat_text_document
from app.desktop.wechat_text import WechatDesktopReader, WechatTextError
from app.web.app import create_app
from app.web.routes import content as content_routes

_TEXT = "一、口算\n1 + 1 = 2\n\n二、读一读"


def test_is_loopback_host() -> None:
    assert content_routes.is_loopback_host("127.0.0.1")
    assert content_routes.is_loopback_host("::1")
    assert content_routes.is_loopback_host("::ffff:127.0.0.1")
    assert content_routes.is_loopback_host("localhost")
    assert not content_routes.is_loopback_host("192.168.1.10")
    assert not content_routes.is_loopback_host(None)


@pytest.fixture()
def local_client(settings, monkeypatch):
    # TestClient 的主机名是 testclient，测试时显式视为本机。
    monkeypatch.setattr(content_routes, "is_loopback_host", lambda host: True)
    with TestClient(create_app(settings)) as client:
        yield client


def _fake_capture(monkeypatch, client, result: str = _TEXT) -> None:
    reader = client.app.state.runtime.wechat_text_reader

    async def fake(**_kwargs) -> str:
        return result

    monkeypatch.setattr(reader, "capture_last_message", fake)


def _fake_layout(monkeypatch, client) -> None:
    agent = client.app.state.runtime.custom_content_agent

    async def fake_generate(message: str, current_document=None) -> CustomDraft:
        return CustomDraft(
            reply="已排版",
            document=build_wechat_text_document(message),
        )

    monkeypatch.setattr(agent, "generate", fake_generate)


def test_capture_returns_text_and_preview(local_client, monkeypatch) -> None:
    _fake_capture(monkeypatch, local_client)
    _fake_layout(monkeypatch, local_client)
    response = local_client.post("/api/content/wechat-text/capture")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["text"] == _TEXT
    assert data["char_count"] == len(_TEXT)
    assert data["document"]["title"] == "作业"
    assert [block["type"] for block in data["document"]["blocks"]] == [
        "paragraph",
        "paragraph",
    ]

    preview = local_client.get(data["preview_url"])
    assert preview.status_code == 200
    assert preview.content[:5] == b"%PDF-"


def test_capture_rejects_non_loopback(settings) -> None:
    with TestClient(create_app(settings)) as client:
        response = client.post("/api/content/wechat-text/capture")
    assert response.status_code == 403
    assert "本机" in response.json()["detail"]


def test_capture_reports_non_text_error(local_client, monkeypatch) -> None:
    reader = local_client.app.state.runtime.wechat_text_reader

    async def fail(**_kwargs) -> str:
        raise WechatTextError("最后一条不是纯文字。")

    monkeypatch.setattr(reader, "capture_last_message", fail)
    response = local_client.post("/api/content/wechat-text/capture")
    assert response.status_code == 422
    assert "不是纯文字" in response.json()["detail"]


def _record_events(local_client, monkeypatch) -> list[dict]:
    events: list[dict] = []

    async def record(event: dict) -> None:
        events.append(event)

    monkeypatch.setattr(local_client.app.state.runtime.events, "publish", record)
    return events


def test_capture_publishes_overlay_lifecycle(local_client, monkeypatch) -> None:
    _fake_capture(monkeypatch, local_client)
    _fake_layout(monkeypatch, local_client)
    events = _record_events(local_client, monkeypatch)

    response = local_client.post("/api/content/wechat-text/capture")
    assert response.status_code == 200, response.text
    types = [event["type"] for event in events]
    assert types[0] == "wechat.capture.started"
    finished_index = types.index("wechat.capture.finished")
    assert events[finished_index]["ok"] is True
    # finished 之后只允许非接管的普通进度（排版/预览），前端不会再用它驱动特效。
    assert all(
        event_type == "wechat.capture.progress"
        for event_type in types[finished_index + 1 :]
    )


def test_capture_failure_publishes_overlay_error(local_client, monkeypatch) -> None:
    reader = local_client.app.state.runtime.wechat_text_reader

    async def fail(**_kwargs) -> str:
        raise WechatTextError("最后一条不是纯文字。")

    monkeypatch.setattr(reader, "capture_last_message", fail)
    events = _record_events(local_client, monkeypatch)

    response = local_client.post("/api/content/wechat-text/capture")
    assert response.status_code == 422
    types = [event["type"] for event in events]
    assert types[0] == "wechat.capture.started"
    assert types[-1] == "wechat.capture.finished"
    assert events[-1]["ok"] is False
    assert "不是纯文字" in events[-1]["message"]


@pytest.mark.skipif(sys.platform != "win32", reason="桌面自动化只在 Windows 可用")
def test_reader_unwraps_mcp_exception_group(settings, monkeypatch) -> None:
    """MCP 客户端退出会把业务异常包进 ExceptionGroup，不能变成通用 500。"""
    reader = WechatDesktopReader(settings)

    async def fail(*_args) -> str:
        raise ExceptionGroup(
            "unhandled errors in a TaskGroup",
            [WechatTextError("请先手动打开微信窗口。")],
        )

    monkeypatch.setattr(reader, "_capture_in_session", fail)
    with pytest.raises(WechatTextError, match="请先手动打开微信窗口"):
        asyncio.run(reader.capture_last_message())


def test_chat_phrase_triggers_capture(local_client, monkeypatch) -> None:
    _fake_capture(monkeypatch, local_client)
    _fake_layout(monkeypatch, local_client)
    response = local_client.post(
        "/api/content/custom/chat",
        json={"message": "帮我获取文件传输助手内容"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["wechat_text"] == _TEXT
    assert data["wechat_char_count"] == len(_TEXT)
    assert "已读取" in data["reply"]
