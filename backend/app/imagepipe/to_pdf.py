"""把图片按顺序合成为 A4 PDF。

固定 300 DPI 画布 + 10mm 页边距，等比适配；不裁切内容。
具体排版逻辑在 :func:`app.imagepipe.adjust.compose_page`，这里保留
``images_to_pdf`` 以兼容既有调用。
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from app.imagepipe.adjust import pil_pages_to_pdf
from app.imagepipe.enhance import open_image


def images_to_pdf(
    image_paths: list[Path],
    output_pdf: Path,
    *,
    dpi: int = 300,
    margin_mm: float = 10.0,
    grayscale: bool = False,
) -> Path:
    if not image_paths:
        raise ValueError("没有可合成的图片")

    pages: list[Image.Image] = []
    try:
        for path in image_paths:
            pages.append(open_image(path))
        return pil_pages_to_pdf(
            pages,
            output_pdf,
            dpi=dpi,
            margin_mm=margin_mm,
            grayscale=grayscale,
        )
    finally:
        for page in pages:
            page.close()
