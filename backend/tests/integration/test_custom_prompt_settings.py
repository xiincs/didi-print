from __future__ import annotations

from fastapi.testclient import TestClient

from app.web.app import create_app


def test_custom_prompt_roundtrip_and_persistence(settings) -> None:
    with TestClient(create_app(settings)) as client:
        initial = client.get("/api/settings/custom-prompt")
        assert initial.status_code == 200
        assert initial.json() == {"prompt": ""}

        saved = client.put(
            "/api/settings/custom-prompt",
            json={"prompt": "  使用人教版二年级上册教材；古诗注音用楷体。  "},
        )
        assert saved.status_code == 200
        assert saved.json()["prompt"] == "使用人教版二年级上册教材；古诗注音用楷体。"

        current = client.get("/api/settings/custom-prompt")
        assert current.status_code == 200
        assert current.json()["prompt"] == "使用人教版二年级上册教材；古诗注音用楷体。"

    # 重启应用后仍从 SQLite 读回。
    with TestClient(create_app(settings)) as client:
        current = client.get("/api/settings/custom-prompt")
        assert current.json()["prompt"] == "使用人教版二年级上册教材；古诗注音用楷体。"

        cleared = client.put("/api/settings/custom-prompt", json={"prompt": ""})
        assert cleared.status_code == 200
        assert cleared.json()["prompt"] == ""


def test_custom_prompt_rejects_too_long_text(settings) -> None:
    with TestClient(create_app(settings)) as client:
        response = client.put(
            "/api/settings/custom-prompt",
            json={"prompt": "字" * 4001},
        )
        assert response.status_code == 422
