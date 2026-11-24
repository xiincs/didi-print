"""测试用转换器：PDF 原样复制，其他格式生成带说明的占位 PDF。"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from app.docpipe.base import ConverterError, ConverterUnavailable

logger = logging.getLogger(__name__)


class MockConverter:
    name = "mock"

    def available(self) -> bool:
        return True

    def convert(self, source: Path, output_dir: Path, timeout_seconds: int) -> Path:
        output_dir.mkdir(parents=True, exist_ok=True)
        destination = output_dir / f"{source.stem}.pdf"
        if source.suffix.lower() == ".pdf":
            shutil.copy2(source, destination)
            return destination
        try:
            import pymupdf as fitz
        except ImportError as exc:
            raise ConverterUnavailable("Mock 转换需要 PyMuPDF。") from exc
        try:
            document = fitz.open()
            page = document.new_page()
            page.insert_text((72, 72), "MOCK CONVERSION", fontsize=20)
            page.insert_text((72, 110), f"source: {source.name}", fontsize=12)
            document.save(destination)
            document.close()
        except Exception as exc:
            raise ConverterError(f"Mock 转换失败：{exc}") from exc
        return destination
