"""Agent 编辑计划的本地渲染、度量与视觉工具。

这里不调用模型，只负责把 :class:`EditPlan` 确定性地应用到原图，并生成
给 Agent 看的预览/局部图。预览、打印、Agent 自己看到的画面都走同一套
渲染代码，保证“看到的”和“打出来的”一致。
"""

from __future__ import annotations

import base64
import io
import logging
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageEnhance

from app.imagepipe.adjust import _enhance_photo, _normalize_document, _warp_page
from app.imagepipe.analysis import PageQuad, _frame_paper_ratio
from app.imagepipe.edit_plan import (
    CropPlan,
    EditPlan,
    EnhancePlan,
    ErasePlan,
    SplitPlan,
    corners_bbox,
)
from app.imagepipe.enhance import open_image, resize_long_edge

try:  # OpenCV 是正式依赖；缺失时退化为 Pillow 处理。
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover
    cv2 = None  # type: ignore[assignment]
    np = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

# 裁剪边稳定性：沿边采样后，强梯度偏移的一致率/离散度。
# 证据不一致时 edge_offset 可能来自阴影/邻页/文字，不能作为移动目标。
_EDGE_SUPPORT_TOLERANCE = 0.012
_EDGE_MIN_SUPPORT = 0.6
_EDGE_MAX_SPREAD = 0.015
# 与 Agent 的验收阈值一致：小于这个量级的差别不值得再移动。
_EDGE_OFFSET_TOLERANCE = 0.008


def _rotate_clockwise(image: Image.Image, degrees: int) -> Image.Image:
    if degrees % 360 == 0:
        return image
    # PIL 正角度为逆时针；用户/Agent 语义是顺时针。
    return image.rotate(
        -(degrees % 360), expand=True, resample=Image.Resampling.BICUBIC
    )


def _deskew(image: Image.Image, angle: float) -> Image.Image:
    """小角度摆正；保留页面白边，不裁到文字外框。"""
    if abs(angle) < 0.05:
        return image
    fill = (255, 255, 255) if image.mode == "RGB" else 255
    return image.rotate(
        -float(angle),
        expand=True,
        resample=Image.Resampling.BICUBIC,
        fillcolor=fill,
    )


def _crop_rect(image: Image.Image, box: tuple[float, float, float, float]) -> Image.Image:
    width, height = image.size
    x0, y0, x1, y1 = box
    left = max(0, min(width - 1, int(round(x0 * width))))
    top = max(0, min(height - 1, int(round(y0 * height))))
    right = max(left + 1, min(width, int(round(x1 * width))))
    bottom = max(top + 1, min(height, int(round(y1 * height))))
    return image.crop((left, top, right, bottom))


def _crop_quad(image: Image.Image, corners: tuple[tuple[float, float], ...]) -> Image.Image:
    points = [[float(x), float(y)] for x, y in corners]
    quad = PageQuad(
        points=points,
        confidence=1.0,
        angle=0.0,
        area_ratio=1.0,
        perspective=0.0,
    )
    return _warp_page(image, quad, max(image.size))


def _split_positions(ratios: tuple[float, ...] | None, pages: int) -> list[float]:
    if ratios and len(ratios) == pages - 1:
        return [float(item) for item in ratios]
    return [index / pages for index in range(1, pages)]


def _split_boxes(
    width: int, height: int, split: SplitPlan
) -> list[tuple[int, int, int, int]]:
    """拆页后的原始像素框；单页时返回整图。"""
    if not split.active:
        return [(0, 0, width, height)]
    boxes: list[tuple[int, int, int, int]] = []
    if split.mode == "columns":
        points = [0.0, *_split_positions(split.ratios, split.pages), 1.0]
        for left, right in zip(points, points[1:], strict=False):
            boxes.append(
                (
                    int(round(left * width)),
                    0,
                    max(1, int(round(right * width))),
                    height,
                )
            )
        return boxes
    if split.mode == "rows":
        points = [0.0, *_split_positions(split.ratios, split.pages), 1.0]
        for top, bottom in zip(points, points[1:], strict=False):
            boxes.append(
                (
                    0,
                    int(round(top * height)),
                    width,
                    max(1, int(round(bottom * height))),
                )
            )
        return boxes
    if split.mode == "grid":
        for row in range(split.grid_rows):
            for col in range(split.grid_cols):
                left = int(round(col / split.grid_cols * width))
                right = int(round((col + 1) / split.grid_cols * width))
                top = int(round(row / split.grid_rows * height))
                bottom = int(round((row + 1) / split.grid_rows * height))
                boxes.append(
                    (left, top, max(left + 1, right), max(top + 1, bottom))
                )
        return boxes
    return [(0, 0, width, height)]


def _split_pages(image: Image.Image, plan: Any) -> list[Image.Image]:
    return [
        image.crop(box)
        for box in _split_boxes(image.width, image.height, plan.split)
    ]


def _deshadow(image: Image.Image) -> Image.Image:
    """去掉纸张阴影/灰底，保留笔画；输出灰度。"""
    if cv2 is None or np is None:  # pragma: no cover
        return image
    gray = np.asarray(image.convert("L"))
    height, width = gray.shape[:2]
    if height < 16 or width < 16:
        return image
    scale = min(1.0, 640.0 / max(height, width))
    if scale < 1.0:
        small = cv2.resize(
            gray,
            (max(1, int(width * scale)), max(1, int(height * scale))),
            interpolation=cv2.INTER_AREA,
        )
    else:
        small = gray
    sigma = max(3.0, min(31.0, min(small.shape[:2]) * 0.05))
    background = cv2.GaussianBlur(small, (0, 0), sigma)
    background = cv2.resize(
        background, (width, height), interpolation=cv2.INTER_CUBIC
    )
    ratio = gray.astype("float32") / np.maximum(background.astype("float32"), 1.0)
    corrected = np.clip(ratio * 220.0, 0.0, 255.0)
    # 与原始灰度混合，减少文字边缘的光晕/双影；低分辨率图尤其明显。
    blended = np.clip(
        corrected * 0.7 + gray.astype("float32") * 0.3, 0.0, 255.0
    )
    return Image.fromarray(blended.astype("uint8"))


def paper_border_ratio(image: Image.Image) -> float:
    """四边“像纸”的最低比例；用于白底处理前的安全判断。"""
    if cv2 is None or np is None:  # pragma: no cover
        return 1.0
    array = np.asarray(image.convert("RGB"))
    gray = cv2.cvtColor(array, cv2.COLOR_RGB2GRAY)
    hsv = cv2.cvtColor(array, cv2.COLOR_RGB2HSV)
    return float(_frame_paper_ratio(gray, hsv))


def _enhance_page(
    image: Image.Image, plan: EditPlan, *, low_res: bool = False
) -> Image.Image:
    enhance = plan.enhance
    page = image
    if enhance.white_background:
        if paper_border_ratio(page) < 0.45:
            # 边缘不是纸面时，强行白底会把背景压黑、把细字压糊；
            # 退化为轻度增强，保留原始笔画。
            page = _enhance_photo(page)
        else:
            page = _normalize_document(page, force=True)
    elif enhance.deshadow:
        page = _deshadow(page)
    # 低分辨率图限制增强幅度，避免锐化/对比度把压缩噪点放大成光晕；
    # 白底/去阴影本身不受此限制，否则微信照片打印会发灰。
    contrast = min(enhance.contrast, 1.25) if low_res else enhance.contrast
    sharpness = min(enhance.sharpness, 1.2) if low_res else enhance.sharpness
    brightness = (
        max(0.92, min(1.12, enhance.brightness)) if low_res else enhance.brightness
    )
    if abs(brightness - 1.0) > 0.01:
        page = ImageEnhance.Brightness(page).enhance(brightness)
    if abs(contrast - 1.0) > 0.01:
        page = ImageEnhance.Contrast(page).enhance(contrast)
    if abs(sharpness - 1.0) > 0.01:
        page = ImageEnhance.Sharpness(page).enhance(sharpness)
    return page


def _apply_erasures(
    image: Image.Image, erasures: Any, page: int
) -> Image.Image:
    """在最终页面上填白指定矩形；用于擦掉纸边黑边、键盘残留、污点。"""
    regions = erasures.for_page(page) if getattr(erasures, "active", False) else []
    if not regions:
        return image
    draw = ImageDraw.Draw(image)
    fill = 255 if image.mode == "L" else (255, 255, 255)
    width, height = image.size
    for region in regions:
        x0, y0, x1, y1 = region.box
        left = max(0, min(width - 1, int(round(x0 * width))))
        top = max(0, min(height - 1, int(round(y0 * height))))
        right = max(left + 1, min(width, int(round(x1 * width))))
        bottom = max(top + 1, min(height, int(round(y1 * height))))
        draw.rectangle((left, top, right - 1, bottom - 1), fill=fill)
    return image


def render_plan(
    source: Image.Image,
    plan: EditPlan,
    *,
    manual_corners: list[list[float]] | None = None,
    max_long_edge: int | None = None,
    grayscale: bool = False,
) -> list[Image.Image]:
    """按计划渲染出一页或多页；不负责 A4 画布。

    ``manual_corners`` 是用户手动四角（原图坐标），存在时先裁原图再旋转，
    与旧的图片检查单保持一致；否则按 Agent 计划“先旋转、再裁剪”。
    """
    image = source.convert("RGB")
    low_res = max(source.size) < 1500

    if manual_corners:
        try:
            image = _crop_quad(
                image,
                tuple((float(x), float(y)) for x, y in manual_corners),
            )
        except Exception:
            logger.exception("手动四角裁切失败，改用整张图片")
        image = _rotate_clockwise(image, plan.rotation)
    else:
        image = _rotate_clockwise(image, plan.rotation)
        if plan.crop.mode == "rect" and plan.crop.box is not None:
            image = _crop_rect(image, plan.crop.box)
        elif plan.crop.mode == "quad" and plan.crop.corners is not None:
            image = _crop_quad(image, plan.crop.corners)

    image = _deskew(image, plan.deskew)
    pages = _split_pages(image, plan)

    results: list[Image.Image] = []
    for index, page in enumerate(pages, start=1):
        # 擦除放在增强之前：先把纸边键盘/桌面残留盖成白色，白底检查
        # （paper_border_ratio）才能通过；否则模型只能拿到灰底结果。
        page = _apply_erasures(page, plan.erasures, index)
        try:
            page = _enhance_page(page, plan, low_res=low_res)
        except Exception:
            logger.exception("图片增强失败，改用原图")
        if max_long_edge is not None:
            page = resize_long_edge(page, max_long_edge)
        if grayscale:
            page = page.convert("L")
        results.append(page)
    return results


def render_file_plan(
    path: Path,
    plan: EditPlan,
    *,
    manual_corners: list[list[float]] | None = None,
    max_long_edge: int | None = None,
    grayscale: bool = False,
) -> list[Image.Image]:
    source = open_image(path)
    try:
        return render_plan(
            source,
            plan,
            manual_corners=manual_corners,
            max_long_edge=max_long_edge,
            grayscale=grayscale,
        )
    finally:
        source.close()


def _layout_only_plan(plan: EditPlan) -> EditPlan:
    """父计划只负责版面：方向、粗裁、拆页；细节交给每页自己的计划。"""
    return replace(
        plan,
        deskew=0.0,
        enhance=EnhancePlan(),
        erasures=ErasePlan(),
    )


def render_layout_page_sources(
    path: Path, plan: EditPlan
) -> list[Image.Image]:
    """生成每页 source。

    有 page_overscan 时：先按 rotation 摆正、应用版面裁剪/摆正，再按 split
    拆出页面区域，并把每页四周外扩 page_overscan，作为单页 Agent 的安全
    边距。外扩靠照片或裁剪框边缘时会被裁到画面内，因此那里可能没有边距。
    增强/擦除/细节裁剪由单页 Agent 在自己的 source 上完成。

    page_overscan=0 的旧计划继续走原来的紧切路径，保证已有记录和旧 page
    plan 的坐标不变。
    """
    overscan = max(0.0, min(0.1, float(plan.page_overscan)))
    if overscan <= 0:
        return render_file_plan(
            path,
            _layout_only_plan(plan),
            max_long_edge=None,
            grayscale=False,
        )

    source = open_image(path)
    owned: list[Image.Image] = [source]
    pages: list[Image.Image] = []
    try:
        image = _rotate_clockwise(source, plan.rotation)
        if image is not source:
            owned.append(image)
        if plan.crop.mode == "rect" and plan.crop.box is not None:
            cropped = _crop_rect(image, plan.crop.box)
            owned.append(cropped)
            image = cropped
        elif plan.crop.mode == "quad" and plan.crop.corners is not None:
            cropped = _crop_quad(image, plan.crop.corners)
            owned.append(cropped)
            image = cropped
        if abs(plan.deskew) >= 0.05:
            deskewed = _deskew(image, plan.deskew)
            if deskewed is not image:
                owned.append(deskewed)
                image = deskewed
        width, height = image.size
        for page_box in _split_boxes(width, height, plan.split):
            left, top, right, bottom = page_box
            pad_x = int(round((right - left) * overscan))
            pad_y = int(round((bottom - top) * overscan))
            padded = (
                max(0, left - pad_x),
                max(0, top - pad_y),
                min(width, right + pad_x),
                min(height, bottom + pad_y),
            )
            pages.append(image.crop(padded))
        return pages
    except Exception:
        for page in pages:
            page.close()
        raise
    finally:
        for item in reversed(owned):
            item.close()


def render_layout_pages(path: Path, plan: EditPlan) -> list[Image.Image]:
    """渲染父级版面计划的原始页（不摆正、不增强、不擦除）。"""
    return render_layout_page_sources(path, plan)


def render_image_pages(
    path: Path,
    plan: EditPlan,
    page_plans: Sequence[EditPlan] = (),
    *,
    manual_corners: list[list[float]] | None = None,
    max_long_edge: int | None = None,
    grayscale: bool = False,
    enhance: bool = True,
) -> list[Image.Image]:
    """渲染一张图片的最终页。

    - 没有逐页计划（旧记录/手动调整）时，完全走原来的全局计划；
    - 有逐页计划时，先按父计划切出原始页，再逐页应用该页自己的计划。
      单页的裁剪/摆正/增强只作用于这一页，不会反过来影响其他页。
    """
    if manual_corners is not None or not page_plans:
        effective = plan if enhance else replace(plan, enhance=EnhancePlan())
        return render_file_plan(
            path,
            effective,
            manual_corners=manual_corners,
            max_long_edge=max_long_edge,
            grayscale=grayscale,
        )

    base_pages = render_layout_page_sources(path, plan)
    base_closed = [False] * len(base_pages)
    results: list[Image.Image] = []
    try:
        for index, base in enumerate(base_pages):
            child = page_plans[index] if index < len(page_plans) else EditPlan()
            child = replace(child, split=SplitPlan())
            if not enhance:
                child = replace(child, enhance=EnhancePlan())
            page = base
            if not child.is_identity:
                rendered = render_plan(
                    base,
                    child,
                    max_long_edge=None,
                    grayscale=False,
                )
                page = rendered[0] if rendered else base
                for extra in rendered[1:]:
                    extra.close()
                if page is not base:
                    base.close()
                    base_closed[index] = True
            if max_long_edge is not None:
                resized = resize_long_edge(page, max_long_edge)
                if resized is not page:
                    page.close()
                    page = resized
            if grayscale:
                converted = page.convert("L")
                page.close()
                page = converted
            results.append(page)
            base_closed[index] = True
        return results
    except Exception:
        for page in results:
            page.close()
        raise
    finally:
        for index, base in enumerate(base_pages):
            if not base_closed[index]:
                base.close()


def measure_skew_deg(image: Image.Image) -> float | None:
    """估计“让文字行水平”的 set_deskew 角度（正=顺时针）。

    只给 Agent 一个可读的数字，不自动应用。做法是取画面里较长的近水平
    直线（文字行/横线），按长度加权取中位角度；找不到足够直线时返回 None。
    """
    if np is None or cv2 is None:  # pragma: no cover
        return None
    width, height = image.size
    if min(width, height) < 240:
        return None
    margin = int(min(width, height) * 0.03)
    gray = np.asarray(
        image.convert("L").crop(
            (margin, margin, width - margin, height - margin)
        )
    )
    scale = min(1.0, 900.0 / max(gray.shape[:2]))
    if scale < 1.0:
        gray = cv2.resize(
            gray,
            (max(1, int(gray.shape[1] * scale)), max(1, int(gray.shape[0] * scale))),
            interpolation=cv2.INTER_AREA,
        )
    edges = cv2.Canny(cv2.GaussianBlur(gray, (3, 3), 0), 50, 150)
    lines = cv2.HoughLinesP(
        edges,
        1,
        np.pi / 1800,
        threshold=40,
        minLineLength=max(30, int(gray.shape[1] * 0.10)),
        maxLineGap=max(4, int(gray.shape[1] * 0.01)),
    )
    if lines is None:
        return None
    weighted: list[tuple[float, float]] = []
    for x1, y1, x2, y2 in lines[:, 0]:
        length = float(np.hypot(x2 - x1, y2 - y1))
        angle = float(np.degrees(np.arctan2(y2 - y1, x2 - x1)))
        if abs(angle) <= 8.0:
            weighted.append((angle, length))
    if not weighted:
        return None
    weighted.sort()
    total = sum(length for _, length in weighted)
    if total < gray.shape[1] * 0.2:
        return None
    running = 0.0
    median = weighted[-1][0]
    for angle, length in weighted:
        running += length
        if running >= total / 2.0:
            median = angle
            break
    # Hough 的角度正方向是“向右下倾斜”；set_deskew 正角度是顺时针，
    # 因此抵消这个倾斜的建议值取反。
    suggestion = round(-median, 1)
    if abs(suggestion) < 0.25:
        return 0.0
    return suggestion


def measure_image(image: Image.Image) -> dict[str, float]:
    """给 Agent 的本地指标；只作参考，不参与自动决策。"""
    gray = np.asarray(image.convert("L")) if np is not None else None
    if gray is None:  # pragma: no cover
        return {}
    if cv2 is not None:
        sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    else:  # pragma: no cover
        sharpness = float(np.abs(np.diff(gray.astype("float32"), axis=0)).mean())
    metrics = {
        "width": int(image.width),
        "height": int(image.height),
        "sharpness": round(sharpness, 1),
        "brightness": round(float(gray.mean()), 1),
        "contrast": round(float(gray.std()), 1),
        "dark_ratio": round(float((gray < 64).mean()), 4),
    }
    skew = measure_skew_deg(image)
    if skew is not None:
        metrics["skew_deg"] = skew
    return metrics


def measure_pages(pages: list[Image.Image]) -> list[dict[str, float]]:
    return [measure_image(page) for page in pages]


def encode_image(
    image: Image.Image,
    *,
    format: str = "JPEG",
    quality: int = 92,
) -> tuple[str, str]:
    buffer = io.BytesIO()
    if format.upper() == "PNG":
        image.save(buffer, "PNG", optimize=False)
        mime = "image/png"
    else:
        image.convert("RGB").save(buffer, "JPEG", quality=quality)
        mime = "image/jpeg"
    return base64.b64encode(buffer.getvalue()).decode("ascii"), mime


def source_for_llm(path: Path, *, max_edge: int = 0) -> tuple[str, str]:
    """把原图交给视觉模型。

    用户明确允许发送原图。JPEG/PNG 且 EXIF 方向正常时直接发送原始字节；
    HEIC/WebP 等格式先按 EXIF 摆正再以全分辨率 JPEG 发送。
    ``max_edge`` 默认为 0（原图）；只有调用方显式配置上限时才缩放。
    """
    try:
        with Image.open(path) as probe:
            image_format = (probe.format or "").upper()
            exif = probe.getexif()
            orientation = int(exif.get(274, 1) or 1) if exif else 1
            original_size = probe.size
        if max_edge <= 0 and image_format in {"JPEG", "PNG"} and orientation == 1:
            mime = "image/jpeg" if image_format == "JPEG" else "image/png"
            return base64.b64encode(path.read_bytes()).decode("ascii"), mime
        if (
            max_edge > 0
            and image_format in {"JPEG", "PNG"}
            and orientation == 1
            and max(original_size) <= max_edge
        ):
            mime = "image/jpeg" if image_format == "JPEG" else "image/png"
            return base64.b64encode(path.read_bytes()).decode("ascii"), mime
    except Exception:
        logger.debug("读取原图格式失败，转为全分辨率 JPEG: %s", path, exc_info=True)

    image = open_image(path)
    try:
        if max_edge > 0 and max(image.size) > max_edge:
            image.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
        if image.mode not in {"RGB", "L"}:
            image = image.convert("RGB")
        buffer = io.BytesIO()
        if image.mode == "L":
            image.save(buffer, "PNG", optimize=False)
            mime = "image/png"
        else:
            image.save(buffer, "JPEG", quality=95)
            mime = "image/jpeg"
        return base64.b64encode(buffer.getvalue()).decode("ascii"), mime
    finally:
        image.close()


def crop_overlay_image(
    path: Path,
    plan: EditPlan,
    *,
    max_edge: int = 2000,
) -> Image.Image:
    """原图叠加当前裁剪线 + 0.1 网格，供 Agent 校准四角。

    坐标与 ``set_crop`` 一致：按当前旋转后的画面归一化 0~1。四角越界时
    四周补白，画面外的红线和角点也会画出来，避免模型把越界角误认为无效。
    """
    points = _plan_crop_points(plan)
    source, offset_x, offset_y, photo_w, photo_h, pixels = (
        _padded_oriented_source(path, plan, points)
    )
    try:
        scale = 1.0
        if max(source.size) > max_edge:
            scale = max_edge / max(source.size)
            source = source.resize(
                (
                    max(1, int(source.width * scale)),
                    max(1, int(source.height * scale)),
                ),
                Image.Resampling.LANCZOS,
            )
        canvas = source.convert("RGB")
        draw = ImageDraw.Draw(canvas)
        x0 = offset_x * scale
        y0 = offset_y * scale
        photo_x1 = (offset_x + photo_w) * scale
        photo_y1 = (offset_y + photo_h) * scale
        photo_w_scaled = photo_x1 - x0
        photo_h_scaled = photo_y1 - y0
        # 网格只画在照片上，白边区域不画，避免模型把白边当成纸面。
        for index in range(1, 10):
            x = int(x0 + photo_w_scaled * index / 10)
            y = int(y0 + photo_h_scaled * index / 10)
            draw.line((x, y0, x, photo_y1), fill=(205, 205, 205), width=1)
            draw.line((x0, y, photo_x1, y), fill=(205, 205, 205), width=1)
        for index in range(11):
            ratio = index / 10
            x = min(int(photo_x1) - 24, int(x0 + photo_w_scaled * ratio) + 2)
            y = min(int(photo_y1) - 12, int(y0 + photo_h_scaled * ratio) + 2)
            draw.text((x, int(y0) + 2), f"{ratio:.1f}", fill=(120, 120, 120))
            draw.text((int(x0) + 2, y), f"{ratio:.1f}", fill=(120, 120, 120))
        if len(pixels) == 4:
            scaled = [(px * scale, py * scale) for px, py in pixels]
            draw.line([*scaled, scaled[0]], fill=(230, 40, 30), width=4)
            for px, py in scaled:
                draw.ellipse(
                    (px - 6, py - 6, px + 6, py + 6),
                    outline=(230, 40, 30),
                    width=3,
                )
        return canvas
    finally:
        source.close()


def _oriented_source(path: Path, rotation: int) -> Image.Image:
    image = open_image(path)
    try:
        rotated = _rotate_clockwise(image, rotation)
        return rotated.copy() if rotated is image else rotated
    finally:
        image.close()


def _padded_oriented_source(
    path: Path, plan: EditPlan, points: list[tuple[float, float]]
) -> tuple[Image.Image, int, int, int, int, list[tuple[float, float]]]:
    """旋转后的原图；四角越界时四周补白，让画面外的红线也能画出来。

    返回 ``(图片, 图片左偏移, 图片上偏移, 照片宽, 照片高, 角点像素坐标)``。
    没有越界时返回原图、偏移 0、角点像素坐标。
    """
    source = _oriented_source(path, plan.rotation)
    width, height = source.size
    if not points:
        return source, 0, 0, width, height, []
    pixel_points = [(float(x) * width, float(y) * height) for x, y in points]
    left_over = max(0.0, -min(x for x, _ in pixel_points))
    right_over = max(0.0, max(x for x, _ in pixel_points) - width)
    top_over = max(0.0, -min(y for _, y in pixel_points))
    bottom_over = max(0.0, max(y for _, y in pixel_points) - height)
    if max(left_over, right_over, top_over, bottom_over) < 1.0:
        return source, 0, 0, width, height, pixel_points

    margin = 24
    pad_left = int(round(left_over)) + margin
    pad_right = int(round(right_over)) + margin
    pad_top = int(round(top_over)) + margin
    pad_bottom = int(round(bottom_over)) + margin
    canvas = Image.new(
        "RGB",
        (width + pad_left + pad_right, height + pad_top + pad_bottom),
        (255, 255, 255),
    )
    canvas.paste(source, (pad_left, pad_top))
    source.close()
    return (
        canvas,
        pad_left,
        pad_top,
        width,
        height,
        [(x + pad_left, y + pad_top) for x, y in pixel_points],
    )


def _plan_crop_points(plan: EditPlan) -> list[tuple[float, float]]:
    if plan.crop.mode == "rect" and plan.crop.box is not None:
        x0, y0, x1, y1 = plan.crop.box
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    if plan.crop.mode == "quad" and plan.crop.corners is not None:
        return [(float(x), float(y)) for x, y in plan.crop.corners]
    return []


def textlike_components(image: Image.Image) -> int:
    """粗略统计“文字状小笔画”连通域；黑边/键盘通常是一整块，会被排除。"""
    if cv2 is None or np is None:  # pragma: no cover
        return 0
    gray = np.asarray(image.convert("L"))
    height, width = gray.shape[:2]
    if height < 8 or width < 8:
        return 0
    scale = min(1.0, 800.0 / max(height, width))
    if scale < 1.0:
        gray = cv2.resize(
            gray,
            (max(1, int(width * scale)), max(1, int(height * scale))),
            interpolation=cv2.INTER_AREA,
        )
    height, width = gray.shape[:2]
    _, mask = cv2.threshold(
        gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU
    )
    count, _labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    found = 0
    for index in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[index])
        del x, y
        if area < 8:
            continue
        if w < 2 or h < 5:
            continue
        # 整条黑边/键盘：宽或高接近画面，或面积过大，不算文字。
        if w > width * 0.8 or h > height * 0.8:
            continue
        if area > width * height * 0.2:
            continue
        found += 1
    return found


def crop_edge_text_warnings(
    path: Path, plan: EditPlan, *, min_components: int = 1
) -> list[str]:
    """检查文字/笔画是否真的横跨裁剪线，返回给 Agent 的警告。

    旧做法是“裁剪线附近有笔画就报警”，纸边贴边时会大量误报，逼模型把
    裁剪线往纸内缩。这里改成：只有同一个文字状连通域同时出现在裁剪线
    内、外两侧，才算“切字”。纸边在画面外时，线外没有像素，不会误报。
    """
    if cv2 is None or np is None:  # pragma: no cover
        return []
    points = _plan_crop_points(plan)
    if len(points) != 4:
        return []
    image, _ox, _oy, _pw, _ph, pixels = _padded_oriented_source(
        path, plan, points
    )
    try:
        if len(pixels) != 4:
            return []
        scale = min(1.0, 1600.0 / max(image.width, image.height))
        work = image.convert("RGB")
        if scale < 1.0:
            work = work.resize(
                (
                    max(1, int(image.width * scale)),
                    max(1, int(image.height * scale)),
                ),
                Image.Resampling.LANCZOS,
            )
        width, height = work.size
        scaled_points = [(px * scale, py * scale) for px, py in pixels]
        inside = np.zeros((height, width), np.uint8)
        polygon = np.array(
            [[int(round(x)), int(round(y))] for x, y in scaled_points],
            dtype=np.int32,
        )
        cv2.fillPoly(inside, [polygon], 255)
        gray = cv2.cvtColor(np.asarray(work), cv2.COLOR_RGB2GRAY)
        _threshold, ink = cv2.threshold(
            gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU
        )
        count, labels, stats, centroids = cv2.connectedComponentsWithStats(
            ink, 8
        )
        total = height * width
        side_lines = []
        for end, side in ((1, "上边"), (2, "右边"), (3, "下边"), (0, "左边")):
            start = (end - 1) % 4
            x1, y1 = scaled_points[start]
            x2, y2 = scaled_points[end]
            a, b = y1 - y2, x2 - x1
            norm = float(np.hypot(a, b))
            if norm < 1e-6:
                side_lines.append((side, 0.0, 0.0, 0.0))
                continue
            a, b = a / norm, b / norm
            c = -(a * x1 + b * y1)
            side_lines.append((side, a, b, c))
        crossings = {side: 0 for side, _a, _b, _c in side_lines}
        for index in range(1, count):
            x, y, w, h, area = (int(value) for value in stats[index])
            del x, y
            if area < 8 or w < 2 or h < 5:
                continue
            if w > width * 0.8 or h > height * 0.8:
                continue
            if area > total * 0.2:
                continue
            component = labels == index
            if not np.any(component & (inside > 0)):
                continue
            if not np.any(component & (inside == 0)):
                continue
            cx, cy = (float(value) for value in centroids[index])
            nearest_side = min(
                side_lines,
                key=lambda item: abs(item[1] * cx + item[2] * cy + item[3]),
            )[0]
            crossings[nearest_side] += 1
        warnings: list[str] = []
        for side, found in crossings.items():
            if found >= min_components:
                warnings.append(
                    f"{side}裁剪线横跨 {found} 处文字/笔画，"
                    "可能切到内容，请放大边带确认"
                )
        return warnings
    finally:
        work.close()
        image.close()


def crop_edge_stats(
    path: Path,
    plan: EditPlan,
    *,
    samples: int = 48,
    search_ratio: float = 0.05,
) -> list[dict[str, Any]]:
    """当前裁剪每条边的数值诊断：局部边缘偏移、内外亮度、一致率/稳定度。

    只沿当前裁剪边的法线做 1D 亮度剖面，找最近的强梯度（纸边/阴影/背景
    交界），不做全局纸面检测、不自动改计划。stable=false 表示这条边的
    强梯度不一致（可能是阴影/邻页/文字），此时 edge_offset 不应作为
    移动目标。

    关键点：不能简单地“外面黑就向外移”。纸面上方是黑键盘时，向外移会把
    键盘带进来；只有当局部梯度显示纸边在更外侧时才建议向外。
    """
    if cv2 is None or np is None:  # pragma: no cover
        return []
    points = _plan_crop_points(plan)
    if len(points) != 4:
        return []
    image = _oriented_source(path, plan.rotation)
    work = image.convert("L")
    original_work = work
    try:
        scale = min(1.0, 1600.0 / max(work.size))
        if scale < 1.0:
            work = work.resize(
                (
                    max(1, int(work.width * scale)),
                    max(1, int(work.height * scale)),
                ),
                Image.Resampling.LANCZOS,
            )
            original_work.close()
        gray = np.asarray(work, dtype=np.float32)
        height, width = gray.shape[:2]
        if height < 16 or width < 16:
            return []
        points_px = [(x * width, y * height) for x, y in points]
        centroid_x = sum(point[0] for point in points_px) / 4.0
        centroid_y = sum(point[1] for point in points_px) / 4.0
        base_search = max(4, int(min(width, height) * search_ratio))
        result: list[dict[str, Any]] = []
        for side, start_index, end_index in (
            ("top", 0, 1),
            ("right", 1, 2),
            ("bottom", 2, 3),
            ("left", 3, 0),
        ):
            p1 = points_px[start_index]
            p2 = points_px[end_index]
            dx, dy = p2[0] - p1[0], p2[1] - p1[1]
            length = float(np.hypot(dx, dy))
            if length < 1e-6:
                continue
            nx, ny = -dy / length, dx / length
            mid_x, mid_y = (p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0
            # 法线指向裁剪框外侧。
            if (mid_x - centroid_x) * nx + (mid_y - centroid_y) * ny < 0:
                nx, ny = -nx, -ny
            edge_offsets: list[float] = []
            edge_strengths: list[float] = []
            inside_brights: list[float] = []
            outside_brights: list[float] = []
            inside_darks: list[float] = []
            outside_darks: list[float] = []
            for index in range(1, samples + 1):
                ratio = 0.05 + 0.9 * index / (samples + 1)
                px = p1[0] + dx * ratio
                py = p1[1] + dy * ratio
                if not (1 <= px < width - 1 and 1 <= py < height - 1):
                    continue
                # 贴着画面边缘的裁剪边，外侧可搜索范围很小；按实际可用
                # 距离取非对称剖面，避免整条边因为越界而一个样本都取不到。
                outward_limit = 0
                while outward_limit < base_search:
                    x = int(round(px + nx * (outward_limit + 1)))
                    y = int(round(py + ny * (outward_limit + 1)))
                    if not (0 <= x < width and 0 <= y < height):
                        break
                    outward_limit += 1
                inward_limit = 0
                while inward_limit < base_search:
                    x = int(round(px - nx * (inward_limit + 1)))
                    y = int(round(py - ny * (inward_limit + 1)))
                    if not (0 <= x < width and 0 <= y < height):
                        break
                    inward_limit += 1
                if outward_limit + inward_limit < 8:
                    continue
                step = max(1, (outward_limit + inward_limit) // 32)
                offsets = list(
                    range(-inward_limit, outward_limit + 1, step)
                )
                values = [
                    float(
                        gray[
                            int(round(py + ny * offset)),
                            int(round(px + nx * offset)),
                        ]
                    )
                    for offset in offsets
                ]
                if len(values) < 8:
                    continue
                profile = np.asarray(values, dtype=np.float32)
                smooth = np.convolve(profile, np.ones(3) / 3.0, mode="same")
                gradient = np.abs(np.diff(smooth))
                if gradient.size < 3:
                    continue
                peak = int(np.argmax(gradient[1:-1]) + 1)
                strength = float(gradient[peak])
                if strength < 4.0:
                    continue
                # 归一化坐标的 x/y 轴尺度不同：把像素偏移换算成归一化
                # 线偏移时，必须用这条边法线的像素长度，而不是 min(w,h)。
                # 否则竖图的上/下边会按宽高比放大建议量，越裁越往里。
                normal_scale = float(np.hypot(nx * width, ny * height))
                edge_offsets.append(offsets[peak] / max(1.0, normal_scale))
                edge_strengths.append(strength)
                third = max(1, len(profile) // 3)
                inside = float(np.mean(profile[:third]))
                outside = float(np.mean(profile[-third:]))
                inside_brights.append(inside)
                outside_brights.append(outside)
                mid = (max(inside, outside) + min(inside, outside)) / 2.0
                inside_darks.append(float((profile[:third] < mid).mean()))
                outside_darks.append(float((profile[-third:] < mid).mean()))
            if not edge_offsets:
                result.append(
                    {
                        "side": side,
                        "position": round(
                            (
                                (p1[1] + p2[1]) / 2.0 / height
                                if side in {"top", "bottom"}
                                else (p1[0] + p2[0]) / 2.0 / width
                            ),
                            4,
                        ),
                        "samples": 0,
                        "support": 0.0,
                        "offset_spread": None,
                        "stable": False,
                        "suggest": "这条边附近没有明显边缘；按 show_crop 图判断",
                    }
                )
                continue
            offsets_array = np.asarray(edge_offsets, dtype=np.float32)
            edge_offset = float(np.median(offsets_array))
            # 一致率/离散度：同一条边上 48 个采样点如果指向不同的强梯度
            # （阴影、邻页、印刷边框、文字），edge_offset 就是一个移动靶，
            # 不能作为“继续微调”的依据。把这件事直接告诉模型。
            deviation = np.abs(offsets_array - edge_offset)
            offset_spread = float(np.percentile(deviation, 90))
            support = float(np.mean(deviation <= _EDGE_SUPPORT_TOLERANCE))
            stable = bool(
                len(edge_offsets) >= 6
                and support >= _EDGE_MIN_SUPPORT
                and offset_spread <= _EDGE_MAX_SPREAD
            )
            edge_strength = float(np.median(edge_strengths))
            inside_bright = float(np.median(inside_brights))
            outside_bright = float(np.median(outside_brights))
            ink_inside = float(np.median(inside_darks))
            ink_outside = float(np.median(outside_darks))
            position = (
                (p1[1] + p2[1]) / 2.0 / height
                if side in {"top", "bottom"}
                else (p1[0] + p2[0]) / 2.0 / width
            )
            entry: dict[str, Any] = {
                "side": side,
                "position": round(position, 4),
                "edge_offset": round(edge_offset, 4),
                "edge_strength": round(edge_strength, 1),
                "inside_brightness": round(inside_bright, 1),
                "outside_brightness": round(outside_bright, 1),
                "ink_inside": round(ink_inside, 3),
                "ink_outside": round(ink_outside, 3),
                "samples": len(edge_offsets),
                "support": round(support, 2),
                "offset_spread": round(offset_spread, 4),
                "stable": stable,
            }
            if not stable:
                entry["suggest"] = (
                    "这条边的强梯度不一致"
                    f"（一致率 {support:.0%}，离散 {offset_spread:.3f}）："
                    "可能是阴影/邻页/印刷边框/文字，不要只按 edge_offset "
                    "移动；以 show_crop 预览和是否切字为准"
                )
            elif abs(edge_offset) < 0.008:
                entry["suggest"] = (
                    "局部强边缘与当前线基本重合"
                    f"（证据一致 {support:.0%}）；仍要看 show_crop 确认"
                    "它是纸边还是内容"
                )
            else:
                direction = "外" if edge_offset > 0 else "内"
                entry["suggest"] = (
                    f"最近的强边缘在当前线{direction}侧约 "
                    f"{abs(edge_offset):.3f}（证据一致 {support:.0%}）；"
                    "它可能是纸边、阴影或书壳，结合 show_crop 预览决定是否移动，"
                    "不要用 erase 描边"
                )
            result.append(entry)
        return result
    finally:
        work.close()
        image.close()


def suggest_corners_from_stats(
    plan: EditPlan, stats: list[dict[str, Any]]
) -> list[list[float]] | None:
    """按 edge_stats 的 edge_offset 平移四条边，给出可直接 set_crop 的候选四角。

    只做候选，不自动应用。stable=false 的边保持原位置，避免跟着
    阴影/邻页的移动靶来回改；没有稳定边需要移动时返回 None。
    """
    points = _plan_crop_points(plan)
    if len(points) != 4 or not stats:
        return None
    by_side = {item.get("side"): item for item in stats}
    centroid_x = sum(point[0] for point in points) / 4.0
    centroid_y = sum(point[1] for point in points) / 4.0
    lines: dict[str, tuple[float, float, float]] = {}
    moved = False
    for side, start, end in (
        ("top", 0, 1),
        ("right", 1, 2),
        ("bottom", 2, 3),
        ("left", 3, 0),
    ):
        p1, p2 = points[start], points[end]
        a = p1[1] - p2[1]
        b = p2[0] - p1[0]
        c = p1[0] * p2[1] - p2[0] * p1[1]
        norm = float(np.hypot(a, b)) if np is not None else 0.0
        if norm < 1e-9:
            return None
        a, b, c = a / norm, b / norm, c / norm
        mid_x, mid_y = (p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0
        if (mid_x - centroid_x) * a + (mid_y - centroid_y) * b < 0:
            a, b, c = -a, -b, -c
        entry = by_side.get(side, {})
        offset = float(entry.get("edge_offset") or 0.0)
        # 证据不一致的边不参与建议：否则那条边的“最近强边缘”会随着
        # 裁剪线移动而换目标，形成永远追不上的移动靶。
        if entry.get("stable", True) is False:
            offset = 0.0
        offset = max(-0.08, min(0.08, offset))
        # 小于验收阈值的差别不值得再动一次，避免 0.004~0.008 的微调抖动；
        # 四角已经在可接受范围内。
        if abs(offset) < _EDGE_OFFSET_TOLERANCE:
            offset = 0.0
        else:
            moved = True
        lines[side] = (a, b, c - offset)
    if not moved:
        return None
    corners: list[tuple[float, float]] = []
    for first, second in (
        ("left", "top"),
        ("top", "right"),
        ("right", "bottom"),
        ("bottom", "left"),
    ):
        a1, b1, c1 = lines[first]
        a2, b2, c2 = lines[second]
        det = a1 * b2 - a2 * b1
        if abs(det) < 1e-6:
            return None
        corners.append(
            (
                (b1 * c2 - b2 * c1) / det,
                (c1 * a2 - c2 * a1) / det,
            )
        )
    clamped = [
        (max(-0.35, min(1.35, x)), max(-0.35, min(1.35, y)))
        for x, y in corners
    ]
    # 面积/凸性用与 CropPlan 相同的规则校验；不合法就不给候选。
    area = 0.0
    for index, (x1, y1) in enumerate(clamped):
        x2, y2 = clamped[(index + 1) % 4]
        area += x1 * y2 - x2 * y1
    if abs(area) / 2.0 < 0.15:
        return None
    try:
        CropPlan.quad([[x, y] for x, y in clamped])
    except ValueError:
        return None
    return [[round(x, 4), round(y, 4)] for x, y in clamped]


def verify_crop_images(
    path: Path,
    plan: EditPlan,
    *,
    size: int = 512,
) -> list[tuple[str, str, str]]:
    """返回原图分辨率的裁剪检查图：四角 + 四条完整边带。

    只检查四角或四个边中点会漏掉“边中切字”：例如第 76 页右边缘在页面
    62% 高度处切掉一个“玩”字，而四角和边中点都正常。这里把左右边整条、
    上下边整条各做成一条带子，模型能看到边上任意位置的切字；四角单独
    拼成 2×2，仍是判断“四角是否贴住纸边”的主视图。
    """
    points = _plan_crop_points(plan)
    if len(points) != 4:
        raise ValueError("当前没有可验证的裁剪框")
    oriented, _offset_x, _offset_y, _photo_w, _photo_h, pixel_points = (
        _padded_oriented_source(path, plan, points)
    )
    try:
        width, height = oriented.size

        def _tile(
            left: int, top: int, right: int, bottom: int, label: str
        ) -> Image.Image:
            left = max(0, min(width - 1, left))
            top = max(0, min(height - 1, top))
            right = max(left + 1, min(width, right))
            bottom = max(top + 1, min(height, bottom))
            crop = oriented.crop((left, top, right, bottom)).convert("RGB")
            draw = ImageDraw.Draw(crop)
            # 画出整个裁剪多边形；PIL 会自动裁掉画布外的部分。
            local = [(x - left, y - top) for x, y in pixel_points]
            draw.line([*local, local[0]], fill=(230, 40, 30), width=3)
            draw.rectangle((0, 0, 68, 18), fill=(255, 255, 255))
            draw.text((4, 3), label, fill=(200, 30, 20))
            return crop

        # 1) 四角 2×2。
        corner_tiles: list[Image.Image] = []
        half = max(64, size // 2)
        for (px, py), label in zip(
            pixel_points, ["LT", "RT", "RB", "LB"], strict=False
        ):
            left = max(0, min(max(0, width - size), int(round(px - half))))
            top = max(0, min(max(0, height - size), int(round(py - half))))
            corner_tiles.append(
                _tile(left, top, left + size, top + size, label)
            )
        corner_montage = Image.new("RGB", (size * 2, size * 2), (255, 255, 255))
        for index, tile in enumerate(corner_tiles):
            corner_montage.paste(tile, ((index % 2) * size, (index // 2) * size))
            tile.close()
        corner_data, corner_mime = encode_image(
            corner_montage, format="JPEG", quality=92
        )
        corner_montage.close()

        # 2) 左右两条完整边带（全高），能覆盖边上任意高度的切字。
        band = max(160, size // 2)
        vertical_tiles: list[Image.Image] = []
        for edge, label in (([3, 0], "LEFT"), ([1, 2], "RIGHT")):
            xs = [pixel_points[index][0] for index in edge]
            center_x = sum(xs) / len(xs)
            vertical_tiles.append(
                _tile(
                    int(round(center_x - band)),
                    0,
                    int(round(center_x + band)),
                    height,
                    label,
                )
            )
        max_h = 2048
        vertical_scaled: list[Image.Image] = []
        for tile in vertical_tiles:
            if tile.height > max_h:
                ratio = max_h / tile.height
                vertical_scaled.append(
                    tile.resize(
                        (max(1, int(tile.width * ratio)), max_h),
                        Image.Resampling.LANCZOS,
                    )
                )
                tile.close()
            else:
                vertical_scaled.append(tile)
        vertical_width = sum(tile.width for tile in vertical_scaled)
        vertical_height = max(tile.height for tile in vertical_scaled)
        vertical_montage = Image.new(
            "RGB", (vertical_width, vertical_height), (255, 255, 255)
        )
        x_offset = 0
        for tile in vertical_scaled:
            vertical_montage.paste(tile, (x_offset, 0))
            x_offset += tile.width
            tile.close()
        vertical_data, vertical_mime = encode_image(
            vertical_montage, format="JPEG", quality=92
        )
        vertical_montage.close()

        # 3) 上下两条完整边带（全宽）。
        horizontal_tiles: list[Image.Image] = []
        for edge, label in (([0, 1], "TOP"), ([2, 3], "BOTTOM")):
            ys = [pixel_points[index][1] for index in edge]
            center_y = sum(ys) / len(ys)
            horizontal_tiles.append(
                _tile(
                    0,
                    int(round(center_y - band)),
                    width,
                    int(round(center_y + band)),
                    label,
                )
            )
        max_w = 2048
        horizontal_scaled: list[Image.Image] = []
        for tile in horizontal_tiles:
            if tile.width > max_w:
                ratio = max_w / tile.width
                horizontal_scaled.append(
                    tile.resize(
                        (max_w, max(1, int(tile.height * ratio))),
                        Image.Resampling.LANCZOS,
                    )
                )
                tile.close()
            else:
                horizontal_scaled.append(tile)
        horizontal_width = max(tile.width for tile in horizontal_scaled)
        horizontal_height = sum(tile.height for tile in horizontal_scaled)
        horizontal_montage = Image.new(
            "RGB", (horizontal_width, horizontal_height), (255, 255, 255)
        )
        y_offset = 0
        for tile in horizontal_scaled:
            horizontal_montage.paste(tile, (0, y_offset))
            y_offset += tile.height
            tile.close()
        horizontal_data, horizontal_mime = encode_image(
            horizontal_montage, format="JPEG", quality=92
        )
        horizontal_montage.close()

        return [
            ("裁剪四角（LT/RT/RB/LB）", corner_data, corner_mime),
            (
                "左右整条边检查（LEFT/RIGHT，红线是裁剪线）",
                vertical_data,
                vertical_mime,
            ),
            (
                "上下整条边检查（TOP/BOTTOM，红线是裁剪线）",
                horizontal_data,
                horizontal_mime,
            ),
        ]
    finally:
        oriented.close()


def zoom_region(
    path: Path,
    plan: EditPlan,
    *,
    region: list[float],
    source: str = "original",
    page: int = 1,
    max_px: int = 0,
) -> tuple[str, str, dict[str, float]]:
    """从原图或当前渲染结果取一块 1:1 局部图，用于看小字/笔画。"""
    if len(region) != 4:
        raise ValueError("局部区域必须是 [左,上,右,下]")
    x0, y0, x1, y1 = (float(item) for item in region)
    x0, x1 = sorted((max(0.0, min(1.0, x0)), max(0.0, min(1.0, x1))))
    y0, y1 = sorted((max(0.0, min(1.0, y0)), max(0.0, min(1.0, y1))))
    if x1 - x0 < 0.005 or y1 - y0 < 0.005:
        raise ValueError("局部区域太小")
    if source == "current":
        pages = render_file_plan(path, plan)
        if page < 1 or page > len(pages):
            for item in pages:
                item.close()
            raise ValueError(f"当前只有 {len(pages)} 页")
        image = pages[page - 1]
        for index, item in enumerate(pages):
            if index != page - 1:
                item.close()
    else:
        # region 始终按“当前旋转后的画面”归一化；original 只是不裁剪/不增强，
        # 方向必须和 Agent 正在调整的画面一致，否则看角会错位 90°。
        image = _oriented_source(path, plan.rotation)
    try:
        width, height = image.size
        box = (
            int(round(x0 * width)),
            int(round(y0 * height)),
            max(1, int(round(x1 * width))),
            max(1, int(round(y1 * height))),
        )
        crop = image.crop(box).convert("RGB")
        try:
            # 默认 0 = 不缩放；用户明确要求原图细节，只在调用方显式限制时缩放。
            if max_px > 0 and max(crop.size) > max_px:
                crop.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
            data, mime = encode_image(crop, format="JPEG", quality=95)
            meta = measure_image(crop)
            meta.update(
                {
                    "region": [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)],
                    "source": source,
                }
            )
            return data, mime, meta
        finally:
            crop.close()
    finally:
        image.close()


def plan_bbox(plan: EditPlan) -> tuple[float, float, float, float] | None:
    if plan.crop.mode == "rect" and plan.crop.box is not None:
        return plan.crop.box
    if plan.crop.mode == "quad" and plan.crop.corners is not None:
        return corners_bbox([[x, y] for x, y in plan.crop.corners])
    return None
