"""温和增强：方向、降采样、灰度、对比度。

默认不做激进二值化，避免抹掉铅笔手写和图表浅色线条。透视矫正、去阴影、
双页拆分属于后续增强项（需要 OpenCV 实测调参）。
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageEnhance, ImageOps


def _register_heif() -> None:
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
    except ImportError:
        pass


def open_image(path: Path) -> Image.Image:
    _register_heif()
    image = Image.open(path)
    image = ImageOps.exif_transpose(image)
    if image.mode not in {"RGB", "L"}:
        image = image.convert("RGB")
    return image


def resize_long_edge(image: Image.Image, max_long_edge: int) -> Image.Image:
    width, height = image.size
    longest = max(width, height)
    if longest <= max_long_edge:
        return image
    scale = max_long_edge / longest
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    return image.resize(size, Image.Resampling.LANCZOS)


def enhance_mild(image: Image.Image, *, grayscale: bool = False) -> Image.Image:
    """保留细节的温和增强。"""
    if grayscale:
        image = ImageOps.grayscale(image)
    image = ImageOps.autocontrast(image, cutoff=1)
    image = ImageEnhance.Contrast(image).enhance(1.08)
    image = ImageEnhance.Sharpness(image).enhance(1.05)
    return image


def save_debug_image(image: Image.Image, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if image.mode == "L":
        image.save(destination, quality=90)
    else:
        image.convert("RGB").save(destination, quality=90)
