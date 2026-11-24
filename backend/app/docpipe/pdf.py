"""PDF 页面分析（PyMuPDF）。"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)


class PdfAnalysisError(RuntimeError):
    pass


@dataclass(frozen=True)
class PdfInfo:
    page_count: int
    encrypted: bool
    page_sizes: list[tuple[float, float]] = field(default_factory=list)
    has_text: bool = False


def analyze_pdf(path: Path, *, max_pages: int = 50) -> PdfInfo:
    try:
        import pymupdf as fitz
    except ImportError as exc:  # pragma: no cover - 依赖未安装时给出明确提示
        raise PdfAnalysisError("缺少 PyMuPDF，无法分析 PDF。") from exc

    try:
        document = fitz.open(path)
    except Exception as exc:
        raise PdfAnalysisError(f"PDF 无法打开：{exc}") from exc

    with document:
        encrypted = bool(document.needs_pass) or bool(document.is_encrypted)
        if encrypted and document.needs_pass:
            return PdfInfo(page_count=0, encrypted=True)
        sizes: list[tuple[float, float]] = []
        has_text = False
        for index, page in enumerate(document):
            if index >= max_pages:
                break
            rect = page.rect
            sizes.append((round(rect.width, 1), round(rect.height, 1)))
            if not has_text and page.get_text("text").strip():
                has_text = True
        return PdfInfo(
            page_count=document.page_count,
            encrypted=encrypted,
            page_sizes=sizes,
            has_text=has_text,
        )
