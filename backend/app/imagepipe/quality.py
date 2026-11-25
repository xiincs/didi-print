"""本地图片质量评估：模糊、过暗。不上传图片。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageStat

from app.imagepipe.enhance import open_image


@dataclass(frozen=True)
class QualityReport:
    width: int
    height: int
    blur_score: float | None
    brightness: float
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.warnings


def _blur_score(image: Image.Image) -> float | None:
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None
    gray = np.asarray(image.convert("L"))
    if gray.size == 0:
        return None
    # 低配电脑：缩小后再算方差，结果更稳定也更快。
    if max(gray.shape) > 1200:
        scale = 1200 / max(gray.shape)
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def assess_image(path: Path) -> QualityReport:
    image = open_image(path)
    width, height = image.size
    blur = _blur_score(image)
    gray = image.convert("L")
    brightness = ImageStat.Stat(gray).mean[0] if width * height else 0.0

    warnings: list[str] = []
    if blur is not None and blur < 70:
        warnings.append("这张照片可能有点模糊，建议重拍或先预览确认。")
    if brightness < 55:
        warnings.append("照片偏暗，可以开灯重拍，或继续用增强后的效果打印。")
    elif brightness > 235:
        warnings.append("照片可能过曝/反光，建议确认文字是否清楚。")
    return QualityReport(
        width=width,
        height=height,
        blur_score=round(blur, 1) if blur is not None else None,
        brightness=round(brightness, 1),
        warnings=warnings,
    )
