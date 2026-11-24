"""“浏览本机文件”上传接口。"""

from __future__ import annotations

import io

from fastapi.testclient import TestClient
from PIL import Image

from app.web.app import create_app


def _png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (48, 64), (210, 140, 90)).save(buffer, "PNG")
    return buffer.getvalue()


def test_upload_local_file(settings) -> None:
    payload = _png_bytes()
    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/api/files/upload",
            files={"file": ("作业照片.png", payload, "image/png")},
        )
        assert response.status_code == 200, response.text
        item = response.json()
        assert item["name"] == "作业照片.png"
        assert item["kind"] == "image"
        assert item["pages"] == 1

        listed = client.get("/api/files").json()["files"]
        assert any(entry["id"] == item["id"] for entry in listed)
        assert client.get(f"/api/files/{item['id']}/thumbnail").status_code == 200

        # 同一份内容再次上传：复用已有记录，不重复入库。
        again = client.post(
            "/api/files/upload",
            files={"file": ("作业照片-副本.png", payload, "image/png")},
        )
        assert again.status_code == 200
        assert again.json()["id"] == item["id"]


def test_upload_rejects_unsupported_and_empty(settings) -> None:
    with TestClient(create_app(settings)) as client:
        bad = client.post(
            "/api/files/upload",
            files={"file": ("tool.exe", b"MZ\x90\x00", "application/octet-stream")},
        )
        assert bad.status_code == 422
        assert "不允许" in bad.json()["detail"]

        empty = client.post(
            "/api/files/upload",
            files={"file": ("empty.png", b"", "image/png")},
        )
        assert empty.status_code == 422
        assert "空" in empty.json()["detail"]
