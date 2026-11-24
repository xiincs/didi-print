from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.web.app import create_app

_POEM = {
    "title": "静夜思",
    "author": "李白",
    "dynasty": "唐",
    "lines": ["床前明月光", "疑是地上霜", "举头望明月", "低头思故乡"],
    "source_url": "https://example.com/jingyesi",
    "source_name": "测试来源",
}


def test_render_preview_and_print(settings) -> None:
    with TestClient(create_app(settings)) as client:
        rendered = client.post(
            "/api/content/poems/render",
            json={
                "poem": _POEM,
                "options": {
                    "pinyin_position": "above",
                    "font_size_pt": 28,
                    "pinyin_size_pt": 12,
                    "show_source": True,
                    "copies": 1,
                },
            },
        )
        assert rendered.status_code == 200, rendered.text
        data = rendered.json()
        assert data["render_id"]
        assert data["title"].startswith("静夜思")

        preview = client.get(data["preview_url"])
        assert preview.status_code == 200
        assert preview.content[:5] == b"%PDF-"
        assert preview.headers["content-disposition"].startswith("inline")

        printed = client.post(
            f"/api/content/renders/{data['render_id']}/print",
            json={"options": {"copies": 2}},
        )
        assert printed.status_code == 200, printed.text
        job = printed.json()
        assert job["status"] == "submitted"

        job_dir = settings.mock_printer_path / "output" / job["id"]
        assert (job_dir / "document.pdf").is_file()
        payload = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
        assert payload["options"]["copies"] == 2


def test_missing_render_returns_404(settings) -> None:
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/content/renders/" + "0" * 20 + "/preview.pdf")
        assert response.status_code == 404


def test_content_request_points_to_custom_page(settings) -> None:
    with TestClient(create_app(settings)) as client:
        reply = client.post(
            "/api/chat",
            json={"message": "打印《静夜思》注音版", "session_id": "content"},
        ).json()
        assert reply["action"] == "content_search"
        assert reply["data"]["path"] == "/content"
