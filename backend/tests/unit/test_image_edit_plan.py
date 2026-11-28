from __future__ import annotations

import base64
import io
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app.imagepipe.adjust import normalize_corners
from app.imagepipe.edit import (
    crop_edge_stats,
    crop_edge_text_warnings,
    render_file_plan,
    render_image_pages,
    render_layout_page_sources,
    suggest_corners_from_stats,
    zoom_region,
)
from app.imagepipe.edit_plan import (
    CropPlan,
    EditPlan,
    EnhancePlan,
    ErasePlan,
    EraserRegion,
    ImageAIResult,
    PageAIResult,
    SplitPlan,
    ai_revision,
    resolve_effective_plan,
)


def _page(path: Path, *, width: int = 1000, height: int = 1400) -> Path:
    image = Image.new("RGB", (width, height), (40, 42, 48))
    draw = ImageDraw.Draw(image)
    draw.rectangle((80, 100, width - 80, height - 100), fill=(250, 250, 248))
    for index in range(8):
        y = 200 + index * 120
        draw.rectangle((150, y, width - 150, y + 26), fill=(25, 25, 28))
    image.save(path, quality=92)
    return path


def test_plan_roundtrip_and_actions() -> None:
    plan = EditPlan(
        rotation=90,
        crop=CropPlan.rect([0.05, 0.05, 0.95, 0.95]),
        deskew=-1.5,
        split=SplitPlan.columns(2),
        enhance=EnhancePlan(contrast=1.2, sharpness=1.3, brightness=1.05),
    )
    restored = EditPlan.from_dict(plan.to_dict())
    assert restored == plan
    assert restored.page_count == 2
    actions = plan.actions()
    assert any("旋转" in item for item in actions)
    assert any("拆成 2 页" in item for item in actions)
    assert any("对比度" in item for item in actions)


def test_split_modes_and_limits() -> None:
    assert SplitPlan.columns(2).page_count == 2
    assert SplitPlan.rows(3).page_count == 3
    grid = SplitPlan.grid(2, 2)
    assert grid.page_count == 4
    assert grid.grid_rows == 2 and grid.grid_cols == 2
    with pytest.raises(ValueError):
        SplitPlan.columns(1)
    with pytest.raises(ValueError):
        SplitPlan.grid(2, 3)


def test_crop_requires_meaningful_area() -> None:
    with pytest.raises(ValueError):
        CropPlan.rect([0.4, 0.4, 0.5, 0.5])
    corners = [[0.05, 0.05], [0.95, 0.05], [0.95, 0.95], [0.05, 0.95]]
    crop = CropPlan.quad(corners)
    assert crop.mode == "quad"
    with pytest.raises(ValueError):
        CropPlan.quad([[0.1, 0.1], [0.9, 0.9], [0.9, 0.1], [0.1, 0.9]])


def test_render_crop_rotation_split(settings, tmp_path) -> None:
    source = _page(tmp_path / "page.jpg")
    plan = EditPlan(
        rotation=180,
        crop=CropPlan.rect([0.05, 0.05, 0.95, 0.95]),
        split=SplitPlan.columns(2),
        enhance=EnhancePlan(contrast=1.2, sharpness=1.2),
    )
    pages = render_file_plan(source, plan, max_long_edge=1400)
    try:
        assert len(pages) == 2
        # 每页都比原图窄（裁剪 + 左右拆分）。
        assert all(page.width < 700 for page in pages)
    finally:
        for page in pages:
            page.close()


def test_zoom_original_follows_current_rotation(tmp_path) -> None:
    path = tmp_path / "quadrants.png"
    image = Image.new("RGB", (900, 1200), (0, 0, 0))
    quadrants = [
        ((0, 0, 450, 600), (255, 0, 0)),      # 原图左上
        ((450, 0, 900, 600), (0, 255, 0)),    # 原图右上
        ((0, 600, 450, 1200), (0, 0, 255)),   # 原图左下
        ((450, 600, 900, 1200), (255, 255, 0)),
    ]
    for (left, top, right, bottom), color in quadrants:
        image.paste(
            Image.new("RGB", (right - left, bottom - top), color), (left, top)
        )
    image.save(path)

    data, _mime, _meta = zoom_region(
        path,
        EditPlan(rotation=90),
        region=[0.0, 0.0, 0.5, 0.5],
        source="original",
    )
    crop = Image.open(io.BytesIO(base64.b64decode(data))).convert("RGB")
    red, green, blue = crop.getpixel((crop.width // 2, crop.height // 2))
    # 顺时针转 90° 后，画面左上角来自原图左下角（蓝色）。
    assert blue > 200 and red < 80 and green < 80


def test_zoom_region_validates_page(settings, tmp_path) -> None:
    source = _page(tmp_path / "page.jpg")
    data, mime, meta = zoom_region(
        source, EditPlan(), region=[0.1, 0.1, 0.4, 0.4], source="original"
    )
    assert data
    assert mime == "image/jpeg"
    assert meta["source"] == "original"
    with pytest.raises(ValueError):
        zoom_region(
            source,
            EditPlan(),
            region=[0.1, 0.1, 0.4, 0.4],
            source="current",
            page=2,
        )


def test_render_manual_corners(settings, tmp_path) -> None:
    source = _page(tmp_path / "page.jpg")
    corners = [[0.06, 0.05], [0.94, 0.05], [0.94, 0.95], [0.06, 0.95]]
    pages = render_file_plan(
        source,
        EditPlan(enhance=EnhancePlan(contrast=1.1)),
        manual_corners=corners,
        max_long_edge=1200,
    )
    try:
        assert len(pages) == 1
        assert pages[0].width < 900
        assert pages[0].height < 1300
    finally:
        for page in pages:
            page.close()


def test_effective_plan_manual_overrides() -> None:
    ai = ImageAIResult(
        status="ready",
        verdict="printable",
        plan=EditPlan(
            rotation=90,
            crop=CropPlan.rect([0.05, 0.05, 0.95, 0.95]),
            split=SplitPlan.columns(2),
        ),
    )
    meta = {"image_ai": ai.to_dict()}

    effective = resolve_effective_plan(meta)
    assert effective.page_count == 2
    assert effective.rotation == 90

    original = resolve_effective_plan(
        {**meta, "image_adjustment": {"mode": "original"}}
    )
    assert original.original is True
    assert original.page_count == 1
    assert original.actions == ["按原图打印"]

    no_split = resolve_effective_plan(
        {**meta, "image_adjustment": {"split": "never"}}
    )
    assert no_split.page_count == 1

    rotated = resolve_effective_plan(
        {**meta, "image_adjustment": {"rotation": 180}}
    )
    assert rotated.rotation == 180

    manual = resolve_effective_plan(
        {
            **meta,
            "image_adjustment": {
                "corners": [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]
            },
        }
    )
    assert manual.manual_corners is not None
    assert manual.plan.crop.active is False


def test_clean_and_other_force_identity_plan() -> None:
    for verdict in ("clean", "other", "unreadable", "uncertain"):
        ai = ImageAIResult(
            status="rejected" if verdict == "other" else "ready",
            verdict=verdict,
            plan=EditPlan(split=SplitPlan.columns(2)),
        )
        effective = resolve_effective_plan({"image_ai": ai.to_dict()})
        assert effective.plan.is_identity
        assert effective.page_count == 1

    other = ImageAIResult(status="rejected", verdict="other")
    assert other.hidden is True
    unknown = ImageAIResult(status="failed")
    assert unknown.needs_attention is True


def test_corners_may_extend_outside_photo() -> None:
    # 纸边被照片边框截断时，四角允许略超出 0~1；超出 35% 才拒绝。
    corners = [[-0.05, -0.03], [1.04, 0.02], [1.03, 1.02], [-0.02, 1.05]]
    normalized = normalize_corners(corners)
    assert normalized == corners
    assert normalize_corners([[-0.4, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]) is None


def test_out_of_frame_crop_fills_white(settings, tmp_path) -> None:
    # 画面外的部分填白，而不是把照片边缘的深色桌面 replicate 进来。
    path = _page(tmp_path / "out-of-frame.jpg", width=400, height=560)
    plan = EditPlan(
        crop=CropPlan.quad(
            [
                [-0.05, -0.05],
                [1.05, -0.05],
                [1.05, 1.05],
                [-0.05, 1.05],
            ]
        )
    )
    pages = render_file_plan(path, plan)
    assert pages
    image = pages[0]
    try:
        corner = image.getpixel((2, 2))
        assert min(corner) >= 240
    finally:
        for page in pages:
            page.close()


def test_erasures_apply_per_page_and_clear_on_crop() -> None:
    plan = EditPlan(
        split=SplitPlan.columns(2),
        erasures=ErasePlan(
            regions=(EraserRegion.create(2, [0.0, 0.0, 0.5, 0.5]),)
        ),
    )
    assert plan.erasures.active
    assert plan.actions()[-1] == "擦除 1 处"
    # 增强不改变页内几何，擦除保留。
    assert plan.with_enhance(EnhancePlan(contrast=1.2)).erasures.active
    # 裁剪/拆页/旋转会改变页面坐标，按页擦除必须清掉。
    assert not plan.with_crop(CropPlan.rect([0.1, 0.1, 0.9, 0.9])).erasures.active
    assert not plan.with_split(SplitPlan.columns(3)).erasures.active
    assert not plan.with_rotation(90).erasures.active


def test_erase_render_fills_white_on_target_page(settings, tmp_path) -> None:
    path = _page(tmp_path / "erase.jpg", width=600, height=800)
    plan = EditPlan(
        split=SplitPlan.columns(2),
        erasures=ErasePlan(
            regions=(EraserRegion.create(2, [0.0, 0.0, 0.5, 0.5]),)
        ),
    )
    pages = render_file_plan(path, plan)
    try:
        # 左页保持原样（深色边框），右页左上角被擦成白色。
        assert min(pages[0].getpixel((1, 1))) < 100
        assert min(pages[1].getpixel((1, 1))) >= 250
    finally:
        for page in pages:
            page.close()


def test_crop_edge_warning_detects_text_near_line(settings, tmp_path) -> None:
    path = tmp_path / "edge-warning.jpg"
    image = Image.new("RGB", (1000, 1400), (250, 250, 248))
    draw = ImageDraw.Draw(image)
    for y in range(200, 1200, 80):
        draw.rectangle((730, y, 780, y + 40), fill=(20, 20, 20))
    image.save(path, quality=92)
    image.close()
    plan = EditPlan(crop=CropPlan.rect([0.0, 0.0, 0.75, 1.0]))
    warnings = crop_edge_text_warnings(path, plan)
    assert any("右边" in item for item in warnings), warnings


def test_revision_changes_with_plan() -> None:
    first = ai_revision("abc", {"image_ai": {"version": 1, "status": "queued"}})
    second = ai_revision(
        "abc",
        {
            "image_ai": ImageAIResult(
                status="ready",
                verdict="printable",
                plan=EditPlan(split=SplitPlan.columns(2)),
            ).to_dict()
        },
    )
    assert first != second


def test_crop_edge_stats_reports_local_edge(tmp_path) -> None:
    """线外有连续黑边时，报告局部边缘偏移，而不是让模型用橡皮描边。"""
    path = tmp_path / "edge-stats.jpg"
    image = Image.new("RGB", (900, 1200), (245, 245, 243))
    draw = ImageDraw.Draw(image)
    # 纸面是浅色；右侧裁剪线（0.88≈792px）外面有一条连续黑色纸边。
    draw.rectangle((795, 150, 806, 1050), fill=(18, 18, 20))
    image.save(path, quality=95)
    image.close()

    plan = EditPlan(crop=CropPlan.rect([0.05, 0.08, 0.88, 0.92]))
    stats = {item["side"]: item for item in crop_edge_stats(path, plan)}
    right = stats["right"]
    assert right["edge_offset"] > 0
    assert "边缘" in right["suggest"]
    suggested = suggest_corners_from_stats(plan, list(stats.values()))
    assert suggested is not None
    assert suggested[1][0] > 0.88


def test_crop_edge_offset_uses_normal_axis_not_min_side(tmp_path) -> None:
    """竖图上/下边的偏移要按高度归一化，不能按 min(w,h)。

    旧实现把像素偏移除以 min(宽,高)，在 1000×2000 的竖图上会把上下边的
    建议量放大 2 倍：检测到内侧 40px 的边，却建议移动 80px，越裁越往里。
    """
    path = tmp_path / "portrait-edge.jpg"
    image = Image.new("RGB", (1000, 2000), (250, 250, 248))
    draw = ImageDraw.Draw(image)
    # 纸面内有一条强横线，中心 y=400；裁剪上边在 y=360，差 40px（向内）。
    draw.rectangle((0, 390, 1000, 410), fill=(18, 18, 20))
    image.save(path, quality=95)
    image.close()

    plan = EditPlan(crop=CropPlan.rect([0.1, 0.18, 0.9, 0.9]))
    stats = {item["side"]: item for item in crop_edge_stats(path, plan)}
    top = stats["top"]

    assert top["stable"] is True
    # 40px / 2000 = 0.02；旧实现会返回约 0.0325（40px / min=1000 的量级）。
    assert top["edge_offset"] == pytest.approx(-0.02, abs=0.004)
    suggested = suggest_corners_from_stats(plan, list(stats.values()))
    assert suggested is not None
    # 建议上边应落在检测到的边缘附近（约 392px → 0.196），
    # 而不是旧实现的 0.2125（425px，越过边缘继续向内切）。
    assert suggested[0][1] == pytest.approx(0.196, abs=0.005)
    assert suggested[0][1] < 0.205


def test_revision_ignores_activity() -> None:
    """进度文案每分钟都会变，但不能让预览缓存/前端刷新跟着抖动。"""
    ai = ImageAIResult(
        status="optimizing", verdict="printable", activity="正在裁剪纸边…"
    )
    first = ai_revision("abc", {"image_ai": ai.to_dict()})
    ai.activity = "正在增强清晰度…"
    second = ai_revision("abc", {"image_ai": ai.to_dict()})
    assert first == second


def test_needs_attention_ignores_routine_warnings() -> None:
    """流程提示和“以后可重拍”的普通建议不应点亮黄色叹号。"""
    routine = ImageAIResult(
        status="ready",
        verdict="printable",
        warnings=[
            "裁剪后还没有检查四角，建议在预览里确认没有切字。",
            "第3行字迹较淡，建议对着原件核对。",
        ],
    )
    assert routine.needs_attention is False
    routine.attention = True
    assert routine.needs_attention is True

    assert ImageAIResult(status="ready", verdict="uncertain").needs_attention is True
    assert ImageAIResult(status="failed", verdict="printable").needs_attention is True


def test_page_plans_roundtrip_and_effective() -> None:
    parent = EditPlan(rotation=270, split=SplitPlan.columns(2, [0.5]))
    ai = ImageAIResult(
        status="ready",
        verdict="printable",
        plan=parent,
        summary="拆成两页",
        pages=[
            PageAIResult(
                index=1,
                plan=EditPlan(crop=CropPlan.rect([0.1, 0.1, 0.9, 0.9])),
                summary="第1页整理",
            ),
            PageAIResult(
                index=2,
                plan=EditPlan(deskew=-2.0),
                summary="第2页整理",
            ),
        ],
    )
    restored = ImageAIResult.from_dict(ai.to_dict())
    assert restored is not None
    assert [page.index for page in restored.pages] == [1, 2]
    assert restored.page_plan(2) is not None
    assert restored.page_plan(2).deskew == -2.0

    effective = resolve_effective_plan({"image_ai": ai.to_dict()})
    assert effective.page_count == 2
    assert len(effective.page_plans) == 2
    assert effective.page_plan(2) is not None
    assert effective.page_plan(2).deskew == -2.0
    assert any("第2页" in action for action in effective.actions)

    # 用户手动改方向后，页内坐标失效，逐页计划必须退回全局计划。
    manual = resolve_effective_plan(
        {
            "image_ai": ai.to_dict(),
            "image_adjustment": {"rotation": 90},
        }
    )
    assert manual.page_plans == ()
    assert manual.rotation == 90


def test_render_image_pages_isolates_each_page_crop(tmp_path) -> None:
    """第1页的裁剪不能移动第2页的内容，反之亦然。"""
    path = tmp_path / "spread.jpg"
    image = Image.new("RGB", (400, 200), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    # 左页最左侧、右页最右侧各有一条黑边；各自裁掉，互不影响。
    draw.rectangle((0, 0, 39, 200), fill=(0, 0, 0))
    draw.rectangle((361, 0, 400, 200), fill=(0, 0, 0))
    image.save(path, quality=95)

    parent = EditPlan(split=SplitPlan.columns(2, [0.5]))
    page_plans = [
        EditPlan(crop=CropPlan.rect([0.2, 0.0, 1.0, 1.0])),
        EditPlan(crop=CropPlan.rect([0.0, 0.0, 0.8, 1.0])),
    ]
    pages = render_image_pages(path, parent, page_plans)
    try:
        assert len(pages) == 2
        assert pages[0].size == (160, 200)
        assert pages[1].size == (160, 200)
        # 第1页左侧的黑边被裁掉，右侧（中缝）仍是白色。
        assert pages[0].getpixel((0, 100))[0] > 240
        assert pages[0].getpixel((159, 100))[0] > 240
        # 第2页右侧的黑边被裁掉，左侧不受第1页裁剪影响。
        assert pages[1].getpixel((159, 100))[0] > 240
    finally:
        for page in pages:
            page.close()


def test_page_overscan_roundtrip_and_legacy_default() -> None:
    plan = EditPlan(split=SplitPlan.columns(2), page_overscan=0.03)
    restored = EditPlan.from_dict(plan.to_dict())
    assert restored.page_overscan == 0.03
    # 旧记录没有这个字段：默认 0，继续走原来的紧切路径。
    legacy = EditPlan.from_dict({"rotation": 0, "split": {"mode": "columns", "pages": 2}})
    assert legacy.page_overscan == 0.0


def test_render_layout_page_sources_adds_margin_without_precrop(tmp_path) -> None:
    """拆页 source 必须带安全边距，但不能预先裁掉右页最右侧内容。"""
    path = tmp_path / "spread.jpg"
    image = Image.new("RGB", (400, 200), (35, 35, 40))
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 10, 195, 190), fill=(250, 250, 248))
    draw.rectangle((205, 10, 390, 190), fill=(250, 250, 248))
    # 右页最右侧的贴边内容
    draw.rectangle((375, 50, 389, 150), fill=(0, 0, 0))
    image.save(path, quality=95)

    parent = EditPlan(
        split=SplitPlan.columns(2, [0.5]), page_overscan=0.03
    )
    pages = render_layout_page_sources(path, parent)
    try:
        assert len(pages) == 2
        # 200px 半页 + 3%*200 ≈ 6px 边距；两侧贴近照片边界时会被裁到 0/400。
        assert pages[0].width == 206
        assert pages[1].width == 206
        # 右页 source 必须包含 x=375..389 的贴边内容（不预裁）
        source = pages[1].convert("L")
        try:
            dark = sum(
                1
                for value in source.crop((181, 50, 196, 150)).tobytes()
                if value < 40
            )
        finally:
            source.close()
        assert dark > 100
    finally:
        for page in pages:
            page.close()


def test_render_layout_page_sources_pads_around_crop_boundary(tmp_path) -> None:
    """版面有粗裁时，拆页缝两侧仍然保留安全边距。"""
    path = tmp_path / "cropped-spread.jpg"
    image = Image.new("RGB", (400, 200), (35, 35, 40))
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 10, 195, 190), fill=(250, 250, 248))
    draw.rectangle((205, 10, 390, 190), fill=(250, 250, 248))
    # 中缝左侧的贴边内容，只有 page 2 的外扩边距能把它带进来。
    draw.rectangle((183, 50, 195, 150), fill=(0, 0, 0))
    image.save(path, quality=95)

    parent = EditPlan(
        crop=CropPlan.rect([0.02, 0.02, 0.98, 0.98]),
        split=SplitPlan.columns(2, [0.5]),
        page_overscan=0.05,
    )
    pages = render_layout_page_sources(path, parent)
    try:
        assert len(pages) == 2
        # 裁剪后宽 384；半页 192，5% 外扩约 10px。
        assert pages[0].width == 202
        assert pages[1].width == 202
        # page 2 左侧 10px 来自裁剪后的中缝左侧，应包含那段黑线。
        source = pages[1].convert("L")
        try:
            dark = sum(
                1
                for value in source.crop((0, 40, 10, 160)).tobytes()
                if value < 40
            )
        finally:
            source.close()
        assert dark > 100
    finally:
        for page in pages:
            page.close()


def test_page_plans_preserve_right_edge_on_final_render(tmp_path) -> None:
    """页 Agent 自己设四角后，最终页不能丢掉右页最右侧内容。"""
    path = tmp_path / "spread.jpg"
    image = Image.new("RGB", (400, 200), (35, 35, 40))
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 10, 195, 190), fill=(250, 250, 248))
    draw.rectangle((205, 10, 390, 190), fill=(250, 250, 248))
    draw.rectangle((375, 50, 389, 150), fill=(0, 0, 0))
    image.save(path, quality=95)

    parent = EditPlan(
        split=SplitPlan.columns(2, [0.5]), page_overscan=0.03
    )
    # 两个 page source 分别是 0..206 和 194..400；下面是纸面 bbox 在各自
    # source 内的归一化坐标，完全由“每页自己设四角”产生。
    page_plans = [
        EditPlan(crop=CropPlan.rect([0.0485, 0.05, 0.9466, 0.95])),
        EditPlan(crop=CropPlan.rect([0.0534, 0.05, 0.9515, 0.95])),
    ]

    rendered = render_image_pages(path, parent, page_plans)
    try:
        assert len(rendered) == 2
        assert rendered[0].size == (185, 180)
        assert rendered[1].size == (185, 180)
        right = rendered[1].convert("L")
        try:
            dark = sum(
                1
                for value in right.crop((165, 40, 185, 140)).tobytes()
                if value < 40
            )
        finally:
            right.close()
        assert dark > 100
    finally:
        for page in rendered:
            page.close()


def test_manual_corners_keep_ai_enhancement() -> None:
    """手动四角只覆盖几何，不能把逐页 AI 的增强也静默丢掉。"""
    ai = ImageAIResult(
        status="ready",
        verdict="printable",
        plan=EditPlan(),
        pages=[
            PageAIResult(
                index=1,
                plan=EditPlan(
                    enhance=EnhancePlan(
                        contrast=1.15,
                        sharpness=1.1,
                        brightness=1.0,
                        white_background=True,
                        deshadow=True,
                    )
                ),
            )
        ],
    )
    meta = {
        "image_adjustment": {
            "mode": "auto",
            "crop": "auto",
            "split": "auto",
            "corners": [
                [0.1, 0.1],
                [0.9, 0.1],
                [0.9, 0.9],
                [0.1, 0.9],
            ],
        },
        "image_ai": ai.to_dict(),
    }

    effective = resolve_effective_plan(meta)

    assert effective.manual_corners
    assert effective.page_plans == ()
    assert effective.plan.enhance.active
