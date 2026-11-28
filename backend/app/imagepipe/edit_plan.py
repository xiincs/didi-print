"""图片 Agent 的编辑计划与状态。

所有图片先由视觉 Agent 阅读并分类，再决定是否优化。Agent 只修改这里的
``EditPlan``（旋转/裁剪/摆正/拆页/增强），真正的像素操作由本地确定性渲染器
执行。计划落库后，预览和打印都只重放这份计划，不再调用模型。

坐标约定：
- ``rotation`` 先执行（顺时针 0/90/180/270）；
- ``crop`` 的坐标相对“旋转后、裁剪前”的图片（归一化 0~1）；
- 用户手动四角（``ImageAdjustment.corners``）仍按旧约定相对原图，单独处理；
- ``split`` 的坐标相对“裁剪并摆正后”的图片；
- ``enhance`` 逐页执行。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal

from app.imagepipe.adjust import ImageAdjustment, normalize_corners

RENDER_VERSION = 10

PLAN_VERSION = 1
AI_VERSION = 1
MAX_SPLIT_PAGES = 4

AIStatus = Literal[
    "queued",
    "reviewing",
    "optimizing",
    "ready",
    "rejected",
    "failed",
    "skipped",
]
AIVerdict = Literal["clean", "printable", "other", "unreadable", "uncertain"]

ALL_STATUSES = {
    "queued",
    "reviewing",
    "optimizing",
    "ready",
    "rejected",
    "failed",
    "skipped",
}
ALL_VERDICTS = {"clean", "printable", "other", "unreadable", "uncertain"}
PENDING_STATUSES = {"queued", "reviewing", "optimizing"}
TERMINAL_STATUSES = {"ready", "rejected", "failed", "skipped"}

_CROP_MODES = {"none", "rect", "quad"}
_SPLIT_MODES = {"none", "columns", "rows", "grid"}


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _number(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _normalize_box(value: Any) -> tuple[float, float, float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        x0, y0, x1, y1 = (float(item) for item in value)
    except (TypeError, ValueError):
        return None
    x0, x1 = sorted((_clamp(x0, 0.0, 1.0), _clamp(x1, 0.0, 1.0)))
    y0, y1 = sorted((_clamp(y0, 0.0, 1.0), _clamp(y1, 0.0, 1.0)))
    if x1 - x0 < 0.02 or y1 - y0 < 0.02:
        return None
    return x0, y0, x1, y1


def box_area(box: tuple[float, float, float, float]) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def corners_bbox(corners: list[list[float]]) -> tuple[float, float, float, float]:
    xs = [float(point[0]) for point in corners]
    ys = [float(point[1]) for point in corners]
    return min(xs), min(ys), max(xs), max(ys)


@dataclass(frozen=True)
class CropPlan:
    mode: str = "none"  # none | rect | quad
    box: tuple[float, float, float, float] | None = None
    corners: tuple[tuple[float, float], ...] | None = None

    @classmethod
    def none(cls) -> CropPlan:
        return cls()

    @classmethod
    def rect(cls, box: Any) -> CropPlan:
        normalized = _normalize_box(box)
        if normalized is None:
            raise ValueError("裁剪框必须是 0~1 的 [左, 上, 右, 下]，且面积不能过小")
        if box_area(normalized) < 0.15:
            raise ValueError("裁剪框不能小于原图的 15%，避免裁掉作业内容")
        return cls(mode="rect", box=normalized)

    @classmethod
    def quad(cls, corners: Any) -> CropPlan:
        normalized = normalize_corners(corners)
        if normalized is None:
            raise ValueError("四角必须是四个不交叉、面积有效的点")
        bbox = corners_bbox(normalized)
        if box_area(bbox) < 0.15:
            raise ValueError("裁剪区域不能小于原图的 15%")
        return cls(
            mode="quad",
            corners=tuple((float(x), float(y)) for x, y in normalized),
        )

    @property
    def active(self) -> bool:
        return self.mode in {"rect", "quad"}

    @property
    def area_ratio(self) -> float:
        if self.mode == "rect" and self.box is not None:
            return box_area(self.box)
        if self.mode == "quad" and self.corners is not None:
            points = [[x, y] for x, y in self.corners]
            total = 0.0
            for index, (x1, y1) in enumerate(points):
                x2, y2 = points[(index + 1) % len(points)]
                total += x1 * y2 - x2 * y1
            return abs(total) / 2.0
        return 1.0

    def to_dict(self) -> dict[str, Any]:
        if self.mode == "rect" and self.box is not None:
            return {"mode": "rect", "box": list(self.box)}
        if self.mode == "quad" and self.corners is not None:
            return {
                "mode": "quad",
                "corners": [[x, y] for x, y in self.corners],
            }
        return {"mode": "none"}

    @classmethod
    def from_dict(cls, data: Any) -> CropPlan:
        if not isinstance(data, dict):
            return cls()
        mode = str(data.get("mode", "none"))
        try:
            if mode == "rect":
                return cls.rect(data.get("box"))
            if mode == "quad":
                return cls.quad(data.get("corners"))
        except ValueError:
            return cls()
        return cls()

    def describe(self) -> str | None:
        if self.mode == "rect":
            return "裁掉多余边缘"
        if self.mode == "quad":
            return "裁到纸边"
        return None


@dataclass(frozen=True)
class SplitPlan:
    mode: str = "none"  # none | columns | rows | grid
    pages: int = 1
    grid_rows: int = 1
    grid_cols: int = 1
    ratios: tuple[float, ...] | None = None

    @classmethod
    def none(cls) -> SplitPlan:
        return cls()

    @classmethod
    def columns(
        cls, pages: int, ratios: list[float] | tuple[float, ...] | None = None
    ) -> SplitPlan:
        pages = int(pages)
        if not 2 <= pages <= MAX_SPLIT_PAGES:
            raise ValueError(f"拆页数量必须在 2~{MAX_SPLIT_PAGES} 之间")
        normalized = _normalize_ratios(ratios, pages)
        return cls(
            mode="columns",
            pages=pages,
            grid_rows=1,
            grid_cols=pages,
            ratios=normalized,
        )

    @classmethod
    def rows(
        cls, pages: int, ratios: list[float] | tuple[float, ...] | None = None
    ) -> SplitPlan:
        pages = int(pages)
        if not 2 <= pages <= MAX_SPLIT_PAGES:
            raise ValueError(f"拆页数量必须在 2~{MAX_SPLIT_PAGES} 之间")
        normalized = _normalize_ratios(ratios, pages)
        return cls(
            mode="rows",
            pages=pages,
            grid_rows=pages,
            grid_cols=1,
            ratios=normalized,
        )

    @classmethod
    def grid(cls, rows: int, cols: int) -> SplitPlan:
        rows, cols = int(rows), int(cols)
        pages = rows * cols
        if rows < 1 or cols < 1 or not 2 <= pages <= MAX_SPLIT_PAGES:
            raise ValueError(f"网格拆页总数必须在 2~{MAX_SPLIT_PAGES} 之间")
        return cls(
            mode="grid", pages=pages, grid_rows=rows, grid_cols=cols
        )

    @property
    def active(self) -> bool:
        return self.mode != "none" and self.pages > 1

    @property
    def page_count(self) -> int:
        return max(1, int(self.pages)) if self.active else 1

    def to_dict(self) -> dict[str, Any]:
        if not self.active:
            return {"mode": "none", "pages": 1}
        payload: dict[str, Any] = {
            "mode": self.mode,
            "pages": self.pages,
        }
        if self.mode == "grid":
            payload.update({"rows": self.grid_rows, "cols": self.grid_cols})
        elif self.ratios:
            payload["ratios"] = list(self.ratios)
        return payload

    @classmethod
    def from_dict(cls, data: Any) -> SplitPlan:
        if not isinstance(data, dict):
            return cls()
        mode = str(data.get("mode", "none"))
        try:
            if mode == "columns":
                return cls.columns(int(data.get("pages", 2)), data.get("ratios"))
            if mode == "rows":
                return cls.rows(int(data.get("pages", 2)), data.get("ratios"))
            if mode == "grid":
                return cls.grid(
                    int(data.get("rows", 1)), int(data.get("cols", 2))
                )
        except (TypeError, ValueError):
            return cls()
        return cls()

    def describe(self) -> str | None:
        if not self.active:
            return None
        return f"拆成 {self.page_count} 页"


def _normalize_ratios(
    ratios: list[float] | tuple[float, ...] | None, pages: int
) -> tuple[float, ...] | None:
    if not ratios:
        return None
    values = sorted(_clamp(float(item), 0.05, 0.95) for item in ratios)
    if len(values) != pages - 1:
        raise ValueError(f"拆成 {pages} 页需要 {pages - 1} 条分割线")
    for left, right in zip(values, values[1:], strict=False):
        if right - left < 0.02:
            raise ValueError("分割线之间距离太小")
    return tuple(values)


@dataclass(frozen=True)
class EnhancePlan:
    contrast: float = 1.0
    sharpness: float = 1.0
    brightness: float = 1.0
    white_background: bool = False
    deshadow: bool = False

    @classmethod
    def identity(cls) -> EnhancePlan:
        return cls()

    @property
    def active(self) -> bool:
        return (
            abs(self.contrast - 1.0) > 0.01
            or abs(self.sharpness - 1.0) > 0.01
            or abs(self.brightness - 1.0) > 0.01
            or self.white_background
            or self.deshadow
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "contrast": round(_clamp(self.contrast, 0.8, 1.8), 3),
            "sharpness": round(_clamp(self.sharpness, 0.0, 2.0), 3),
            "brightness": round(_clamp(self.brightness, 0.8, 1.2), 3),
            "white_background": bool(self.white_background),
            "deshadow": bool(self.deshadow),
        }

    @classmethod
    def from_dict(cls, data: Any) -> EnhancePlan:
        if not isinstance(data, dict):
            return cls()
        return cls(
            contrast=_clamp(_number(data.get("contrast"), 1.0), 0.8, 1.8),
            sharpness=_clamp(_number(data.get("sharpness"), 1.0), 0.0, 2.0),
            brightness=_clamp(_number(data.get("brightness"), 1.0), 0.8, 1.2),
            white_background=bool(data.get("white_background", False)),
            deshadow=bool(data.get("deshadow", False)),
        )

    def actions(self) -> list[str]:
        result: list[str] = []
        if self.white_background:
            result.append("白底黑字")
        elif self.deshadow:
            result.append("去阴影")
        if abs(self.contrast - 1.0) > 0.01:
            result.append("调对比度")
        if abs(self.sharpness - 1.0) > 0.01:
            result.append("调锐度")
        if abs(self.brightness - 1.0) > 0.01:
            result.append("调亮度")
        return result


MAX_ERASE_REGIONS = 16
MAX_ERASE_AREA = 0.6


def _normalize_erase_box(value: Any) -> tuple[float, float, float, float] | None:
    """擦除框允许很薄的黑边：最小边长 0.1%，最大面积 50%。"""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        x0, y0, x1, y1 = (float(item) for item in value)
    except (TypeError, ValueError):
        return None
    x0, x1 = sorted((_clamp(x0, 0.0, 1.0), _clamp(x1, 0.0, 1.0)))
    y0, y1 = sorted((_clamp(y0, 0.0, 1.0), _clamp(y1, 0.0, 1.0)))
    if x1 - x0 < 0.001 or y1 - y0 < 0.001:
        return None
    if box_area((x0, y0, x1, y1)) > 0.5:
        return None
    return x0, y0, x1, y1


@dataclass(frozen=True)
class EraserRegion:
    """一个白色矩形擦除区域；坐标相对最终页面（拆页后的第 page 页）。"""

    page: int = 1
    box: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)

    @classmethod
    def create(cls, page: int, box: Any) -> EraserRegion:
        normalized = _normalize_erase_box(box)
        if normalized is None:
            raise ValueError(
                "擦除框必须是 0~1 的 [左,上,右,下]，有实际面积且不超过页面 50%"
            )
        page = int(page)
        if not 1 <= page <= MAX_SPLIT_PAGES:
            raise ValueError(f"擦除页码必须在 1~{MAX_SPLIT_PAGES} 之间")
        return cls(page=page, box=normalized)

    def to_dict(self) -> dict[str, Any]:
        return {"page": self.page, "box": list(self.box)}

    @classmethod
    def from_dict(cls, data: Any) -> EraserRegion | None:
        if not isinstance(data, dict):
            return None
        try:
            return cls.create(int(data.get("page", 1)), data.get("box"))
        except (TypeError, ValueError):
            return None


@dataclass(frozen=True)
class ErasePlan:
    """按页记录的白底矩形擦除；用于去掉纸边黑边、键盘残留、污点等。"""

    regions: tuple[EraserRegion, ...] = ()

    @property
    def active(self) -> bool:
        return bool(self.regions)

    @property
    def total_area(self) -> float:
        return sum(box_area(region.box) for region in self.regions)

    def for_page(self, page: int) -> list[EraserRegion]:
        return [region for region in self.regions if region.page == page]

    def extended(
        self, regions: list[EraserRegion], *, max_page: int
    ) -> ErasePlan:
        merged = self.regions + tuple(regions)
        if len(merged) > MAX_ERASE_REGIONS:
            raise ValueError(f"擦除区域最多 {MAX_ERASE_REGIONS} 个")
        if any(region.page > max_page for region in merged):
            raise ValueError(f"擦除页码不能超过当前页数 {max_page}")
        areas: dict[int, float] = {}
        for region in merged:
            areas[region.page] = areas.get(region.page, 0.0) + box_area(region.box)
        if any(area > MAX_ERASE_AREA for area in areas.values()):
            raise ValueError(
                f"每页擦除面积不能超过 {int(MAX_ERASE_AREA * 100)}%"
            )
        return ErasePlan(regions=merged)

    def to_dict(self) -> dict[str, Any]:
        return {"regions": [region.to_dict() for region in self.regions]}

    @classmethod
    def from_dict(cls, data: Any) -> ErasePlan:
        if not isinstance(data, dict):
            return cls()
        raw = data.get("regions")
        if not isinstance(raw, list):
            return cls()
        regions: list[EraserRegion] = []
        for item in raw[:MAX_ERASE_REGIONS]:
            region = EraserRegion.from_dict(item)
            if region is not None:
                regions.append(region)
        return cls(regions=tuple(regions))

    def actions(self) -> list[str]:
        return [f"擦除 {len(self.regions)} 处"] if self.regions else []


@dataclass(frozen=True)
class EditPlan:
    version: int = PLAN_VERSION
    rotation: int = 0
    crop: CropPlan = field(default_factory=CropPlan)
    deskew: float = 0.0
    split: SplitPlan = field(default_factory=SplitPlan)
    # 拆页时每页 source 四周额外保留的安全边距（比例）。
    # 新版版面计划不再预裁内容，而是把页面区域外扩后再交给单页 Agent；
    # 旧计划为 0，保持原来的紧切渲染路径。
    page_overscan: float = 0.0
    enhance: EnhancePlan = field(default_factory=EnhancePlan)
    erasures: ErasePlan = field(default_factory=ErasePlan)

    @classmethod
    def identity(cls) -> EditPlan:
        return cls()

    @property
    def page_count(self) -> int:
        return self.split.page_count

    @property
    def is_identity(self) -> bool:
        return (
            self.rotation % 360 == 0
            and not self.crop.active
            and abs(self.deskew) < 0.01
            and not self.split.active
            and self.page_overscan <= 0.0
            and not self.enhance.active
            and not self.erasures.active
        )

    def actions(self) -> list[str]:
        result: list[str] = []
        if self.rotation:
            result.append(f"旋转 {self.rotation}°")
        if abs(self.deskew) >= 0.1:
            result.append("微调摆正")
        if self.crop.describe():
            result.append(self.crop.describe() or "")
        if self.split.describe():
            result.append(self.split.describe() or "")
        result.extend(self.enhance.actions())
        result.extend(self.erasures.actions())
        return [item for item in result if item]

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "rotation": self.rotation,
            "crop": self.crop.to_dict(),
            "deskew": round(self.deskew, 2),
            "split": self.split.to_dict(),
            "page_overscan": round(self.page_overscan, 3),
            "enhance": self.enhance.to_dict(),
            "erasures": self.erasures.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Any) -> EditPlan:
        if not isinstance(data, dict):
            return cls()
        rotation = data.get("rotation", 0)
        if rotation not in {0, 90, 180, 270}:
            rotation = 0
        return cls(
            rotation=int(rotation),
            crop=CropPlan.from_dict(data.get("crop")),
            deskew=_clamp(_number(data.get("deskew"), 0.0), -15.0, 15.0),
            split=SplitPlan.from_dict(data.get("split")),
            page_overscan=_clamp(
                _number(data.get("page_overscan"), 0.0), 0.0, 0.1
            ),
            enhance=EnhancePlan.from_dict(data.get("enhance")),
            erasures=ErasePlan.from_dict(data.get("erasures")),
        )

    def with_rotation(self, degrees: int) -> EditPlan:
        if degrees not in {0, 90, 180, 270}:
            raise ValueError("旋转角度只能是 0/90/180/270")
        if degrees == self.rotation:
            return self
        # 旋转后裁剪坐标、拆页方向和按页擦除坐标都会变化，清掉让 Agent 重新确认。
        return replace(
            self,
            rotation=degrees,
            crop=CropPlan(),
            deskew=0.0,
            split=SplitPlan(),
            page_overscan=0.0,
            erasures=ErasePlan(),
        )

    def with_crop(self, crop: CropPlan) -> EditPlan:
        # 保留拆页：裁剪微调后分割比例通常仍成立，Agent 会看到拆页预览并自行纠正；
        # 直接清掉会让模型在步数预算内反复重拆。旋转仍会清空拆页。
        # 擦除坐标相对最终页面，裁剪一变就失效，必须清掉，避免擦到文字。
        if crop == self.crop:
            return self
        return replace(self, crop=crop, erasures=ErasePlan())

    def with_split(self, split: SplitPlan) -> EditPlan:
        # 拆页改变每页坐标，按页擦除随之失效。
        if split == self.split:
            return self
        return replace(self, split=split, erasures=ErasePlan())

    def with_deskew(self, angle: float) -> EditPlan:
        # 摆正会平移/旋转页面内容，旧的擦除框不再对齐。
        value = _clamp(float(angle), -15.0, 15.0)
        if abs(value - self.deskew) < 1e-9:
            return self
        return replace(self, deskew=value, erasures=ErasePlan())

    def with_enhance(self, enhance: EnhancePlan) -> EditPlan:
        # 增强不改变页内几何，擦除框继续有效；擦除在增强之后执行。
        return replace(self, enhance=enhance)

    def with_erasures(self, erasures: ErasePlan) -> EditPlan:
        return replace(self, erasures=erasures)


@dataclass
class ImageAIResult:
    """一张图片的 Agent 判断与编辑结果；存放在 ``files.meta.image_ai``。"""

    version: int = AI_VERSION
    status: str = "queued"
    verdict: str | None = None
    reason: str = ""
    confidence: float | None = None
    plan: EditPlan = field(default_factory=EditPlan)
    summary: str = ""
    warnings: list[str] = field(default_factory=list)
    # Agent 明确认为打印前需要家人检查（可能切字/缺内容/严重看不清）。
    # 普通提示（字迹偏淡、以后可重拍等）只进 warnings，不点亮黄色叹号。
    attention: bool = False
    # 后台 Agent 当前正在做什么（中文短句）；首页据此显示实时进度。
    # 终态结果会清空，避免卡片一直停在“整理中”。
    activity: str = ""
    steps: int = 0
    elapsed_ms: int = 0
    model: str = ""
    reviewed_at: str | None = None
    error: str | None = None
    # 拆页后的逐页计划；为空表示沿用旧的单一全局计划。
    pages: list[PageAIResult] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "status": self.status,
            "verdict": self.verdict,
            "reason": self.reason[:200],
            "confidence": (
                round(float(self.confidence), 3)
                if self.confidence is not None
                else None
            ),
            "plan": self.plan.to_dict(),
            "summary": self.summary[:300],
            "warnings": [item[:200] for item in self.warnings[:10]],
            "attention": bool(self.attention),
            "activity": self.activity[:80],
            "steps": int(self.steps),
            "elapsed_ms": int(self.elapsed_ms),
            "model": self.model,
            "reviewed_at": self.reviewed_at,
            "error": self.error[:300] if self.error else None,
            "pages": [page.to_dict() for page in self.pages],
        }

    @classmethod
    def from_dict(cls, data: Any) -> ImageAIResult | None:
        if not isinstance(data, dict):
            return None
        if int(data.get("version", 0) or 0) != AI_VERSION:
            return None
        status = str(data.get("status", "failed"))
        if status not in ALL_STATUSES:
            status = "failed"
        verdict = data.get("verdict")
        if verdict not in ALL_VERDICTS:
            verdict = None
        warnings = data.get("warnings")
        pages_raw = data.get("pages")
        pages: list[PageAIResult] = []
        if isinstance(pages_raw, list):
            for index, item in enumerate(pages_raw, start=1):
                page = PageAIResult.from_dict(item)
                if page is not None:
                    if page.index <= 0:
                        page.index = index
                    pages.append(page)
        return cls(
            status=status,
            verdict=str(verdict) if verdict else None,
            reason=str(data.get("reason", "")),
            confidence=(
                _number(data.get("confidence"), 0.0)
                if data.get("confidence") is not None
                else None
            ),
            plan=EditPlan.from_dict(data.get("plan")),
            summary=str(data.get("summary", "")),
            warnings=(
                [str(item) for item in warnings if isinstance(item, str)]
                if isinstance(warnings, list)
                else []
            ),
            attention=bool(data.get("attention", False)),
            activity=str(data.get("activity", ""))[:80],
            steps=int(data.get("steps", 0) or 0),
            elapsed_ms=int(data.get("elapsed_ms", 0) or 0),
            model=str(data.get("model", "")),
            reviewed_at=(
                str(data.get("reviewed_at"))
                if data.get("reviewed_at") is not None
                else None
            ),
            error=str(data.get("error")) if data.get("error") else None,
            pages=pages,
        )

    @classmethod
    def from_meta(cls, meta: dict[str, Any] | None) -> ImageAIResult | None:
        if not meta:
            return None
        return cls.from_dict(meta.get("image_ai"))

    @classmethod
    def new(cls, status: str = "queued", activity: str = "") -> ImageAIResult:
        return cls(
            status=status, activity=activity[:80], reviewed_at=_now_iso()
        )

    @property
    def pending(self) -> bool:
        return self.status in PENDING_STATUSES

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES

    @property
    def hidden(self) -> bool:
        """非学习内容默认隐藏；即使 Agent 中途失败，已给出的判断仍然有效。"""
        return self.verdict == "other"

    @property
    def needs_attention(self) -> bool:
        # 黄色叹号只表示“打印前最好看一眼”。不能再按“建议/重拍”这类字样
        # 判断：Agent 的流程提示、以后可重拍的普通建议会让几乎每张图都亮灯。
        # 只有分类必须确认、整理失败、或 Agent 显式标记时才提醒。
        if self.verdict in {"unreadable", "uncertain"}:
            return True
        if self.status == "failed":
            return True
        if any(page.status == "failed" for page in self.pages):
            return True
        if any(page.attention for page in self.pages):
            return True
        return bool(self.attention)

    @property
    def printable(self) -> bool:
        return self.verdict == "printable"

    @property
    def page_plans(self) -> list[EditPlan]:
        """拆页后的逐页计划，按页码排序；旧记录返回空列表。"""
        return [
            page.plan
            for page in sorted(self.pages, key=lambda item: item.index)
        ]

    def page_plan(self, index: int) -> EditPlan | None:
        for page in self.pages:
            if page.index == index:
                return page.plan
        return None

    def actions(self) -> list[str]:
        if self.verdict == "clean":
            return ["无需优化"]
        if self.verdict == "other":
            return ["非学习内容"]
        if self.verdict in {"unreadable", "uncertain"}:
            return ["按原图打印"]
        actions = self.plan.actions()
        page_actions: list[str] = []
        for page in sorted(self.pages, key=lambda item: item.index):
            items = page.plan.actions()
            if items and not page.plan.is_identity:
                page_actions.append(f"第{page.index}页：" + "、".join(items))
        if page_actions:
            return [*actions, *page_actions]
        if self.plan.is_identity:
            return ["按原图打印"]
        return actions or ["按原图打印"]


@dataclass
class PageAIResult:
    """拆页后单独处理的一页；子 Agent 只看到这一页，坐标也只相对这一页。"""

    index: int = 1
    plan: EditPlan = field(default_factory=EditPlan)
    status: str = "ready"
    summary: str = ""
    warnings: list[str] = field(default_factory=list)
    attention: bool = False
    steps: int = 0
    elapsed_ms: int = 0
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": int(self.index),
            "plan": self.plan.to_dict(),
            "status": self.status,
            "summary": self.summary[:300],
            "warnings": [item[:200] for item in self.warnings[:10]],
            "attention": bool(self.attention),
            "steps": int(self.steps),
            "elapsed_ms": int(self.elapsed_ms),
            "error": self.error[:300] if self.error else None,
        }

    @classmethod
    def from_dict(cls, data: Any) -> PageAIResult | None:
        if not isinstance(data, dict):
            return None
        status = str(data.get("status", "ready"))
        if status not in {"optimizing", "ready", "failed"}:
            status = "failed"
        warnings = data.get("warnings")
        try:
            index = int(data.get("index", 1) or 1)
        except (TypeError, ValueError):
            index = 1
        return cls(
            index=index,
            plan=EditPlan.from_dict(data.get("plan")),
            status=status,
            summary=str(data.get("summary", "")),
            warnings=(
                [str(item) for item in warnings if isinstance(item, str)]
                if isinstance(warnings, list)
                else []
            ),
            attention=bool(data.get("attention", False)),
            steps=int(data.get("steps", 0) or 0),
            elapsed_ms=int(data.get("elapsed_ms", 0) or 0),
            error=str(data.get("error")) if data.get("error") else None,
        )

    @classmethod
    def from_agent_result(
        cls, result: ImageAIResult, *, index: int
    ) -> PageAIResult:
        return cls(
            index=index,
            plan=result.plan,
            status=result.status,
            summary=result.summary,
            warnings=list(result.warnings),
            attention=bool(result.attention),
            steps=result.steps,
            elapsed_ms=result.elapsed_ms,
            error=result.error,
        )


@dataclass(frozen=True)
class EffectivePlan:
    """预览/打印真正执行的计划；用户手动调整优先于 Agent。"""

    plan: EditPlan
    adjustment: ImageAdjustment
    # 手动四角按原图坐标，先裁剪再旋转（兼容旧的四角编辑器）。
    manual_corners: list[list[float]] | None = None
    original: bool = False
    ai: ImageAIResult | None = None
    # 拆页后每个子 Agent 的独立计划；按 page-1 索引。
    page_plans: tuple[EditPlan, ...] = ()

    @property
    def page_count(self) -> int:
        return 1 if self.original else self.plan.page_count

    @property
    def rotation(self) -> int:
        return 0 if self.original else self.plan.rotation

    @property
    def manual_override(self) -> bool:
        """用户是否显式改过方向/裁剪/拆页（手动四角也算）。"""
        return bool(
            self.manual_corners
            or self.adjustment.rotation
            or self.adjustment.crop == "none"
            or self.adjustment.split in {"always", "never"}
        )

    def page_plan(self, page: int) -> EditPlan | None:
        index = int(page) - 1
        if index < 0 or index >= len(self.page_plans):
            return None
        return self.page_plans[index]

    @property
    def actions(self) -> list[str]:
        if self.original:
            return ["按原图打印"]
        if self.manual_override:
            actions: list[str] = []
            if self.plan.rotation:
                actions.append(f"旋转 {self.plan.rotation}°")
            if self.manual_corners:
                actions.append("手动裁边")
            elif self.plan.crop.describe():
                actions.append(self.plan.crop.describe() or "")
            if self.plan.split.describe():
                actions.append(self.plan.split.describe() or "")
            actions.extend(self.plan.enhance.actions())
            return [item for item in actions if item] or ["按原图打印"]
        if self.ai is not None and self.ai.verdict in {
            "clean",
            "other",
            "unreadable",
            "uncertain",
        }:
            return self.ai.actions()
        actions = self.plan.actions()
        page_actions: list[str] = []
        for index, page_plan in enumerate(self.page_plans, start=1):
            items = page_plan.actions()
            if items and not page_plan.is_identity:
                page_actions.append(f"第{index}页：" + "、".join(items))
        if page_actions:
            return [*actions, *page_actions]
        return actions or ["按原图打印"]


# 进度文案每次模型/工具调用都会变化，但它不影响渲染结果；不排除的话，
# 每次上报进度都会让预览缓存失效并触发一次无意义的重绘。
_REVISION_IGNORED_AI_KEYS = {"activity"}


def _revision_ai(meta: dict[str, Any] | None) -> Any:
    ai = meta.get("image_ai") if meta else None
    if not isinstance(ai, dict):
        return ai
    return {
        key: value
        for key, value in ai.items()
        if key not in _REVISION_IGNORED_AI_KEYS
    }


def ai_revision(sha256: str, meta: dict[str, Any] | None) -> str:
    """预览缓存版本：AI 计划或手动调整变化时自动失效。"""
    meta = meta or {}
    payload = {
        "sha": sha256,
        "ai": _revision_ai(meta),
        "adjustment": meta.get("image_adjustment"),
        "plan_version": PLAN_VERSION,
        "render_version": RENDER_VERSION,
    }
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def resolve_effective_plan(
    meta: dict[str, Any] | None,
    *,
    settings: Any | None = None,
) -> EffectivePlan:
    """合并 Agent 计划与用户手动调整；没有 Agent 结果时按原图。"""
    del settings  # 保留签名，方便调用方统一传配置。
    meta = meta or {}
    ai = ImageAIResult.from_meta(meta)
    adjustment = ImageAdjustment.from_meta(meta)

    if adjustment.mode == "original":
        return EffectivePlan(
            plan=EditPlan.identity(),
            adjustment=adjustment,
            original=True,
            ai=ai,
        )

    plan = (
        ai.plan
        if ai is not None and ai.verdict == "printable"
        else EditPlan.identity()
    )

    manual_corners = None if adjustment.crop == "none" else adjustment.corners
    if manual_corners:
        # 手动四角走原图坐标，渲染器会先裁再旋转；这里不再叠加 Agent 裁剪。
        # 页面几何已变，按页擦除坐标失效，清掉避免擦到文字。
        plan = replace(plan, crop=CropPlan(), erasures=ErasePlan())
        # 但“手动四角”只覆盖几何，不应该把 AI 的增强也一起丢掉。否则
        # 用户一旦手动调过四角，最终图会静默退回无增强的原图。
        if ai is not None and ai.verdict == "printable":
            page_enhance = next(
                (
                    page.plan.enhance
                    for page in sorted(ai.pages, key=lambda item: item.index)
                    if page.plan.enhance.active
                ),
                None,
            )
            if page_enhance is not None:
                plan = replace(plan, enhance=page_enhance)

    if adjustment.rotation and adjustment.rotation != plan.rotation:
        # 手动旋转会改变裁剪/拆页的坐标，清掉让用户重新确认，避免错裁。
        plan = plan.with_rotation(int(adjustment.rotation))
    if adjustment.crop == "none":
        plan = replace(plan, crop=CropPlan(), erasures=ErasePlan())
    if adjustment.split == "never":
        plan = replace(plan, split=SplitPlan(), erasures=ErasePlan())
    elif adjustment.split == "always" and plan.split.page_count < 2:
        plan = replace(plan, split=SplitPlan.columns(2), erasures=ErasePlan())

    # 拆页后的逐页计划只在“全自动”时生效。用户一旦手动改方向/裁剪/拆页，
    # 页内坐标不再可靠，退回全局计划，避免手动操作和逐页计划互相打架。
    page_plans: tuple[EditPlan, ...] = ()
    if (
        ai is not None
        and ai.verdict == "printable"
        and ai.pages
        and manual_corners is None
        and not adjustment.rotation
        and adjustment.crop != "none"
        and adjustment.split == "auto"
    ):
        page_plans = tuple(
            page.plan for page in sorted(ai.pages, key=lambda item: item.index)
        )

    return EffectivePlan(
        plan=plan,
        adjustment=adjustment,
        manual_corners=manual_corners,
        ai=ai,
        page_plans=page_plans,
    )
