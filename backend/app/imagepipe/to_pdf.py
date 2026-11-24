"""把图片按顺序合成为 A4 PDF。

固定 300 DPI 画布 + 10mm 页边距，等比适配；不裁切内容。
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from app.imagepipe.enhance import open_image

A4_MM = (210.0, 297.0)


def _page_pixels(dpi: int) -> tuple[int, int]:
    width = round(A4_MM[0] / 25.4 * dpi)
    height = round(A4_MM[1] / 25.4 * dpi)
    return width, height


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

    page_w, page_h = _page_pixels(dpi)
    margin = round(margin_mm / 25.4 * dpi)
    usable_w = max(1, page_w - margin * 2)
    usable_h = max(1, page_h - margin * 2)

    pages: list[Image.Image] = []
    for path in image_paths:
        source = open_image(path)
        source.thumbnail((usable_w, usable_h), Image.Resampling.LANCZOS)
        if grayscale:
            source = source.convert("L")
        canvas = Image.new("L" if grayscale else "RGB", (page_w, page_h), 255)
        left = (page_w - source.width) // 2
        top = (page_h - source.height) // 2
        canvas.paste(source, (left, top))
        pages.append(canvas)

    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    first, rest = pages[0], pages[1:]
    first.save(
        output_pdf,
        "PDF",
        resolution=float(dpi),
        save_all=True,
        append_images=rest,
    )
    for page in pages:
        page.close()
    return output_pdf
