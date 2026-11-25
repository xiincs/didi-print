from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from app.imagepipe.adjust import (
    ImageAdjustment,
    _normalize_document,
    build_plan,
    compose_page,
    effective_page_count,
    normalize_corners,
    render_file_pages,
)
from app.imagepipe.analysis import (
    REPORT_VERSION,
    ImageReport,
    PageQuad,
    _frame_paper_ratio,
    _page_geometry,
    analyze_image,
)
from app.imagepipe.vision import _parse_hint


def _report(**overrides) -> ImageReport:
    data = dict(
        version=REPORT_VERSION,
        width=1024,
        height=2290,
        doc_type="document",
        color=False,
        blur_score=150.0,
        brightness=160.0,
        shadow_score=0.1,
        frame_paper_ratio=0.1,
        issues=[],
        suggested_crop=False,
        suggested_split=False,
        suggested_rotation=0,
    )
    data.update(overrides)
    return ImageReport(**data)


def _tilted_page(path: Path) -> Path:
    background = Image.new("RGB", (1000, 1300), (38, 42, 48))
    page = Image.new("RGBA", (620, 860), (250, 250, 248, 255))
    draw = ImageDraw.Draw(page)
    for index in range(18):
        y = 70 + index * 40
        draw.rectangle((60, y, 560, y + 8), fill=(25, 25, 28, 255))
    rotated = page.rotate(-7, expand=True, resample=Image.BICUBIC)
    background.paste(rotated, (170, 200), rotated)
    background.save(path, quality=92)
    return path


def _spread(path: Path, *, width: int = 1200, height: int = 820) -> Path:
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


def test_tilted_page_is_detected_and_cropped(settings, tmp_path) -> None:
    source = _tilted_page(tmp_path / "tilted.jpg")
    report = analyze_image(source)

    assert report.doc_type == "document"
    assert report.page_quad is not None
    assert report.page_quad.confidence >= 0.7
    assert report.page_quad.angle >= 3
    assert report.suggested_crop is True
    # 拉直后四边都是纸，裁边后可以安全做白底黑字。
    assert report.page_border_paper_ratio > 0.5

    plan = build_plan(report, ImageAdjustment(), settings)
    assert plan.crop is True
    assert plan.split is False
    assert "摆正" in plan.actions
    assert "裁到纸边" in plan.actions

    pages = render_file_pages(source, report, plan, max_long_edge=1600)
    try:
        assert len(pages) == 1
        # 裁掉桌面后应明显小于原始照片画幅。
        assert pages[0].width < report.width * 0.85
        assert pages[0].height < report.height * 0.85
    finally:
        for page in pages:
            page.close()


def test_two_page_spread_is_split(settings, tmp_path) -> None:
    source = _spread(tmp_path / "spread.jpg")
    report = analyze_image(source)

    assert report.doc_type == "document"
    assert report.two_page is not None
    assert report.two_page.confidence >= 0.68
    assert report.suggested_split is True

    plan = build_plan(report, ImageAdjustment(), settings)
    assert plan.split is True
    assert plan.page_count == 2
    assert "拆成两页" in plan.actions

    pages = render_file_pages(source, report, plan, max_long_edge=1600)
    try:
        assert len(pages) == 2
        assert pages[0].width < pages[1].width + 100
    finally:
        for page in pages:
            page.close()

    assert effective_page_count(report, ImageAdjustment(), settings) == 2


def test_frame_paper_ratio_detects_scene_borders() -> None:
    gray = np.full((100, 100), 200, dtype=np.uint8)
    hsv = np.zeros((100, 100, 3), dtype=np.uint8)
    assert _frame_paper_ratio(gray, hsv) == 1.0

    # 任意一边是深色桌面/地板：纸没有占满画幅。
    gray[:10, :] = 40
    assert _frame_paper_ratio(gray, hsv) == 0.0

    # 彩色背景（例如蓝色桌面）也不算纸。
    gray[:] = 200
    hsv[:, :, 1] = 200
    assert _frame_paper_ratio(gray, hsv) == 0.0


def test_document_cleanup_requires_paper_to_fill_frame(settings) -> None:
    # 桌面/背景入镜（四边不都是纸）时不能把整图压成白底黑字。
    report = _report(frame_paper_ratio=0.2)
    plan = build_plan(report, ImageAdjustment(), settings)
    assert plan.enhance is True
    assert plan.cleanup is False
    assert "轻度增强" in plan.actions
    assert "白底黑字" not in plan.actions

    # 纸占满画幅（即使没有检测到四角）仍可以白底黑字。
    full_page = _report(frame_paper_ratio=0.93)
    plan = build_plan(full_page, ImageAdjustment(), settings)
    assert plan.cleanup is True
    assert "白底黑字" in plan.actions


def test_page_geometry_distinguishes_spread_and_rotated_page() -> None:
    # 左右摊开：长边明显大于短边，且长边水平。
    spread = PageQuad(
        points=[[0.1, 0.2], [0.9, 0.2], [0.9, 0.6], [0.1, 0.6]],
        confidence=0.8,
        angle=0,
        area_ratio=0.32,
        perspective=0,
    )
    aspect, horizontal = _page_geometry(spread, 1000, 1000)
    assert aspect >= 1.9
    assert horizontal is True

    # 横拍的单页：纸张长边水平，但长短边比只有约 1.7，不应建议拆页。
    rotated_page = PageQuad(
        points=[[0.15, 0.06], [0.94, 0.04], [0.94, 0.95], [0.0, 1.0]],
        confidence=0.75,
        angle=4.9,
        area_ratio=0.8,
        perspective=0.17,
    )
    aspect, horizontal = _page_geometry(rotated_page, 1280, 720)
    assert aspect < 1.9
    assert horizontal is True


def test_vision_crop_and_rotation_for_single_page(settings) -> None:
    report = _report(
        page_aspect=1.73,
        suggested_crop=False,
        suggested_rotation=90,
        vision_crop=True,
        vision_page_count=1,
        vision_rotation=90,
        page_quad=PageQuad(
            points=[[0.15, 0.06], [0.94, 0.04], [0.94, 0.95], [0.0, 1.0]],
            confidence=0.75,
            angle=4.9,
            area_ratio=0.8,
            perspective=0.17,
        ),
    )
    plan = build_plan(report, ImageAdjustment(), settings)
    assert plan.crop is True
    assert plan.rotation == 90
    assert plan.cleanup is False
    assert plan.split is False
    assert "自动摆正方向" in plan.actions
    assert "裁到纸边" in plan.actions
    assert "轻度增强" in plan.actions


def test_vision_hint_parsing() -> None:
    hint = _parse_hint(
        '{"page_count":1,"text_direction":"vertical","rotation":90,'
        '"crop_to_page":true,"reason":"横拍单页"}'
    )
    assert hint is not None
    assert hint.page_count == 1
    assert hint.rotation == 90
    assert hint.crop_to_page is True

    assert _parse_hint("") is None
    assert _parse_hint("not json") is None


def test_cleanup_requires_clean_page_borders_after_crop(settings) -> None:
    quad = PageQuad(
        points=[[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]],
        confidence=0.8,
        angle=0,
        area_ratio=0.64,
        perspective=0,
    )
    clean = _report(
        suggested_crop=True,
        page_quad=quad,
        page_aspect=1.4,
        page_border_paper_ratio=0.9,
    )
    plan = build_plan(clean, ImageAdjustment(), settings)
    assert plan.crop is True
    assert plan.cleanup is True
    assert "白底黑字" in plan.actions

    dirty = _report(
        suggested_crop=True,
        page_quad=quad,
        page_aspect=1.4,
        page_border_paper_ratio=0.1,
    )
    plan = build_plan(dirty, ImageAdjustment(), settings)
    assert plan.crop is True
    assert plan.cleanup is False
    assert "白底黑字" not in plan.actions
    assert "轻度增强" in plan.actions


def test_manual_corners_validate_and_build_plan(settings) -> None:
    corners = [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]
    assert normalize_corners(corners) == corners
    # 交叉/凹形四边形应被拒绝。
    assert normalize_corners([[0.1, 0.1], [0.9, 0.9], [0.9, 0.1], [0.1, 0.9]]) is None
    assert normalize_corners([[0.1, 0.1], [0.9, 0.1]]) is None

    adjustment = ImageAdjustment.from_meta(
        {"image_adjustment": {"corners": corners}}
    )
    assert adjustment.corners == corners
    assert adjustment.to_dict()["corners"] == corners

    report = _report(
        page_quad=None,
        suggested_crop=False,
        page_border_paper_ratio=0.9,
    )
    plan = build_plan(report, adjustment, settings)
    assert plan.crop is True
    assert plan.quad is not None
    assert "手动裁边" in plan.actions
    assert "白底黑字" in plan.actions

    cleared = adjustment.merged({"corners": []})
    assert cleared.corners is None


def test_manual_split_falls_back_to_center(settings) -> None:
    # 没有检测到中缝时，用户点“拆成两页”也应该能从中间拆。
    report = _report(width=2000, height=700, two_page=None)
    plan = build_plan(report, ImageAdjustment(split="always"), settings)
    assert plan.split is True
    assert plan.split_ratio == 0.5
    assert plan.page_count == 2


def test_document_cleanup_falls_back_when_frame_is_not_paper() -> None:
    # 上半部分是深色桌面/背景：即使调用方误传整图，也不能输出黑白噪声。
    image = Image.new("RGB", (600, 800), (190, 190, 185))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 600, 240), fill=(35, 38, 42))
    for index in range(10):
        y = 320 + index * 40
        draw.rectangle((80, y, 520, y + 8), fill=(40, 40, 40))

    cleaned = _normalize_document(image)
    try:
        assert cleaned.mode == "RGB"
    finally:
        cleaned.close()


def test_wide_book_spread_is_detected(settings, tmp_path) -> None:
    # 摊开的书常见长宽比约 2.6，不能被旧的 2.6 上限卡掉。
    background = Image.new("RGB", (1700, 800), (38, 42, 48))
    page = Image.new("RGBA", (1420, 540), (250, 250, 248, 255))
    draw = ImageDraw.Draw(page)
    for start in (40, 750):
        for index in range(8):
            y = 70 + index * 55
            draw.rectangle((start, y, start + 560, y + 8), fill=(25, 25, 28, 255))
    rotated = page.rotate(-3, expand=True, resample=Image.BICUBIC)
    background.paste(rotated, (130, 120), rotated)
    source = tmp_path / "wide-spread.jpg"
    background.save(source, quality=92)

    report = analyze_image(source)
    assert report.doc_type == "document"
    assert report.page_quad is not None
    assert report.page_quad.area_ratio > 0.5


def test_photo_is_not_cropped(settings, tmp_path) -> None:
    source = tmp_path / "photo.jpg"
    image = Image.new("RGB", (1200, 900), (80, 140, 210))
    draw = ImageDraw.Draw(image)
    for x in range(0, 1200, 40):
        draw.rectangle((x, 0, x + 20, 900), fill=(20 + x // 10, 100, 160))
    image.save(source, quality=92)

    report = analyze_image(source)
    assert report.doc_type == "photo"
    assert report.suggested_crop is False

    plan = build_plan(report, ImageAdjustment(), settings)
    assert plan.crop is False
    assert plan.page_count == 1
    assert "轻度增强" in plan.actions


def test_adjustment_merge_and_original_page_count(settings, tmp_path) -> None:
    source = _spread(tmp_path / "spread.jpg")
    report = analyze_image(source)

    original = ImageAdjustment.from_meta({"image_adjustment": {"mode": "original"}})
    assert original.mode == "original"
    assert effective_page_count(report, original, settings) == 1
    assert effective_page_count(report, ImageAdjustment(), settings) == 2

    merged = ImageAdjustment().merged({"rotation": 90, "split": "never"})
    assert merged.rotation == 90
    assert merged.split == "never"
    assert effective_page_count(report, merged, settings) == 1

    fallback = build_plan(None, ImageAdjustment(), settings)
    assert fallback.mode == "original"
    assert fallback.page_count == 1


def test_document_cleanup_produces_white_background_and_dark_text() -> None:
    image = Image.new("RGB", (600, 800), (190, 190, 185))
    draw = ImageDraw.Draw(image)
    for index in range(10):
        y = 100 + index * 50
        draw.rectangle((80, y, 520, y + 8), fill=(40, 40, 40))

    cleaned = _normalize_document(image)
    try:
        assert cleaned.mode == "L"
        assert cleaned.getpixel((10, 10)) >= 240
        assert cleaned.getpixel((300, 104)) <= 30
    finally:
        cleaned.close()


def test_compose_page_rgb_background_is_white() -> None:
    page = compose_page(
        Image.new("RGB", (100, 100), (10, 10, 10)),
        dpi=100,
        margin_mm=10,
        grayscale=False,
    )
    try:
        # 曾经把 RGB 填充值写成 255，导致彩色打印出现红色边框。
        assert page.getpixel((0, 0)) == (255, 255, 255)
        assert page.getpixel((page.width // 2, page.height // 2)) != (255, 0, 0)
    finally:
        page.close()
