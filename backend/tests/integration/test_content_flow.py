from __future__ import annotations

import json

import pymupdf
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


def _render_pdf(settings, render_id: str, pages: int) -> None:
    target = settings.cache_path / "content" / "pdf" / f"{render_id}.pdf"
    target.parent.mkdir(parents=True, exist_ok=True)
    document = pymupdf.open()
    for index in range(pages):
        page = document.new_page()
        page.insert_text((72, 72), f"PAGE {index + 1}")
    document.save(target)
    document.close()


def test_render_pages_and_page_selection(settings) -> None:
    render_id = "a" * 20
    _render_pdf(settings, render_id, pages=3)

    with TestClient(create_app(settings)) as client:
        pages = client.get(f"/api/content/renders/{render_id}/pages")
        assert pages.status_code == 200, pages.text
        assert pages.json() == {"page_count": 3, "kind": "pdf"}

        thumb = client.get(
            f"/api/content/renders/{render_id}/pages/2", params={"width": 360}
        )
        assert thumb.status_code == 200, thumb.text
        assert thumb.headers["content-type"] == "image/png"
        assert thumb.content[:8] == b"\x89PNG\r\n\x1a\n"

        too_far = client.get(f"/api/content/renders/{render_id}/pages/4")
        assert too_far.status_code == 404

        printed = client.post(
            f"/api/content/renders/{render_id}/print",
            json={
                "options": {
                    "page_range": "3,1",
                    "reverse_order": True,
                }
            },
        )
        assert printed.status_code == 200, printed.text
        job = printed.json()
        job_dir = settings.mock_printer_path / "output" / job["id"]
        with pymupdf.open(job_dir / "document.pdf") as document:
            assert document.page_count == 2
            texts = [document[index].get_text() for index in range(2)]
        assert "PAGE 1" in texts[0]
        assert "PAGE 3" in texts[1]


def test_content_request_points_to_custom_page(settings) -> None:
    with TestClient(create_app(settings)) as client:
        reply = client.post(
            "/api/chat",
            json={"message": "打印《静夜思》注音版", "session_id": "content"},
        ).json()
        assert reply["action"] == "content_search"
        assert reply["data"]["path"] == "/content"
