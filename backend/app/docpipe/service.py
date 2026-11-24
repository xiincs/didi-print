"""文档转换编排：按配置选择后端，失败时给出可操作的中文提示。"""

from __future__ import annotations

import logging
from pathlib import Path

from app.config import Settings
from app.docpipe.base import ConversionResult, ConverterError, ConverterUnavailable, DocConverter
from app.docpipe.libreoffice import LibreOfficeConverter
from app.docpipe.mock import MockConverter
from app.docpipe.pdf import PdfAnalysisError, PdfInfo, analyze_pdf
from app.docpipe.remote import RemoteConverter
from app.docpipe.word_com import WordComConverter

logger = logging.getLogger(__name__)

SUPPORTED_DOC_SUFFIXES = {".doc", ".docx", ".rtf"}


class DocPipeline:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._converters: dict[str, DocConverter] = {
            "libreoffice": LibreOfficeConverter(settings),
            "word-com": WordComConverter(),
            "remote": RemoteConverter(settings),
            "mock": MockConverter(),
        }

    def _select_converter(self) -> DocConverter:
        configured = self.settings.converter.backend
        if configured != "auto":
            converter = self._converters[configured]
            if not converter.available():
                raise ConverterUnavailable(
                    f"文档转换后端 {configured} 不可用，请检查安装或修改配置。"
                )
            return converter

        for name in ("libreoffice", "word-com"):
            converter = self._converters[name]
            if converter.available():
                return converter
        raise ConverterUnavailable(
            "没有可用的文档转换器：请安装 LibreOffice portable，"
            "或在使用 Word 的电脑上启用 Word COM。"
        )

    def to_pdf(self, source: Path, output_dir: Path) -> ConversionResult:
        suffix = source.suffix.lower()
        if suffix == ".pdf":
            return ConversionResult(pdf_path=source, backend="native")
        if suffix not in SUPPORTED_DOC_SUFFIXES:
            raise ConverterError(f"暂不支持转换 {suffix or '未知'} 文件。")

        converter = self._select_converter()
        logger.info("使用 %s 转换 %s", converter.name, source.name)
        pdf_path = converter.convert(
            source, output_dir, self.settings.converter.timeout_seconds
        )
        try:
            info = analyze_pdf(pdf_path)
        except PdfAnalysisError as exc:
            raise ConverterError(str(exc)) from exc
        if info.encrypted:
            raise ConverterError("转换后的 PDF 已加密，无法打印；请换一份文件。")
        return ConversionResult(pdf_path=pdf_path, backend=converter.name)

    def analyze(self, pdf_path: Path) -> PdfInfo:
        return analyze_pdf(pdf_path)
