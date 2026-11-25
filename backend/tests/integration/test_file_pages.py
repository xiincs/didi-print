from __future__ import annotations

from pathlib import Path

import pymupdf
from fastapi.testclient import TestClient
from PIL import Image

from app.web.app import create_app


def _pdf(path: Path, pages: int = 2) -> Path:
    document = pymupdf.open()
    for index in range(pages):
        page = document.new_page()
        page.insert_text((72, 72), f"page {index + 1}")
    document.save(path)
    document.close()
    return path


def test_pdf_page_preview(settings, tmp_path) -> None:
    source = _pdf(tmp_path / "homework.pdf", pages=2)
    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        record = runtime.ingest_service.ingest(source).record

        meta = client.get(f"/api/files/{record.id}/pages")
        assert meta.status_code == 200, meta.text
        assert meta.json()["page_count"] == 2

        for page in (1, 2):
            image = client.get(f"/api/files/{record.id}/pages/{page}")
            assert image.status_code == 200
            assert image.content[:8] == b"\x89PNG\r\n\x1a\n"

        thumb = client.get(f"/api/files/{record.id}/pages/1?width=320")
        assert thumb.status_code == 200
        assert thumb.content[:8] == b"\x89PNG\r\n\x1a\n"

        missing = client.get(f"/api/files/{record.id}/pages/3")
        assert missing.status_code == 404


def test_image_page_preview(settings, tmp_path) -> None:
    source = tmp_path / "photo.png"
    Image.new("RGB", (800, 1200), "white").save(source)

    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        record = runtime.ingest_service.ingest(source).record

        meta = client.get(f"/api/files/{record.id}/pages")
        assert meta.status_code == 200
        assert meta.json()["page_count"] == 1
        assert meta.json()["kind"] == "image"

        image = client.get(f"/api/files/{record.id}/pages/1")
        assert image.status_code == 200
        assert image.content[:8] == b"\x89PNG\r\n\x1a\n"
        assert client.get(f"/api/files/{record.id}/pages/2").status_code == 404
