"""Agent 编辑计划的本地渲染、度量与视觉工具。

这里不调用模型，只负责把 :class:`EditPlan` 确定性地应用到原图，并生成
给 Agent 看的预览/局部图。预览、打印、Agent 自己看到的画面都走同一套
渲染代码，保证“看到的”和“打出来的”一致。
"""

from __future__ import annotations

import base64
import io
import logging
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageEnhance

from app.imagepipe.adjust import _enhance_photo, _normalize_document, _warp_page
from app.imagepipe.analysis import PageQuad, _frame_paper_ratio
from app.imagepipe.edit_plan import EditPlan, corners_bbox
from app.imagepipe.enhance import open_image, resize_long_edge

try:  # OpenCV 是正式依赖；缺失时退化为 Pillow 处理。
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover
    cv2 = None  # type: ignore[assignment]
    np = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)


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


def _split_pages(image: Image.Image, plan: Any) -> list[Image.Image]:
    split = plan.split
    if not split.active:
        return [image]
    width, height = image.size
    pages: list[Image.Image] = []
    if split.mode == "columns":
        points = [0.0, *_split_positions(split.ratios, split.pages), 1.0]
        for left, right in zip(points, points[1:], strict=False):
            pages.append(
                image.crop(
                    (
                        int(round(left * width)),
                        0,
                        max(1, int(round(right * width))),
                        height,
                    )
                )
            )
        return pages
    if split.mode == "rows":
        points = [0.0, *_split_positions(split.ratios, split.pages), 1.0]
        for top, bottom in zip(points, points[1:], strict=False):
            pages.append(
                image.crop(
                    (
                        0,
                        int(round(top * height)),
                        width,
                        max(1, int(round(bottom * height))),
                    )
                )
            )
        return pages
    if split.mode == "grid":
        for row in range(split.grid_rows):
            for col in range(split.grid_cols):
                left = int(round(col / split.grid_cols * width))
                right = int(round((col + 1) / split.grid_cols * width))
                top = int(round(row / split.grid_rows * height))
                bottom = int(round((row + 1) / split.grid_rows * height))
                pages.append(
                    image.crop((left, top, max(left + 1, right), max(top + 1, bottom)))
                )
        return pages
    return [image]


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
        try:
            page = _enhance_page(page, plan, low_res=low_res)
        except Exception:
            logger.exception("图片增强失败，改用原图")
        # 擦除在增强之后：白底/去阴影处理产生的黑边、残留也能一并盖掉。
        page = _apply_erasures(page, plan.erasures, index)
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


def measure_image(image: Image.Image) -> dict[str, float]:
    """给 Agent 的本地指标；只作参考，不参与自动决策。"""
    gray = np.asarray(image.convert("L")) if np is not None else None
    if gray is None:  # pragma: no cover
        return {}
    if cv2 is not None:
        sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    else:  # pragma: no cover
        sharpness = float(np.abs(np.diff(gray.astype("float32"), axis=0)).mean())
    return {
        "width": int(image.width),
        "height": int(image.height),
        "sharpness": round(sharpness, 1),
        "brightness": round(float(gray.mean()), 1),
        "contrast": round(float(gray.std()), 1),
        "dark_ratio": round(float((gray < 64).mean()), 4),
    }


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

    坐标与 ``set_crop`` 一致：按当前旋转后的画面归一化 0~1。
    """
    source = _oriented_source(path, plan.rotation)
    try:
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
        width, height = canvas.size
        for index in range(1, 10):
            x = int(width * index / 10)
            y = int(height * index / 10)
            draw.line((x, 0, x, height), fill=(205, 205, 205), width=1)
            draw.line((0, y, width, y), fill=(205, 205, 205), width=1)
        for index in range(11):
            ratio = index / 10
            x = min(width - 24, int(width * ratio) + 2)
            y = min(height - 12, int(height * ratio) + 2)
            draw.text((x, 2), f"{ratio:.1f}", fill=(120, 120, 120))
            draw.text((2, y), f"{ratio:.1f}", fill=(120, 120, 120))
        points = _plan_crop_points(plan)
        if len(points) == 4:
            pixels = [
                (float(x) * width, float(y) * height) for x, y in points
            ]
            draw.line([*pixels, pixels[0]], fill=(230, 40, 30), width=4)
            for px, py in pixels:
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


def _plan_crop_points(plan: EditPlan) -> list[tuple[float, float]]:
    if plan.crop.mode == "rect" and plan.crop.box is not None:
        x0, y0, x1, y1 = plan.crop.box
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    if plan.crop.mode == "quad" and plan.crop.corners is not None:
        return [(float(x), float(y)) for x, y in plan.crop.corners]
    return []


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
    oriented = _oriented_source(path, plan.rotation)
    try:
        width, height = oriented.size
        pixel_points = [(x * width, y * height) for x, y in points]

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
