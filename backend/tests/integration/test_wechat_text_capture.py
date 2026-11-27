from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.desktop.wechat_text import WechatTextError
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

    async def fake() -> str:
        return result

    monkeypatch.setattr(reader, "capture_last_message", fake)


def test_capture_returns_text_and_preview(local_client, monkeypatch) -> None:
    _fake_capture(monkeypatch, local_client)
    response = local_client.post("/api/content/wechat-text/capture")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["text"] == _TEXT
    assert data["char_count"] == len(_TEXT)
    assert data["document"]["title"] == "微信文字"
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

    async def fail() -> str:
        raise WechatTextError("最后一条不是纯文字。")

    monkeypatch.setattr(reader, "capture_last_message", fail)
    response = local_client.post("/api/content/wechat-text/capture")
    assert response.status_code == 422
    assert "不是纯文字" in response.json()["detail"]


def test_chat_phrase_triggers_capture(local_client, monkeypatch) -> None:
    _fake_capture(monkeypatch, local_client)
    response = local_client.post(
        "/api/content/custom/chat",
        json={"message": "帮我获取文件传输助手内容"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["wechat_text"] == _TEXT
    assert data["wechat_char_count"] == len(_TEXT)
    assert "已读取" in data["reply"]
