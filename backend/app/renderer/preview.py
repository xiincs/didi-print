"""PDF 首页缩略图（PyMuPDF）。"""

from __future__ import annotations

from pathlib import Path


class PreviewError(RuntimeError):
    pass


def make_thumbnail(
    pdf_path: Path,
    output_png: Path,
    *,
    page_index: int = 0,
    max_width: int = 900,
) -> Path:
    try:
        import pymupdf as fitz
    except ImportError as exc:
        raise PreviewError("缺少 PyMuPDF，无法生成预览。") from exc

    try:
        document = fitz.open(pdf_path)
    except Exception as exc:
        raise PreviewError(f"无法打开 PDF：{exc}") from exc

    with document:
        if document.page_count == 0:
            raise PreviewError("PDF 没有页面。")
        index = min(max(0, page_index), document.page_count - 1)
        page = document[index]
        zoom = max_width / page.rect.width if page.rect.width else 1.0
        matrix = fitz.Matrix(zoom, zoom)
        pixmap = page.get_pixmap(matrix=matrix, alpha=False)
        output_png.parent.mkdir(parents=True, exist_ok=True)
        pixmap.save(str(output_png))
    return output_png
