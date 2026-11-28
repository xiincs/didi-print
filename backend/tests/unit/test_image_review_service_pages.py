from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from app.imagepipe.edit_plan import (
    CropPlan,
    EditPlan,
    ImageAIResult,
    SplitPlan,
)
from app.imagepipe.review_service import ImageReviewService
from app.storage.models import FileKind, FileStatus


class _Repo:
    def __init__(self, record) -> None:
        self.record = record

    def get(self, file_id: str):
        return self.record if file_id == self.record.id else None

    def patch_meta(self, file_id: str, **kwargs) -> None:
        self.record.meta.update(kwargs)

    def set_status(
        self, file_id: str, status: FileStatus, *, page_count: int | None = None
    ) -> None:
        self.record.status = status
        if page_count is not None:
            self.record.page_count = page_count


class _FakePageAgent:
    calls: list[dict] = []

    def __init__(self) -> None:
        self.kind = "fake"

    async def review(self, path: Path, display_name: str, **kwargs):
        _FakePageAgent.calls.append(
            {
                "path": Path(path),
                "display_name": display_name,
                **kwargs,
            }
        )
        mode = kwargs.get("mode")
        if mode == "layout":
            return ImageAIResult(
                status="ready",
                verdict="printable",
                plan=EditPlan(
                    rotation=90,
                    split=SplitPlan.columns(2, [0.5]),
                    page_overscan=0.03,
                ),
                summary="拆成两页",
                steps=3,
                elapsed_ms=100,
                model="fake",
            )
        index = int(kwargs.get("page_index", 1))
        return ImageAIResult(
            status="ready",
            verdict="printable",
            plan=EditPlan(
                crop=CropPlan.rect(
                    [0.1 * index, 0.1, 0.9, 0.9]
                )
            ),
            summary=f"第{index}页整理",
            warnings=[f"第{index}页的提示"],
            steps=4,
            elapsed_ms=50,
            model="fake",
        )


def _spread(path: Path) -> Path:
    image = Image.new("RGB", (1200, 800), (240, 240, 240))
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 40, 560, 760), fill=(255, 255, 255))
    draw.rectangle((640, 40, 1160, 760), fill=(255, 255, 255))
    for y in range(100, 700, 60):
        draw.line((80, y, 520, y), fill=(0, 0, 0), width=3)
        draw.line((680, y, 1120, y), fill=(0, 0, 0), width=3)
    image.save(path, quality=92)
    return path


@pytest.mark.asyncio
async def test_two_phase_review_isolates_pages(settings, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    settings.image.ai_review = True
    settings.storage.data_dir = tmp_path / "data"
    path = _spread(tmp_path / "spread.jpg")
    record = SimpleNamespace(
        id="file-1",
        display_name="spread.jpg",
        kind=FileKind.IMAGE,
        status=FileStatus.DISCOVERED,
        page_count=1,
        workspace_path=str(path),
        meta={},
    )
    repo = _Repo(record)
    _FakePageAgent.calls = []
    service = ImageReviewService(
        settings,
        repo,
        agent_factory=_FakePageAgent,
    )

    await service._run(record.id)

    stored = ImageAIResult.from_dict(record.meta["image_ai"])
    assert stored is not None
    assert stored.status == "ready"
    assert stored.verdict == "printable"
    assert stored.plan.split.page_count == 2
    assert stored.plan.page_overscan == 0.03
    assert len(stored.pages) == 2
    assert stored.pages[0].plan.crop.box == (0.1, 0.1, 0.9, 0.9)
    assert stored.pages[1].plan.crop.box == (0.2, 0.1, 0.9, 0.9)
    assert stored.pages[0].index == 1
    assert stored.pages[1].index == 2
    assert "第1页" in "".join(stored.warnings)
    assert "第2页" in "".join(stored.warnings)

    # 每页子 Agent 都拿到自己的页面文件，互不共享。
    page_calls = [call for call in _FakePageAgent.calls if call["mode"] == "page"]
    assert len(page_calls) == 2
    assert page_calls[0]["path"] != page_calls[1]["path"]
    assert page_calls[0]["page_index"] == 1
    assert page_calls[1]["page_index"] == 2
    assert page_calls[0]["page_count"] == 2
    for call in page_calls:
        assert call["path"].is_file()
        # 新版拆页 source 带安全边距，页面 Agent 自己从零设四角。
        assert call["source_padding"] == 0.03
        with Image.open(call["path"]) as source:
            assert source.width > 400

    raw = record.meta["image_ai"]
    assert raw["status"] == "ready"
    assert raw["plan"]["split"]["pages"] == 2
    assert len(raw["pages"]) == 2
    assert record.page_count == 2


class _RaisingPageAgent:
    """模拟单页阶段的内部异常，确认不会把 Python 异常直接暴露给家人。"""

    async def review(self, path: Path, display_name: str, **kwargs):
        if kwargs.get("mode") == "layout":
            return ImageAIResult(
                status="ready",
                verdict="printable",
                plan=EditPlan(
                    split=SplitPlan.columns(2, [0.5]),
                    page_overscan=0.03,
                ),
                summary="拆成两页",
                steps=2,
                elapsed_ms=10,
                model="fake",
            )
        raise RuntimeError("boom-internal")


@pytest.mark.asyncio
async def test_internal_page_error_stays_friendly(
    settings, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    settings.image.ai_review = True
    settings.storage.data_dir = tmp_path / "data"
    path = _spread(tmp_path / "spread.jpg")
    record = SimpleNamespace(
        id="file-3",
        display_name="spread.jpg",
        kind=FileKind.IMAGE,
        status=FileStatus.DISCOVERED,
        page_count=1,
        workspace_path=str(path),
        meta={},
    )
    repo = _Repo(record)
    service = ImageReviewService(
        settings, repo, agent_factory=_RaisingPageAgent
    )

    await service._run(record.id)

    stored = ImageAIResult.from_dict(record.meta["image_ai"])
    assert stored is not None
    assert stored.status == "failed"
    assert stored.needs_attention is True
    assert "内部错误" in (stored.error or "")
    joined = " ".join(stored.warnings)
    assert "boom-internal" not in joined
    assert "RuntimeError" not in joined
    assert all(page.status == "failed" for page in stored.pages)
    assert "内部错误" in (stored.pages[0].error or "")


@pytest.mark.asyncio
async def test_rerun_keeps_old_plan_as_context(settings, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    settings.image.ai_review = True
    settings.storage.data_dir = tmp_path / "data"
    record = SimpleNamespace(
        id="file-2",
        display_name="spread.jpg",
        kind=FileKind.IMAGE,
        status=FileStatus.READY,
        page_count=2,
        meta={
            "image_ai": ImageAIResult(
                status="ready",
                verdict="printable",
                plan=EditPlan(
                    rotation=270, split=SplitPlan.columns(2, [0.5])
                ),
                summary="旧结果",
            ).to_dict()
        },
    )
    repo = _Repo(record)
    service = ImageReviewService(settings, repo, agent_factory=_FakePageAgent)
    service._loop = asyncio.get_running_loop()
    service._queue = asyncio.PriorityQueue()

    ok = await service.rerun(record.id)

    assert ok is True
    stored = record.meta["image_ai"]
    assert stored["status"] == "queued"
    assert stored["plan"]["rotation"] == 270
    assert stored["plan"]["split"]["pages"] == 2
    assert stored["summary"] == "旧结果"
