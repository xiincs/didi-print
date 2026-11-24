from __future__ import annotations

from fastapi.testclient import TestClient

from app.web.app import create_app


def test_health_and_chat(settings) -> None:
    with TestClient(create_app(settings)) as client:
        health = client.get("/healthz")
        assert health.status_code == 200
        payload = health.json()
        assert payload["status"] == "ok"
        assert payload["components"]["database"] is True

        root = client.get("/")
        assert root.status_code == 200
        content_type = root.headers.get("content-type", "")
        if "application/json" in content_type:
            assert root.json()["service"] == "didi-print"
        else:
            assert "text/html" in content_type

        files = client.get("/api/files")
        assert files.status_code == 200
        assert files.json()["files"] == []

        chat = client.post("/api/chat", json={"message": "帮助", "session_id": "test"})
        assert chat.status_code == 200
        reply = chat.json()
        assert reply["action"] == "show_help"
        assert "打印" in reply["message"]

        history = client.get("/api/chat/history?session_id=test")
        assert history.status_code == 200
        assert len(history.json()["messages"]) == 2


def test_bad_file_id(settings) -> None:
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/files/not-found")
        assert response.status_code == 404
