"""本地图片检测工具：纸张边界、倾斜、双页、光照与清晰度。

v0.7 起生产图片判断由 :mod:`app.imagepipe.editor_agent` 的视觉 Agent 完成；
这里的分析**不参与生产决策**，只作为 Agent 的 ``detect_page`` 候选提示、
旧渲染测试和本机诊断。Agent 必须自己看图确认，不能直接采纳本机结果。
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from PIL import Image

if TYPE_CHECKING:
    from app.config import Settings

from app.imagepipe.enhance import open_image

try:  # OpenCV 是本项目的正式依赖；缺失时降级为“不分析”。
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover - 依赖缺失时的兜底
    cv2 = None  # type: ignore[assignment]
    np = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

REPORT_VERSION = 7
# 渲染/排版逻辑的版本；调整渲染代码时递增，强制预览缓存失效。
RENDER_VERSION = 6
ANALYSIS_MAX_EDGE = 1200

Severity = Literal["notice", "confirm"]


@dataclass(frozen=True)
class ImageIssue:
    code: str
    severity: Severity
    message: str

    def to_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
        }


@dataclass(frozen=True)
class PageQuad:
    """归一化（0~1）的纸张四角，顺序为左上、右上、右下、左下。"""

    points: list[list[float]]
    confidence: float
    angle: float
    area_ratio: float
    perspective: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "points": self.points,
            "confidence": round(self.confidence, 4),
            "angle": round(self.angle, 3),
            "area_ratio": round(self.area_ratio, 4),
            "perspective": round(self.perspective, 4),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PageQuad | None:
        try:
            points = [[float(x), float(y)] for x, y in data["points"]]
            if len(points) != 4:
                return None
            return cls(
                points=points,
                confidence=float(data.get("confidence", 0)),
                angle=float(data.get("angle", 0)),
                area_ratio=float(data.get("area_ratio", 0)),
                perspective=float(data.get("perspective", 0)),
            )
        except (KeyError, TypeError, ValueError):
            return None


@dataclass(frozen=True)
class TwoPageInfo:
    """双页并排：``split_x`` 是中缝在整张图片里的归一化位置。"""

    split_x: float
    confidence: float

    def to_dict(self) -> dict[str, float]:
        return {
            "split_x": round(self.split_x, 4),
            "confidence": round(self.confidence, 4),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TwoPageInfo | None:
        try:
            return cls(
                split_x=float(data["split_x"]),
                confidence=float(data.get("confidence", 0)),
            )
        except (KeyError, TypeError, ValueError):
            return None


@dataclass(frozen=True)
class ImageReport:
    version: int
    width: int
    height: int
    doc_type: str  # document | photo
    color: bool
    blur_score: float | None
    brightness: float
    shadow_score: float
    # 四边“像纸”的最低比例；用于判断纸张是否占满画幅。桌面/背景入镜时会很低。
    frame_paper_ratio: float = 0.0
    # 检测到的纸张本身的长短边比；横拍单页约 1.3~1.8，左右摊开通常 >2。
    page_aspect: float | None = None
    # 按四角把纸张拉直后，四边仍然“像纸”的最低比例；决定裁边后能否做白底黑字。
    page_border_paper_ratio: float = 0.0
    page_quad: PageQuad | None = None
    two_page: TwoPageInfo | None = None
    # 可选的 DeepSeek 视觉辅助结果；只用在本机规则难判的横拍单页上。
    vision_page_count: int | None = None
    vision_rotation: int | None = None
    vision_crop: bool | None = None
    vision_text_direction: str | None = None
    vision_reason: str | None = None
    issues: list[ImageIssue] = field(default_factory=list)
    suggested_crop: bool = False
    suggested_split: bool = False
    suggested_rotation: int = 0

    @property
    def needs_attention(self) -> bool:
        return any(issue.severity == "confirm" for issue in self.issues)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "width": self.width,
            "height": self.height,
            "doc_type": self.doc_type,
            "color": self.color,
            "blur_score": round(self.blur_score, 1) if self.blur_score is not None else None,
            "brightness": round(self.brightness, 1),
            "shadow_score": round(self.shadow_score, 4),
            "frame_paper_ratio": round(self.frame_paper_ratio, 4),
            "page_aspect": round(self.page_aspect, 3) if self.page_aspect is not None else None,
            "page_border_paper_ratio": round(self.page_border_paper_ratio, 4),
            "page_quad": self.page_quad.to_dict() if self.page_quad else None,
            "two_page": self.two_page.to_dict() if self.two_page else None,
            "vision_page_count": self.vision_page_count,
            "vision_rotation": self.vision_rotation,
            "vision_crop": self.vision_crop,
            "vision_text_direction": self.vision_text_direction,
            "vision_reason": self.vision_reason,
            "issues": [issue.to_dict() for issue in self.issues],
            "suggested_crop": self.suggested_crop,
            "suggested_split": self.suggested_split,
            "suggested_rotation": self.suggested_rotation,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ImageReport | None:
        if not data or int(data.get("version", 0)) != REPORT_VERSION:
            return None
        if data.get("error"):
            return None
        try:
            issues = [
                ImageIssue(
                    code=str(item.get("code", "unknown")),
                    severity="confirm" if item.get("severity") == "confirm" else "notice",
                    message=str(item.get("message", "")),
                )
                for item in data.get("issues", [])
                if isinstance(item, dict)
            ]
            return cls(
                version=REPORT_VERSION,
                width=int(data["width"]),
                height=int(data["height"]),
                doc_type=str(data.get("doc_type", "photo")),
                color=bool(data.get("color", False)),
                blur_score=(
                    float(data["blur_score"])
                    if data.get("blur_score") is not None
                    else None
                ),
                brightness=float(data.get("brightness", 0)),
                shadow_score=float(data.get("shadow_score", 0)),
                frame_paper_ratio=float(data.get("frame_paper_ratio", 0)),
                page_aspect=(
                    float(data["page_aspect"])
                    if data.get("page_aspect") is not None
                    else None
                ),
                page_border_paper_ratio=float(
                    data.get("page_border_paper_ratio", 0)
                ),
                page_quad=PageQuad.from_dict(data["page_quad"])
                if isinstance(data.get("page_quad"), dict)
                else None,
                two_page=TwoPageInfo.from_dict(data["two_page"])
                if isinstance(data.get("two_page"), dict)
                else None,
                vision_page_count=(
                    int(data["vision_page_count"])
                    if data.get("vision_page_count") is not None
                    else None
                ),
                vision_rotation=(
                    int(data["vision_rotation"])
                    if data.get("vision_rotation") is not None
                    else None
                ),
                vision_crop=(
                    bool(data["vision_crop"])
                    if data.get("vision_crop") is not None
                    else None
                ),
                vision_text_direction=(
                    str(data["vision_text_direction"])
                    if data.get("vision_text_direction") is not None
                    else None
                ),
                vision_reason=(
                    str(data["vision_reason"])
                    if data.get("vision_reason") is not None
                    else None
                ),
                issues=issues,
                suggested_crop=bool(data.get("suggested_crop", False)),
                suggested_split=bool(data.get("suggested_split", False)),
                suggested_rotation=int(data.get("suggested_rotation", 0) or 0),
            )
        except (KeyError, TypeError, ValueError):
            return None


def report_from_meta(meta: dict[str, Any] | None) -> ImageReport | None:
    if not meta:
        return None
    value = meta.get("image_report")
    return ImageReport.from_dict(value) if isinstance(value, dict) else None


def image_revision(
    sha256: str,
    report: dict[str, Any] | None,
    adjustment: dict[str, Any] | None,
) -> str:
    """预览/打印结果的短版本号；调整或报告变化时缓存自动失效。"""
    payload = json.dumps(
        {
            "sha": sha256,
            "report": report,
            "adjustment": adjustment,
            "version": REPORT_VERSION,
            "render_version": RENDER_VERSION,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


# ---------- 内部工具 ----------


def _order_quad(points: Any) -> Any:
    pts = points.reshape(4, 2).astype("float32")
    sums = pts.sum(axis=1)
    diffs = np.diff(pts, axis=1).reshape(-1)
    ordered = np.array(
        [
            pts[int(np.argmin(sums))],  # 左上
            pts[int(np.argmin(diffs))],  # 右上
            pts[int(np.argmax(sums))],  # 右下
            pts[int(np.argmax(diffs))],  # 左下
        ],
        dtype="float32",
    )
    return ordered


def _edge_lengths(quad: Any) -> tuple[float, float, float, float]:
    tl, tr, br, bl = quad
    top = float(np.linalg.norm(tr - tl))
    right = float(np.linalg.norm(br - tr))
    bottom = float(np.linalg.norm(bl - br))
    left = float(np.linalg.norm(tl - bl))
    return top, right, bottom, left


def _page_geometry(quad: PageQuad, width: int, height: int) -> tuple[float, bool]:
    """返回纸张的长短边比，以及长边是否更接近水平。"""
    points = np.array(
        [[x * width, y * height] for x, y in quad.points], dtype="float32"
    )
    top, right, bottom, left = _edge_lengths(points)
    long = max(top, bottom, left, right)
    short = max(1.0, min(max(top, bottom), max(left, right)))
    horizontal = max(top, bottom) >= max(left, right)
    return long / short, horizontal


def _page_border_paper_ratio(gray: Any, hsv: Any, quad: PageQuad | None) -> float:
    """把纸张按四角拉直后，四边仍然像纸的最低比例。

    裁边后如果边缘还是键盘/桌面/黑边，就不适合做白底黑字；
    只有拉直后四边都是纸，才安全套用文档归一化。
    """
    if quad is None or cv2 is None:
        return 0.0
    height, width = gray.shape[:2]
    points = np.array(
        [[x * width, y * height] for x, y in quad.points], dtype="float32"
    )
    ordered = _order_quad(points)
    tl, tr, br, bl = ordered
    out_width = int(round(max(np.linalg.norm(tr - tl), np.linalg.norm(br - bl))))
    out_height = int(round(max(np.linalg.norm(bl - tl), np.linalg.norm(br - tr))))
    if out_width < 80 or out_height < 80:
        return 0.0
    scale = min(1.0, 360.0 / float(max(out_width, out_height)))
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
    matrix = cv2.getPerspectiveTransform(ordered, destination)
    warped_gray = cv2.warpPerspective(
        gray, matrix, (out_width, out_height), borderMode=cv2.BORDER_REPLICATE
    )
    warped_sat = cv2.warpPerspective(
        hsv[:, :, 1], matrix, (out_width, out_height), borderMode=cv2.BORDER_REPLICATE
    )
    border = max(2, int(min(out_width, out_height) * 0.03))
    paper = (warped_gray >= 110) & (warped_sat <= 90)
    ratios = (
        float(paper[:border, :].mean()),
        float(paper[out_height - border :, :].mean()),
        float(paper[:, :border].mean()),
        float(paper[:, out_width - border :].mean()),
    )
    return min(ratios)


def _side_support(quad: Any, edges: Any) -> float:
    """沿四条边采样，统计附近是否存在边缘像素。"""
    h, w = edges.shape
    hits = 0
    total = 0
    for index in range(4):
        start = quad[index]
        end = quad[(index + 1) % 4]
        for step in range(1, 21):
            ratio = step / 21.0
            x = int(round(start[0] + (end[0] - start[0]) * ratio))
            y = int(round(start[1] + (end[1] - start[1]) * ratio))
            if not (2 <= x < w - 2 and 2 <= y < h - 2):
                continue
            total += 1
            if edges[y - 2 : y + 3, x - 2 : x + 3].any():
                hits += 1
    return hits / total if total else 0.0


def _frame_paper_ratio(gray: Any, hsv: Any) -> float:
    """四边“像纸”的最低比例，用来判断纸是否占满画幅。

    只看灰度和低饱和：四边都是纸才允许对整图做白底黑字；任意一边拍到
    桌面、地板、蓝色背景或其它物体，都可能被归一化成大片黑白噪声。
    """
    height, width = gray.shape[:2]
    if height < 8 or width < 8:
        return 0.0
    border = max(2, int(min(height, width) * 0.03))
    paper = (gray >= 110) & (hsv[:, :, 1] <= 90)
    ratios = (
        float(paper[:border, :].mean()),
        float(paper[height - border :, :].mean()),
        float(paper[:, :border].mean()),
        float(paper[:, width - border :].mean()),
    )
    return min(ratios)


def _quad_candidates(mask: Any, *, min_area_ratio: float = 0.2) -> list[Any]:
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    height, width = mask.shape
    found: list[Any] = []
    for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:10]:
        area = cv2.contourArea(contour)
        if area < height * width * min_area_ratio:
            continue
        perimeter = cv2.arcLength(contour, True)
        for epsilon in (0.02, 0.03, 0.05, 0.08):
            approx = cv2.approxPolyDP(contour, epsilon * perimeter, True)
            if len(approx) == 4 and cv2.isContourConvex(approx):
                found.append(approx.reshape(4, 2))
                break
    return found


def _score_quad(quad: Any, gray: Any, edges: Any) -> PageQuad | None:
    height, width = gray.shape
    ordered = _order_quad(quad)
    area = float(cv2.contourArea(ordered))
    area_ratio = area / float(width * height) if width and height else 0.0
    if not 0.25 <= area_ratio <= 0.985:
        return None

    # 几乎贴满画面且多个角贴住图像边框的“四边形”通常是背景亮区/画面
    # 外框，不是纸张。把它当成候选会让 Agent 直接采用整图裁不到桌面。
    border_tolerance = 0.01
    on_border = sum(
        1
        for x, y in ordered
        if min(
            x / max(1.0, width),
            y / max(1.0, height),
            1.0 - x / max(1.0, width),
            1.0 - y / max(1.0, height),
        )
        <= border_tolerance
    )
    if on_border >= 2 and area_ratio > 0.88:
        return None

    rect = cv2.minAreaRect(ordered)
    rect_area = float(rect[1][0] * rect[1][1])
    rectangularity = area / rect_area if rect_area > 0 else 0.0
    if rectangularity < 0.62:
        return None

    top, right, bottom, left = _edge_lengths(ordered)
    short = max(1.0, min(max(top, bottom), max(left, right)))
    long = max(top, bottom, left, right)
    # 摊开的书/两页并排常见长宽比约 2.4~2.8，上限要留够；再宽就可能是全景图。
    if long / short < 1.15 or long / short > 3.2:
        return None

    # 纸张通常比背景亮；白纸白桌时这一项为 0，不影响其它信号。
    mask = np.zeros((height, width), dtype=np.uint8)
    cv2.fillPoly(mask, [ordered.astype("int32")], 255)
    inside = float(gray[mask > 0].mean()) if (mask > 0).any() else 0.0
    outside_values = gray[mask == 0]
    outside = float(outside_values.mean()) if outside_values.size else inside
    brightness_score = max(0.0, min(1.0, (inside - outside) / 55.0))

    support = _side_support(ordered, edges)
    area_score = max(0.0, min(1.0, area_ratio / 0.7))

    # 四个边相对水平/垂直的偏移，取平均；90 度旋转的页面也不会被判成“很斜”。
    angles: list[float] = []
    for index in range(4):
        start = ordered[index]
        end = ordered[(index + 1) % 4]
        angle = abs(math.degrees(math.atan2(end[1] - start[1], end[0] - start[0]))) % 90
        angles.append(min(angle, 90 - angle))
    angle = sum(angles) / len(angles)
    perspective = max(
        abs(top - bottom) / max(top, bottom, 1.0),
        abs(left - right) / max(left, right, 1.0),
    )

    score = (
        area_score * 0.30
        + support * 0.30
        + rectangularity * 0.20
        + brightness_score * 0.20
    )
    if score < 0.45:
        return None

    points = [
        [float(ordered[i][0] / width), float(ordered[i][1] / height)]
        for i in range(4)
    ]
    return PageQuad(
        points=points,
        confidence=score,
        angle=angle,
        area_ratio=area_ratio,
        perspective=perspective,
    )


def _detect_page_quad(gray: Any) -> PageQuad | None:
    height, width = gray.shape
    scale = min(1.0, 900.0 / max(height, width))
    if scale < 1.0:
        small = cv2.resize(
            gray,
            (max(1, int(width * scale)), max(1, int(height * scale))),
            interpolation=cv2.INTER_AREA,
        )
    else:
        small = gray
    blur = cv2.GaussianBlur(small, (5, 5), 0)
    edges = cv2.Canny(blur, 45, 125)
    edges = cv2.morphologyEx(
        edges, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8), iterations=2
    )

    masks: list[Any] = []
    _, bright = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    bright = cv2.morphologyEx(
        bright, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8), iterations=2
    )
    masks.append(bright)
    masks.append(edges)
    adaptive = cv2.adaptiveThreshold(
        blur,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        51,
        10,
    )
    adaptive = cv2.morphologyEx(
        adaptive, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8), iterations=2
    )
    masks.append(adaptive)

    best: PageQuad | None = None
    for mask in masks:
        for candidate in _quad_candidates(mask):
            scored = _score_quad(candidate, blur, edges)
            if scored is not None and (best is None or scored.confidence > best.confidence):
                best = scored
    return best


def _fallback_page_quad(
    gray: Any, *, allow_border: bool = False
) -> PageQuad | None:
    """低置信度纸面候选：取最大亮区轮廓的四边形。

    正常检测严格打分，键盘遮挡/白桌面时经常返回 None；这里给 Agent 一个
    粗锚点（confidence≈0.2），避免它完全靠 zoom 目测纸边。

    ``allow_border`` 用于“已经切好的单页”：整页图里纸面本来就会贴到
    画面边缘（甚至切页线就是画面边缘），所以不能再按“贴边=背景”拒绝；
    仍然拒绝几乎占满整个画面的候选（area>0.995），避免把整幅图当成纸。
    """
    if cv2 is None or np is None:  # pragma: no cover
        return None
    height, width = gray.shape
    scale = min(1.0, 900.0 / max(height, width))
    if scale < 1.0:
        work = cv2.resize(
            gray,
            (max(1, int(width * scale)), max(1, int(height * scale))),
            interpolation=cv2.INTER_AREA,
        )
    else:
        work = gray
    blur = cv2.GaussianBlur(work, (5, 5), 0)
    _, bright = cv2.threshold(
        blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
    )
    bright = cv2.morphologyEx(
        bright, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8), iterations=2
    )
    contours, _ = cv2.findContours(
        bright, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    small_height, small_width = bright.shape
    area_ratio = float(cv2.contourArea(contour)) / float(
        small_height * small_width
    )
    max_area = 0.995 if allow_border else 0.9
    if not 0.25 <= area_ratio <= max_area:
        return None
    perimeter = cv2.arcLength(contour, True)
    for epsilon in (0.02, 0.03, 0.05, 0.08):
        approx = cv2.approxPolyDP(contour, epsilon * perimeter, True)
        if len(approx) != 4 or not cv2.isContourConvex(approx):
            continue
        ordered = _order_quad(approx.reshape(4, 2))
        # 贴满画面的亮区通常是桌面/背景，不是纸张；宁可返回 None，
        # 也不要给 Agent 一个整图候选。单页模式例外：纸面本来就贴边。
        if not allow_border:
            on_border = sum(
                1
                for x, y in ordered
                if min(
                    x / max(1.0, small_width),
                    y / max(1.0, small_height),
                    1.0 - x / max(1.0, small_width),
                    1.0 - y / max(1.0, small_height),
                )
                <= 0.01
            )
            if on_border >= 2:
                continue
        points = [
            [
                float(ordered[index][0] / small_width),
                float(ordered[index][1] / small_height),
            ]
            for index in range(4)
        ]
        tl, tr, _br, _bl = points
        top_angle = math.degrees(
            math.atan2(tr[1] - tl[1], tr[0] - tl[0])
        ) if tr[0] != tl[0] else 0.0
        return PageQuad(
            points=points,
            confidence=0.2,
            angle=round(float(top_angle), 3),
            area_ratio=area_ratio,
            perspective=0.0,
        )
    return None


def _color_paper_quad(array: Any) -> PageQuad | None:
    """按“低饱和 + 高亮度”找白纸轮廓，作为纸张候选。

    键盘/桌面/木纹通常比白纸更暗或更饱和；这个方法不判断内容，只给 Agent
    一个可确认的外框候选。彩色纸、强反光或黑白照片可能返回 None。
    """
    if cv2 is None or np is None:  # pragma: no cover
        return None
    height, width = array.shape[:2]
    scale = min(1.0, 900.0 / max(height, width))
    if scale < 1.0:
        work = cv2.resize(
            array,
            (max(1, int(width * scale)), max(1, int(height * scale))),
            interpolation=cv2.INTER_AREA,
        )
    else:
        work = array
    hsv = cv2.cvtColor(work, cv2.COLOR_RGB2HSV)
    small_height, small_width = hsv.shape[:2]
    for saturation_max, value_min in (
        (45, 150),
        (50, 150),
        (40, 140),
        (55, 140),
        (60, 130),
    ):
        mask = (
            (hsv[:, :, 1] < saturation_max)
            & (hsv[:, :, 2] > value_min)
        ).astype(np.uint8) * 255
        mask = cv2.morphologyEx(
            mask, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8), iterations=2
        )
        mask = cv2.morphologyEx(
            mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8), iterations=1
        )
        contours, _ = cv2.findContours(
            mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )
        if not contours:
            continue
        contour = max(contours, key=cv2.contourArea)
        area_ratio = float(cv2.contourArea(contour)) / float(
            small_height * small_width
        )
        if not 0.2 <= area_ratio <= 0.995:
            continue
        perimeter = cv2.arcLength(contour, True)
        for epsilon in (0.02, 0.03, 0.05, 0.08):
            approx = cv2.approxPolyDP(contour, epsilon * perimeter, True)
            if len(approx) != 4 or not cv2.isContourConvex(approx):
                continue
            ordered = _order_quad(approx.reshape(4, 2))
            points = [
                [
                    float(ordered[index][0] / small_width),
                    float(ordered[index][1] / small_height),
                ]
                for index in range(4)
            ]
            tl, tr, _br, _bl = points
            top_angle = (
                math.degrees(math.atan2(tr[1] - tl[1], tr[0] - tl[0]))
                if tr[0] != tl[0]
                else 0.0
            )
            return PageQuad(
                points=points,
                confidence=0.25,
                angle=round(float(top_angle), 3),
                area_ratio=area_ratio,
                perspective=0.0,
            )
    return None


def _quad_mask(shape: tuple[int, int], quad: PageQuad | None) -> Any:
    height, width = shape
    mask = np.ones((height, width), dtype=np.uint8) * 255
    if quad is None:
        return mask
    polygon = np.array(
        [[int(x * width), int(y * height)] for x, y in quad.points], dtype=np.int32
    )
    mask[:] = 0
    cv2.fillPoly(mask, [polygon], 255)
    return mask


def _mask_outside(gray: Any, quad: PageQuad | None) -> Any:
    if quad is None:
        return gray
    mask = _quad_mask(gray.shape[:2], quad)
    result = gray.copy()
    result[mask == 0] = 255
    return result


def _detect_two_page(gray: Any, quad: PageQuad | None) -> TwoPageInfo | None:
    height, width = gray.shape
    if width / max(1, height) < 1.05:
        return None

    cleaned = _mask_outside(gray, quad)
    # 只看纸张区域的中部，避免手指/桌面边缘干扰。
    if quad is not None:
        xs = [point[0] for point in quad.points]
        ys = [point[1] for point in quad.points]
        x0, x1 = max(0, int(min(xs) * width)), min(width, int(max(xs) * width))
        y0, y1 = max(0, int(min(ys) * height)), min(height, int(max(ys) * height))
    else:
        x0, x1, y0, y1 = 0, width, 0, height
    if x1 - x0 < 200 or y1 - y0 < 120:
        return None

    region = cleaned[y0:y1, x0:x1]
    region_height, region_width = region.shape
    if region_width / max(1, region_height) < 1.05:
        return None

    _, ink_mask = cv2.threshold(region, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    columns = ink_mask.astype("float32").mean(axis=0) / 255.0
    if columns.size < 40:
        return None

    # 平滑后的列墨迹比例；中缝会出现明显低谷。
    kernel = max(3, (region_width // 120) * 2 + 1)
    smooth = np.convolve(columns, np.ones(kernel) / kernel, mode="same")
    left_start, left_end = int(region_width * 0.08), int(region_width * 0.45)
    right_start, right_end = int(region_width * 0.55), int(region_width * 0.92)
    center_start, center_end = int(region_width * 0.38), int(region_width * 0.62)
    if left_end <= left_start or right_end <= right_start:
        return None

    # 作业页的文字可能只占半页的一小条，用 80 分位而不是均值判断“这一侧有内容”。
    left_level = float(np.percentile(smooth[left_start:left_end], 80))
    right_level = float(np.percentile(smooth[right_start:right_end], 80))
    if left_level < 0.004 or right_level < 0.004:
        return None
    side_level = max(left_level, right_level, 1e-6)

    center = smooth[center_start:center_end]
    if center.size == 0:
        return None
    valley = float(center.min()) / side_level
    if valley > 0.35:
        return None

    balance = min(left_level, right_level) / max(left_level, right_level)
    if balance < 0.35:
        return None

    confidence = max(
        0.0,
        min(1.0, (0.42 - valley) / 0.42) * 0.7 + min(1.0, balance) * 0.3,
    )
    if confidence < 0.35:
        return None

    # 两页通常等宽，中缝在纸张水平中点；用纸张外框中点比“最空白处”更稳，
    # 避免一侧文字较短时把分割线拉偏。
    if quad is not None:
        xs = [point[0] for point in quad.points]
        split_x = (min(xs) + max(xs)) / 2.0
    else:
        split_x = 0.5
    if not 0.3 <= split_x <= 0.7:
        return None
    return TwoPageInfo(split_x=split_x, confidence=confidence)


def _crop_is_safe(gray: Any, edges: Any, quad: PageQuad) -> bool:
    height, width = gray.shape
    points = np.array(
        [[int(x * width), int(y * height)] for x, y in quad.points], dtype=np.int32
    )
    margin_x, margin_y = max(2, int(width * 0.012)), max(2, int(height * 0.012))
    for x, y in points:
        if (
            x <= margin_x
            or y <= margin_y
            or x >= width - margin_x
            or y >= height - margin_y
        ):
            # 纸张被画幅切掉时不要裁，避免把内容裁没。
            return False

    mask = np.zeros((height, width), dtype=np.uint8)
    cv2.fillPoly(mask, [points], 255)
    inside_edges = float(edges[mask > 0].mean()) / 255.0 if (mask > 0).any() else 0.0
    outside = mask == 0
    outside_edges = float(edges[outside].mean()) / 255.0 if outside.any() else 0.0
    # 纸张外还有密集结构（另一页、手指、文字）时，不冒险裁切。
    return not (outside_edges > 0.02 and outside_edges > inside_edges * 1.5)


def _document_type(
    gray: Any,
    saturation: float,
    edge_density: float,
    quad: PageQuad | None,
) -> str:
    if quad is not None and quad.confidence >= 0.5:
        if saturation < 90 or edge_density > 0.02:
            return "document"
        return "photo"
    if saturation < 35 and edge_density > 0.012 and float(gray.mean()) > 70:
        return "document"
    return "photo"


def detect_page_hint(
    path: Path, rotation: int = 0, *, page_mode: bool = False
) -> dict[str, Any] | None:
    """给 Agent 的纸张四角候选（只作提示，不自动应用）。

    坐标相对“已按 ``rotation`` 旋转后的当前画面”，归一化 0~1。
    Agent 必须自己看图确认，必要时用 ``verify_crop`` 检查原图角部。
    ``page_mode=True`` 时，允许纸面贴住画面边缘（已经切好的单页）。
    """
    if cv2 is None or np is None:  # pragma: no cover
        return None
    image = open_image(path)
    try:
        if rotation % 360:
            image = image.rotate(
                -(rotation % 360),
                expand=True,
                resample=Image.Resampling.BICUBIC,
            )
        width, height = image.size
        scale = min(1.0, ANALYSIS_MAX_EDGE / max(width, height))
        work = image.convert("RGB")
        if scale < 1.0:
            work = work.resize(
                (max(1, int(width * scale)), max(1, int(height * scale))),
                resample=Image.Resampling.BICUBIC,
            )
        array = np.asarray(work)
        gray = cv2.cvtColor(array, cv2.COLOR_RGB2GRAY)
        quad = _detect_page_quad(gray)
        fallback = False
        if quad is None:
            # 白纸 vs 键盘/桌面的颜色候选通常比纯灰度轮廓可靠。
            quad = _color_paper_quad(array)
            fallback = quad is not None
        if quad is None:
            quad = _fallback_page_quad(gray, allow_border=page_mode)
            fallback = quad is not None
        two_page = _detect_two_page(gray, quad)
        return {
            "width": width,
            "height": height,
            "page_quad": quad.to_dict() if quad is not None else None,
            "two_page": two_page.to_dict() if two_page is not None else None,
            "fallback": fallback,
            "note": (
                "低置信度候选（fallback=true），必须自己看原图确认。"
                if fallback
                else "本地候选，必须自己看原图确认。"
            ),
        }
    finally:
        image.close()


def analyze_image(path: Path, settings: Settings | None = None) -> ImageReport:
    """旧版本机分析；v0.7 生产路径不再调用，仅保留给诊断/旧测试。

    失败时抛异常，由调用方决定降级。
    """
    if cv2 is None or np is None:  # pragma: no cover
        raise RuntimeError("本机缺少 OpenCV，无法分析图片")

    image = open_image(path)
    width, height = image.size
    if width < 32 or height < 32:
        return ImageReport(
            version=REPORT_VERSION,
            width=width,
            height=height,
            doc_type="photo",
            color=False,
            blur_score=None,
            brightness=0,
            shadow_score=0,
            issues=[
                ImageIssue(
                    code="too_small",
                    severity="confirm",
                    message="这张图片太小了，打印出来可能看不清，建议重新发原图。",
                )
            ],
        )

    scale = min(1.0, ANALYSIS_MAX_EDGE / max(width, height))
    work = image.convert("RGB")
    if scale < 1.0:
        work = work.resize(
            (max(1, int(width * scale)), max(1, int(height * scale))),
            resample=3,  # PIL.Image.Resampling.BICUBIC
        )
    array = np.asarray(work)
    gray = cv2.cvtColor(array, cv2.COLOR_RGB2GRAY)
    hsv = cv2.cvtColor(array, cv2.COLOR_RGB2HSV)
    frame_paper_ratio = _frame_paper_ratio(gray, hsv)

    quad = _detect_page_quad(gray)
    mask = _quad_mask(gray.shape[:2], quad)
    region = mask > 0
    saturation = float(hsv[:, :, 1][region].mean()) if region.any() else 0.0
    color = saturation > 28

    edges = cv2.Canny(cv2.GaussianBlur(gray, (3, 3), 0), 60, 160)
    edge_density = (
        float(edges[region].mean()) / 255.0 if region.any() else float((edges > 0).mean())
    )

    two_page = _detect_two_page(gray, quad)
    doc_type = _document_type(gray, saturation, edge_density, quad)

    page_aspect = None
    page_horizontal = False
    page_border_paper_ratio = 0.0
    if quad is not None:
        page_aspect, page_horizontal = _page_geometry(quad, width, height)
        page_border_paper_ratio = _page_border_paper_ratio(gray, hsv, quad)

    vision = None
    if (
        settings is not None
        and settings.image.vision_assist
        and quad is not None
        and doc_type == "document"
        and page_aspect is not None
        and page_aspect < 1.9
        and page_horizontal
    ):
        try:
            from app.imagepipe.vision import analyze_with_vision

            vision = analyze_with_vision(path, settings)
        except Exception:
            logger.exception("AI 视觉辅助失败，回退到本机规则")
    if vision is not None:
        if vision.page_count == 1:
            # 视觉模型确认是单页：压掉本机规则可能产生的“两页”误判。
            two_page = None
        elif vision.page_count == 2 and two_page is None:
            two_page = TwoPageInfo(split_x=0.5, confidence=0.8)
    suggested_rotation = vision.rotation if vision is not None else 0

    # 模糊度：低配电脑先缩小，结果更稳定。
    blur_gray = gray
    if max(blur_gray.shape) > 1000:
        factor = 1000.0 / max(blur_gray.shape)
        blur_gray = cv2.resize(
            blur_gray, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA
        )
    blur_score = float(cv2.Laplacian(blur_gray, cv2.CV_64F).var())

    brightness = (
        float(gray[region].mean()) if region.any() else float(gray.mean())
    )
    shadow_source = _mask_outside(gray, quad)
    background = cv2.GaussianBlur(
        cv2.resize(
            shadow_source,
            (max(1, gray.shape[1] // 8), max(1, gray.shape[0] // 8)),
        ),
        (0, 0),
        12,
    )
    background = cv2.resize(background, (gray.shape[1], gray.shape[0]))
    background_mean = float(background.mean()) or 1.0
    background_std = float(background.std())
    shadow_score = background_std / background_mean

    issues: list[ImageIssue] = []
    if doc_type == "document":
        if blur_score < 40:
            issues.append(
                ImageIssue(
                    code="blurry",
                    severity="confirm",
                    message="这张照片比较模糊，打印出来可能看不清，"
                    "建议重新拍一张或请老师发原图。",
                )
            )
        elif blur_score < 80:
            issues.append(
                ImageIssue(
                    code="slightly_blurry",
                    severity="notice",
                    message="这张照片稍微有点模糊，建议预览确认。",
                )
            )
        if brightness < 45:
            issues.append(
                ImageIssue(
                    code="too_dark",
                    severity="confirm",
                    message="照片太暗了，打印出来可能看不清，建议开灯重拍。",
                )
            )
        elif brightness < 65:
            issues.append(
                ImageIssue(
                    code="dark_notice",
                    severity="notice",
                    message="照片偏暗，已经自动提亮，建议预览确认。",
                )
            )
        if shadow_score > 0.22:
            issues.append(
                ImageIssue(
                    code="uneven_lighting",
                    severity="notice",
                    message="照片光照不太均匀，已经自动校正阴影。",
                )
            )

    if doc_type == "photo" and brightness > 248:
        issues.append(
            ImageIssue(
                code="overexposed",
                severity="notice",
                message="照片可能过曝或反光，建议确认文字是否清楚。",
            )
        )

    if (
        quad is not None
        and quad.confidence < 0.68
        and doc_type == "document"
        and quad.area_ratio < 0.95
    ):
        issues.append(
            ImageIssue(
                code="page_edge_uncertain",
                severity="notice",
                message="纸张边缘识别得不太确定，先按整张打印；建议在图片检查里预览确认。",
            )
        )
    if two_page is not None and two_page.confidence < 0.68:
        issues.append(
            ImageIssue(
                code="two_page_uncertain",
                severity="notice",
                message="这张照片可能拍到了两页，可以在图片检查里点“拆成两页”确认。",
            )
        )

    suggested_crop = (
        quad is not None
        and quad.confidence >= 0.68
        and 0.30 <= quad.area_ratio <= 0.975
        and (
            _crop_is_safe(gray, edges, quad)
            # 纸张占画面大部分、且是单页时，即使纸贴边也值得裁：
            # 透视拉直不会比原图丢更多内容，反而能去掉桌面/键盘。
            or (
                doc_type == "document"
                and quad.area_ratio >= 0.6
                and page_aspect is not None
                and page_aspect < 1.9
            )
        )
    )
    suggested_split = two_page is not None and two_page.confidence >= 0.68

    # 纸张没占满画幅（四边任意一边是桌面/背景）时，不能把整图当纸来做白底黑字。
    # 检测失败必须明确提示，而不是让用户以为“已自动优化”。
    if doc_type == "document" and quad is None and frame_paper_ratio < 0.6:
        issues.append(
            ImageIssue(
                code="page_not_found",
                severity="confirm",
                message="没有识别到纸张边缘，打印时会保留整张照片（桌面、背景等）。"
                "建议重拍或让对方发一张更平整的照片；也可以先用“用原图”打印整张照片。",
            )
        )
    if (
        doc_type == "document"
        and quad is not None
        and not suggested_crop
        and frame_paper_ratio < 0.6
        and not (vision is not None and vision.crop_to_page)
    ):
        issues.append(
            ImageIssue(
                code="crop_skipped",
                severity="notice",
                message="识别到纸张边缘，但画面里可能还有桌面/背景，所以没有自动裁边；"
                "建议在图片检查里预览确认。",
            )
        )
    if (
        doc_type == "document"
        and two_page is None
        and page_aspect is not None
        and page_aspect >= 1.9
        and page_horizontal
        and width >= height * 1.4
    ):
        issues.append(
            ImageIssue(
                code="two_page_uncertain",
                severity="confirm",
                message="这张横图可能是两页并排，直接打印会缩得比较小；"
                "可以在图片检查里点“拆成两页”。如果本来就是一整页，可以直接继续。",
            )
        )

    return ImageReport(
        version=REPORT_VERSION,
        width=width,
        height=height,
        doc_type=doc_type,
        color=color,
        blur_score=blur_score,
        brightness=brightness,
        shadow_score=shadow_score,
        frame_paper_ratio=frame_paper_ratio,
        page_aspect=page_aspect,
        page_border_paper_ratio=page_border_paper_ratio,
        page_quad=quad,
        two_page=two_page,
        vision_page_count=vision.page_count if vision is not None else None,
        vision_rotation=vision.rotation if vision is not None else None,
        vision_crop=vision.crop_to_page if vision is not None else None,
        vision_text_direction=(
            vision.text_direction if vision is not None else None
        ),
        vision_reason=vision.reason if vision is not None else None,
        issues=issues,
        suggested_crop=suggested_crop,
        suggested_split=suggested_split,
        suggested_rotation=suggested_rotation,
    )
