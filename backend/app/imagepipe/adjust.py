"""旧版图片调整计划与通用渲染原语：旋转、透视裁纸、双页拆分、去阴影、A4 排版。

v0.7 起生产预览/打印使用 :mod:`app.imagepipe.edit_plan` 的 Agent 计划；
本模块保留透视裁切、白底归一、A4 合成等原语和旧测试，不再用本地规则
自动决定裁剪/拆分。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageEnhance, ImageOps

from app.config import Settings
from app.imagepipe.analysis import ImageReport, PageQuad
from app.imagepipe.enhance import open_image, resize_long_edge

try:  # OpenCV 是本项目的正式依赖；缺失时只做旋转/排版。
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover - 依赖缺失时的兜底
    cv2 = None  # type: ignore[assignment]
    np = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

A4_MM = (210.0, 297.0)


def _polygon_area(points: list[list[float]]) -> float:
    total = 0.0
    for index, (x1, y1) in enumerate(points):
        x2, y2 = points[(index + 1) % len(points)]
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


# 四角可以略微超出照片边框：纸边被画面边缘截断时，只有让透视四角落在
# 画面外，裁剪边才能与纸边对齐。超出部分在渲染时填白。
CORNER_MARGIN = 0.35


def normalize_corners(value: Any) -> list[list[float]] | None:
    """校验并规范化手动四角（归一化坐标，左上/右上/右下/左下）。

    允许任意凸四边形，不要求矩形；自交、凹形或面积过小的一律拒绝，
    避免透视变换把页面翻折。坐标允许超出 0~1（最多 ``CORNER_MARGIN``），
    用于纸边被照片边框截断的情况；渲染时画面外部分填白。
    """
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    points: list[list[float]] = []
    for item in value:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            return None
        try:
            x, y = float(item[0]), float(item[1])
        except (TypeError, ValueError):
            return None
        if not (
            -CORNER_MARGIN <= x <= 1.0 + CORNER_MARGIN
            and -CORNER_MARGIN <= y <= 1.0 + CORNER_MARGIN
        ):
            return None
        points.append([x, y])
    if _polygon_area(points) < 0.005:
        return None
    signs: list[float] = []
    for index in range(4):
        ax, ay = points[index]
        bx, by = points[(index + 1) % 4]
        cx, cy = points[(index + 2) % 4]
        signs.append((bx - ax) * (cy - by) - (by - ay) * (cx - bx))
    if not (
        all(sign > 1e-9 for sign in signs)
        or all(sign < -1e-9 for sign in signs)
    ):
        return None
    return points


@dataclass(frozen=True)
class ImageAdjustment:
    """用户对单张图片的覆盖设置；默认全部交给自动判断。"""

    mode: str = "auto"  # auto | original
    rotation: int = 0  # 0 | 90 | 180 | 270，顺时针
    crop: str = "auto"  # auto | none
    split: str = "auto"  # auto | always | never
    # 手动四角：归一化坐标，顺序为左上、右上、右下、左下；None 表示自动。
    corners: list[list[float]] | None = None

    @classmethod
    def from_meta(cls, meta: dict[str, Any] | None) -> ImageAdjustment:
        value = meta.get("image_adjustment") if meta else None
        if not isinstance(value, dict):
            return cls()
        mode = value.get("mode") if value.get("mode") in {"auto", "original"} else "auto"
        rotation = value.get("rotation")
        if rotation not in {0, 90, 180, 270}:
            rotation = 0
        crop = value.get("crop") if value.get("crop") in {"auto", "none"} else "auto"
        split = (
            value.get("split")
            if value.get("split") in {"auto", "always", "never"}
            else "auto"
        )
        return cls(
            mode=str(mode),
            rotation=int(rotation),
            crop=str(crop),
            split=str(split),
            corners=normalize_corners(value.get("corners")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "rotation": self.rotation,
            "crop": self.crop,
            "split": self.split,
            "corners": self.corners,
        }

    def merged(self, patch: dict[str, Any]) -> ImageAdjustment:
        data = self.to_dict()
        for key in ("mode", "rotation", "crop", "split"):
            if patch.get(key) is not None:
                data[key] = patch[key]
        if "corners" in patch and patch.get("corners") is not None:
            # 传空数组表示清除手动四角、恢复自动。
            data["corners"] = patch["corners"]
        return ImageAdjustment.from_meta({"image_adjustment": data})


@dataclass(frozen=True)
class AdjustmentPlan:
    mode: str
    rotation: int
    crop: bool
    split: bool
    split_ratio: float | None
    enhance: bool
    # 是否执行“白底黑字”的文档归一化；纸张没有占满画幅时必须为 False，
    # 否则桌面、背景、瓶子等会被压成大片黑白噪声。
    cleanup: bool
    actions: list[str]
    # 用户手动框选的四角；存在时优先于自动检测的 page_quad。
    quad: PageQuad | None = None

    @property
    def page_count(self) -> int:
        return 2 if self.split else 1


def _manual_quad(corners: list[list[float]] | None) -> PageQuad | None:
    if not corners or cv2 is None or np is None:
        return None
    points = np.array(corners, dtype="float32").reshape(4, 2)
    ordered = _order_points(points)
    return PageQuad(
        points=[[float(x), float(y)] for x, y in ordered],
        confidence=1.0,
        angle=0.0,
        area_ratio=_polygon_area(corners),
        perspective=0.0,
    )


def _split_ratio(report: ImageReport) -> float | None:
    """把整图坐标里的中缝位置换算成纸张内部的相对位置。"""
    if report.two_page is None:
        # 手动强制拆分：没有检测到中缝时直接从中间分。
        return 0.5
    split_x = report.two_page.split_x
    quad = report.page_quad
    if quad is None:
        return max(0.3, min(0.7, split_x))
    xs = [point[0] for point in quad.points]
    left, right = min(xs), max(xs)
    if right - left < 1e-6:
        return max(0.3, min(0.7, split_x))
    return max(0.2, min(0.8, (split_x - left) / (right - left)))


def _decide_split(
    report: ImageReport,
    adjustment: ImageAdjustment,
    settings: Settings,
) -> bool:
    mode = settings.image.split_two_page if adjustment.split == "auto" else adjustment.split
    if mode == "never":
        return False
    if mode == "always":
        # 用户手动选了“拆成两页”：即使没有检测到中缝，也从中间拆。
        return report.two_page is None or report.two_page.confidence >= 0.35
    if report.two_page is None:
        return False
    return report.two_page.confidence >= 0.68


def build_plan(
    report: ImageReport | None,
    adjustment: ImageAdjustment,
    settings: Settings,
) -> AdjustmentPlan:
    if report is None:
        return AdjustmentPlan(
            mode="original",
            rotation=0,
            crop=False,
            split=False,
            split_ratio=None,
            enhance=False,
            cleanup=False,
            actions=["按原样打印"],
        )

    if adjustment.mode == "original":
        return AdjustmentPlan(
            mode="original",
            rotation=0,
            crop=False,
            split=False,
            split_ratio=None,
            enhance=False,
            cleanup=False,
            actions=["按原图打印"],
        )

    manual_quad = _manual_quad(adjustment.corners)
    manual_crop = (
        settings.image.auto_optimize
        and adjustment.crop != "none"
        and manual_quad is not None
    )
    auto_crop = (
        settings.image.auto_optimize
        and adjustment.crop != "none"
        and report.page_quad is not None
        and (
            report.suggested_crop
            # AI 视觉确认是单页、且建议裁掉背景时，即使本机安全规则因“纸贴边”
            # 没敢自动裁，也可以按检测到的四角裁一次（只限单页，避免把跨页裁坏）。
            or (
                report.vision_crop is True
                and report.doc_type == "document"
                and report.page_aspect is not None
                and report.page_aspect < 1.9
            )
        )
    )
    crop = manual_crop or auto_crop
    split = _decide_split(report, adjustment, settings)
    rotation = adjustment.rotation or report.suggested_rotation
    # 文档做去阴影/白底归一，照片只做轻度色调，两者共用 enhance 开关。
    enhance = settings.image.enhance
    # 只有纸面确实占满画幅，或裁切后四边仍然是纸时才做白底黑字。
    # 手动四角也沿用这条像素判断：页面边缘如果还有书脊/阴影，强行白底会出黑块。
    cleanup = (
        enhance
        and report.doc_type == "document"
        and (
            report.frame_paper_ratio >= 0.6
            or (crop and report.page_border_paper_ratio >= 0.5)
        )
    )

    actions: list[str] = []
    quad = manual_quad or report.page_quad
    if rotation:
        actions.append(
            "自动摆正方向" if adjustment.rotation == 0 else f"旋转 {rotation}°"
        )
    if manual_crop:
        actions.append("手动裁边")
    elif crop:
        if quad is not None and (quad.angle > 0.8 or quad.perspective > 0.035):
            actions.append("摆正")
        actions.append("裁到纸边")
    if split:
        actions.append("拆成两页")
    if cleanup:
        actions.append("白底黑字")
        if report.shadow_score > 0.15:
            actions.append("去阴影")
        if report.brightness < 80:
            actions.append("提亮")
    elif enhance:
        actions.append("轻度增强")
    if not actions:
        actions.append("按原样打印")

    return AdjustmentPlan(
        mode="auto",
        rotation=rotation,
        crop=crop,
        split=split,
        split_ratio=_split_ratio(report) if split else None,
        enhance=enhance,
        cleanup=cleanup,
        actions=actions,
        quad=manual_quad,
    )


def effective_page_count(
    report: ImageReport | None,
    adjustment: ImageAdjustment,
    settings: Settings,
) -> int:
    return build_plan(report, adjustment, settings).page_count


# ---------- 渲染 ----------


def _order_points(points: Any) -> Any:
    pts = points.reshape(4, 2).astype("float32")
    sums = pts.sum(axis=1)
    diffs = np.diff(pts, axis=1).reshape(-1)
    return np.array(
        [
            pts[int(np.argmin(sums))],
            pts[int(np.argmin(diffs))],
            pts[int(np.argmax(sums))],
            pts[int(np.argmax(diffs))],
        ],
        dtype="float32",
    )


def _warp_page(image: Image.Image, quad: PageQuad, max_long_edge: int) -> Image.Image:
    if cv2 is None or np is None:  # pragma: no cover
        return image
    width, height = image.size
    source = np.array(
        [[point[0] * width, point[1] * height] for point in quad.points],
        dtype="float32",
    )
    source = _order_points(source)
    tl, tr, br, bl = source
    out_width = int(round(max(np.linalg.norm(tr - tl), np.linalg.norm(br - bl))))
    out_height = int(round(max(np.linalg.norm(bl - tl), np.linalg.norm(br - tr))))
    if out_width < 80 or out_height < 80:
        return image
    scale = min(1.0, max_long_edge / float(max(out_width, out_height)))
    out_width = max(1, int(out_width * scale))
    out_height = max(1, int(out_height * scale))
    destination = np.array(
        [
            [0, 0],
            [out_width - 1, 0],
            [out_width - 1, out_height - 1],
            [0, out_height - 1],
        ],
        dtype="float32",
    )
    matrix = cv2.getPerspectiveTransform(source, destination)
    warped = cv2.warpPerspective(
        np.asarray(image.convert("RGB")),
        matrix,
        (out_width, out_height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        # 四角可以在照片边框外；画面外没有像素，按纸面填白，避免
        # BORDER_REPLICATE 把照片最外侧的键盘/桌面颜色拉成一条脏边。
        borderValue=(255, 255, 255),
    )
    return Image.fromarray(warped)


def _normalize_document(image: Image.Image, *, force: bool = False) -> Image.Image:
    """把手机拍的纸面整理成“白底黑字”：去阴影、去灰底、压掉浅色横线。

    做法：用中值滤波估计纸张背景（中值对细笔画和横线不敏感），再用
    相对亮度做一条软阈值曲线——背景被推到纯白，笔画被压到黑色，
    同时保留一点灰度边缘，避免锯齿。输出为灰度图。

    ``force=True`` 由图片 Agent 显式选择时使用：Agent 已经看过渲染结果，
    因此跳过本机安全兜底；普通自动调用仍保留兜底，避免把桌面压成黑块。
    """
    if cv2 is None or np is None:  # pragma: no cover
        return image
    gray = np.asarray(image.convert("L"))
    height, width = gray.shape[:2]
    if height < 16 or width < 16:
        return image
    if not force and float(gray.mean()) < 45:
        # 深色背景（黑板等）不套用白底归一，避免把内容反相。
        return _enhance_photo(image)

    # 兜底：四边不都是纸面时不做整图白底黑字，防止把桌面/背景压成黑白噪声。
    # 正常裁到纸边的页面四边都是纸，不受影响。
    border = max(2, int(min(height, width) * 0.03))
    if not force and min(
        float((gray[:border, :] >= 110).mean()),
        float((gray[height - border :, :] >= 110).mean()),
        float((gray[:, :border] >= 110).mean()),
        float((gray[:, width - border :] >= 110).mean()),
    ) < 0.5:
        return _enhance_photo(image)

    # 缩到约 900px 估背景，再放大；比旧版 520px 保留更多细笔画和文字边缘。
    scale = min(1.0, 900.0 / max(height, width))
    if scale < 1.0:
        small = cv2.resize(
            gray,
            (max(1, int(width * scale)), max(1, int(height * scale))),
            interpolation=cv2.INTER_AREA,
        )
    else:
        small = gray
    kernel = max(15, min(51, int(min(small.shape[:2]) * 0.05)))
    if kernel % 2 == 0:
        kernel += 1
    background = cv2.medianBlur(small, kernel)
    background = cv2.resize(
        background, (width, height), interpolation=cv2.INTER_CUBIC
    )
    ratio = gray.astype("float32") / np.maximum(background.astype("float32"), 1.0)

    # 软阈值：ratio=1（纸张）→ 白，ratio 越低越黑；gamma 让浅一点的笔迹也变黑。
    low, high, gamma = 0.55, 0.88, 1.35
    level = np.clip((ratio - low) / (high - low), 0.0, 1.0)
    level = np.power(level, gamma)
    # 不再做 3x3 中值去斑：微信压缩图/低分辨率文字会被它糊掉边缘。
    return Image.fromarray((level * 255.0).astype("uint8"))


def _enhance_photo(image: Image.Image) -> Image.Image:
    result = ImageOps.autocontrast(image.convert("RGB"), cutoff=1)
    result = ImageEnhance.Contrast(result).enhance(1.05)
    result = ImageEnhance.Sharpness(result).enhance(1.05)
    return result


def _rotate(image: Image.Image, rotation: int) -> Image.Image:
    if rotation % 360 == 0:
        return image
    # PIL 正角度为逆时针；用户语义是顺时针。
    return image.rotate(-(rotation % 360), expand=True, resample=Image.Resampling.BICUBIC)


def _split_page(image: Image.Image, ratio: float | None) -> list[Image.Image]:
    if not ratio:
        return [image]
    width, height = image.size
    x = int(round(width * ratio))
    x = max(int(width * 0.2), min(int(width * 0.8), x))
    if x <= 4 or x >= width - 4:
        return [image]
    return [image.crop((0, 0, x, height)), image.crop((x, 0, width, height))]


def render_pages(
    source: Image.Image,
    report: ImageReport | None,
    plan: AdjustmentPlan,
    *,
    max_long_edge: int,
    grayscale: bool = False,
) -> list[Image.Image]:
    """按调整计划渲染出一页或多页图片；不负责 A4 画布。"""
    image = source.convert("RGB")

    if plan.mode == "original":
        page = resize_long_edge(image, max_long_edge)
        return [page.convert("L") if grayscale else page]

    crop_quad = plan.quad or (report.page_quad if report is not None else None)
    if plan.crop and crop_quad is not None:
        try:
            image = _warp_page(image, crop_quad, max_long_edge)
        except Exception:
            logger.exception("图片透视裁切失败，改用整张图片")

    pages = _split_page(image, plan.split_ratio) if plan.split else [image]

    results: list[Image.Image] = []
    for page in pages:
        page = _rotate(page, plan.rotation)
        if plan.enhance and report is not None:
            try:
                page = (
                    _normalize_document(page)
                    if plan.cleanup
                    else _enhance_photo(page)
                )
            except Exception:
                logger.exception("图片增强失败，改用原图")
        page = resize_long_edge(page, max_long_edge)
        results.append(page.convert("L") if grayscale else page)
    return results


def _page_pixels(dpi: int) -> tuple[int, int]:
    width = round(A4_MM[0] / 25.4 * dpi)
    height = round(A4_MM[1] / 25.4 * dpi)
    return width, height


def compose_page(
    image: Image.Image,
    *,
    dpi: int = 300,
    margin_mm: float = 10.0,
    grayscale: bool = False,
) -> Image.Image:
    """把一页图片等比放进 A4 画布，居中留白；不裁切内容。"""
    page_width, page_height = _page_pixels(dpi)
    margin = round(margin_mm / 25.4 * dpi)
    usable_width = max(1, page_width - margin * 2)
    usable_height = max(1, page_height - margin * 2)

    mode = "L" if grayscale else "RGB"
    source = image.convert(mode)
    # 等比缩放到可用区域；允许放大，否则小图在 300 DPI 画布上只占 A4 一小块。
    scale = min(usable_width / source.width, usable_height / source.height)
    if scale != 1.0:
        resized = source.resize(
            (
                max(1, round(source.width * scale)),
                max(1, round(source.height * scale)),
            ),
            Image.Resampling.LANCZOS,
        )
        source.close()
        source = resized
    # 注意：RGB 的填充色必须写三元组，写 255 会被解释成 (255, 0, 0)。
    fill = 255 if mode == "L" else (255, 255, 255)
    canvas = Image.new(mode, (page_width, page_height), fill)
    left = (page_width - source.width) // 2
    top = (page_height - source.height) // 2
    canvas.paste(source, (left, top))
    source.close()
    return canvas


def compose_preview_page(
    image: Image.Image,
    *,
    margin_mm: float = 10.0,
    dpi: int = 110,
) -> Image.Image:
    return compose_page(image, dpi=dpi, margin_mm=margin_mm, grayscale=False)


def pil_pages_to_pdf(
    pages: list[Image.Image],
    output_pdf: Path,
    *,
    dpi: int = 300,
    margin_mm: float = 10.0,
    grayscale: bool = False,
) -> Path:
    if not pages:
        raise ValueError("没有可合成的图片")
    composed = [
        compose_page(page, dpi=dpi, margin_mm=margin_mm, grayscale=grayscale)
        for page in pages
    ]
    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    first, rest = composed[0], composed[1:]
    first.save(
        output_pdf,
        "PDF",
        resolution=float(dpi),
        save_all=True,
        append_images=rest,
    )
    for page in composed:
        page.close()
    return output_pdf


def render_file_pages(
    path: Path,
    report: ImageReport | None,
    plan: AdjustmentPlan,
    *,
    max_long_edge: int,
    grayscale: bool = False,
) -> list[Image.Image]:
    source = open_image(path)
    try:
        return render_pages(
            source,
            report,
            plan,
            max_long_edge=max_long_edge,
            grayscale=grayscale,
        )
    finally:
        source.close()
