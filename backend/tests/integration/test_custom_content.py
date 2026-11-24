from __future__ import annotations

import json

import pymupdf
from fastapi.testclient import TestClient

from app.web.app import create_app

_DOCUMENT = {
    "title": "二年级练习",
    "subtitle": "口算与拼音",
    "blocks": [
        {"type": "heading", "text": "一、口算", "level": 1},
        {"type": "list", "items": ["1 + 1 = ____", "2 + 3 = ____"], "ordered": True},
        {"type": "heading", "text": "二、注音", "level": 1},
        {
            "type": "pinyin",
            "lines": ["床前明月光，", "疑是地上霜。"],
            "pinyin_position": "above",
        },
        {"type": "heading", "text": "三、田字格", "level": 1},
        {"type": "grid", "grid_rows": 2, "grid_cols": 4, "grid_style": "tian"},
        {"type": "page_break"},
        {"type": "paragraph", "text": "第二页内容"},
    ],
    "font_size_pt": 16,
    "paper": "A4",
    "orientation": "portrait",
    "source_url": "",
    "source_name": "",
    "notes": "测试文档",
}


def test_custom_render_preview_and_print(settings) -> None:
    with TestClient(create_app(settings)) as client:
        rendered = client.post(
            "/api/content/custom/render", json={"document": _DOCUMENT}
        )
        assert rendered.status_code == 200, rendered.text
        data = rendered.json()
        assert data["render_id"]

        preview = client.get(data["preview_url"])
        assert preview.status_code == 200
        assert preview.content[:5] == b"%PDF-"
        assert preview.headers["content-disposition"].startswith("inline")

        pdf_path = (
            settings.cache_path / "content" / "pdf" / f"{data['render_id']}.pdf"
        )
        with pymupdf.open(pdf_path) as document:
            assert document.page_count >= 2

        printed = client.post(
            f"/api/content/renders/{data['render_id']}/print",
            json={"options": {"copies": 3}},
        )
        assert printed.status_code == 200, printed.text
        job = printed.json()
        assert job["status"] == "submitted"

        job_json = settings.mock_printer_path / "output" / job["id"] / "job.json"
        payload = json.loads(job_json.read_text(encoding="utf-8"))
        assert payload["options"]["copies"] == 3


def test_custom_render_rejects_empty_document(settings) -> None:
    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/api/content/custom/render",
            json={"document": {"title": "空文档", "blocks": []}},
        )
        assert response.status_code == 422
