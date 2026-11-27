"""图片 Agent 计划 → 报告/预览/打印/手动覆盖。"""

from __future__ import annotations

from pathlib import Path

import pymupdf
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.imagepipe.edit_plan import (
    CropPlan,
    EditPlan,
    EnhancePlan,
    ImageAIResult,
    SplitPlan,
)
from app.web.app import create_app


def _spread(path: Path, *, width: int = 2400, height: int = 1640) -> Path:
    image = Image.new("RGB", (width, height), (252, 252, 250))
    draw = ImageDraw.Draw(image)
    margin = width // 20
    half = width // 2
    column = int(half * 0.1)
    bar_width = int(half * 0.73)
    for start in (margin, half + column):
        for index in range(16):
            y = int(height * 0.085) + index * int(height * 0.048)
            draw.rectangle(
                (start, y, start + bar_width, y + max(3, height // 110)),
                fill=(30, 30, 32),
            )
    image.save(path, quality=92)
    return path


def _pdf(path: Path) -> Path:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "homework")
    document.save(path)
    document.close()
    return path


def _apply_ai(runtime, file_id: str, *, status: str = "ready") -> ImageAIResult:
    plan = EditPlan(
        crop=CropPlan.rect([0.03, 0.03, 0.97, 0.97]),
        split=SplitPlan.columns(2),
        enhance=EnhancePlan(contrast=1.15, sharpness=1.2),
    )
    result = ImageAIResult(
        status=status,
        verdict="printable",
        reason="左右两页作业",
        confidence=0.92,
        plan=plan,
        summary="裁到纸边 · 拆成 2 页 · 增强",
        steps=3,
        elapsed_ms=1200,
        model="deepseek-flash",
    )
    runtime.file_repo.patch_meta(file_id, image_ai=result.to_dict())
    return result


def test_image_report_preview_and_adjustment_roundtrip(settings, tmp_path) -> None:
    source = _spread(tmp_path / "spread.jpg")

    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        record = runtime.ingest_service.ingest(source).record
        _apply_ai(runtime, record.id)

        report = client.get(f"/api/files/{record.id}/image-report")
        assert report.status_code == 200, report.text
        body = report.json()
        assert body["analyzed"] is True
        assert body["verdict"] == "printable"
        assert body["page_count"] == 2
        assert body["split"] is True
        assert body["crop"] is True
        assert "拆成 2 页" in body["actions"]
        assert body["ai_status"] == "ready"

        pages = client.get(f"/api/files/{record.id}/pages")
        assert pages.status_code == 200
        assert pages.json()["page_count"] == 2

        for page in (1, 2):
            preview = client.get(f"/api/files/{record.id}/pages/{page}")
            assert preview.status_code == 200
            assert preview.content[:8] == b"\x89PNG\r\n\x1a\n"
        original = client.get(f"/api/files/{record.id}/pages/1?variant=original")
        assert original.status_code == 200
        assert client.get(f"/api/files/{record.id}/pages/2?variant=original").status_code == 404

        original_patch = client.patch(
            f"/api/files/{record.id}/image-adjustment",
            json={"mode": "original"},
        )
        assert original_patch.status_code == 200
        original_body = original_patch.json()
        assert original_body["mode"] == "original"
        assert original_body["page_count"] == 1
        assert original_body["actions"] == ["按原图打印"]
        assert client.get(f"/api/files/{record.id}/pages").json()["page_count"] == 1

        disabled = client.patch(
            f"/api/files/{record.id}/image-adjustment",
            json={"mode": "auto", "split": "never"},
        )
        assert disabled.status_code == 200
        assert disabled.json()["page_count"] == 1
        assert disabled.json()["split"] is False

        enabled = client.patch(
            f"/api/files/{record.id}/image-adjustment",
            json={"split": "always"},
        )
        assert enabled.status_code == 200
        assert enabled.json()["page_count"] == 2
        assert enabled.json()["split"] is True

        listed = client.get("/api/files").json()["files"]
        summary = listed[0]["image"]
        assert summary["analyzed"] is True
        assert summary["verdict"] == "printable"
        assert summary["page_count"] == 2
        assert summary["mode"] == "auto"
        assert summary["revision"]


def test_image_adjustment_validation_and_non_image(settings, tmp_path) -> None:
    source = _spread(tmp_path / "spread.jpg")
    document = _pdf(tmp_path / "homework.pdf")

    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        image = runtime.ingest_service.ingest(source).record
        pdf = runtime.ingest_service.ingest(document).record

        bad = client.patch(
            f"/api/files/{image.id}/image-adjustment",
            json={"rotation": 45},
        )
        assert bad.status_code == 422

        not_image = client.get(f"/api/files/{pdf.id}/image-report")
        assert not_image.status_code == 422


def test_manual_corners_may_extend_outside_photo(settings, tmp_path) -> None:
    source = _spread(tmp_path / "spread.jpg")

    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        record = runtime.ingest_service.ingest(source).record
        corners = [
            [-0.03, -0.02],
            [1.03, -0.01],
            [1.02, 1.03],
            [-0.01, 1.02],
        ]
        response = client.patch(
            f"/api/files/{record.id}/image-adjustment",
            json={"crop": "auto", "corners": corners},
        )
        assert response.status_code == 200, response.text
        assert response.json()["corners"] == corners

        preview = client.get(f"/api/files/{record.id}/pages/1")
        assert preview.status_code == 200
        assert preview.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_print_uses_agent_plan(settings, tmp_path) -> None:
    source = _spread(tmp_path / "spread.jpg")

    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        record = runtime.ingest_service.ingest(source).record
        _apply_ai(runtime, record.id)

        response = client.post(
            "/api/print/jobs/direct",
            json={
                "file_ids": [record.id],
                "options": {
                    "paper": "A4",
                    "color": "mono",
                    "duplex": "simplex",
                    "copies": 1,
                    "fit": "fit",
                    "orientation": "portrait",
                    "page_range": None,
                    "reverse_order": False,
                },
            },
        )
        assert response.status_code == 200, response.text
        job = response.json()
        assert job["status"] == "submitted"

        output = settings.mock_printer_path / "output" / job["id"] / "document.pdf"
        assert output.is_file()
        with pymupdf.open(output) as printed:
            assert printed.page_count == 2


def test_pending_report_does_not_look_finished(settings, tmp_path) -> None:
    source = _spread(tmp_path / "spread.jpg")

    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        record = runtime.ingest_service.ingest(source).record
        _apply_ai(runtime, record.id, status="optimizing")
        runtime.image_review.is_pending = lambda item: True

        report = client.get(f"/api/files/{record.id}/image-report").json()
        assert report["ai_pending"] is True
        assert report["analyzed"] is True
        assert any(
            issue["code"] == "ai_pending" for issue in report["issues"]
        ), report["issues"]


def test_print_pending_requires_user_choice(settings, tmp_path) -> None:
    source = _spread(tmp_path / "spread.jpg")

    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        record = runtime.ingest_service.ingest(source).record
        _apply_ai(runtime, record.id, status="optimizing")
        # 测试环境没有启动 AI 队列；直接模拟“这张还在整理”。
        runtime.image_review.is_pending = lambda item: True

        options = {
            "paper": "A4",
            "color": "mono",
            "duplex": "simplex",
            "copies": 1,
            "fit": "fit",
            "orientation": "portrait",
            "page_range": None,
            "reverse_order": False,
        }
        blocked = client.post(
            "/api/print/jobs/direct",
            json={"file_ids": [record.id], "options": options},
        )
        assert blocked.status_code == 409, blocked.text
        detail = blocked.json()["detail"]
        assert detail["code"] == "image_review_pending"
        assert detail["count"] == 1

        direct = client.post(
            "/api/print/jobs/direct",
            json={
                "file_ids": [record.id],
                "options": options,
                "allow_pending": True,
            },
        )
        assert direct.status_code == 200, direct.text
        job = direct.json()
        output = settings.mock_printer_path / "output" / job["id"] / "document.pdf"
        with pymupdf.open(output) as printed:
            # 直接打印当前效果：草稿计划已经拆成 2 页。
            assert printed.page_count == 2
