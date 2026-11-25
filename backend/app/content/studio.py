"""内容工作台：检索 → 拼音 → 注音 HTML → PDF 缓存。

模板只接受结构化数据；所有文本经过 Jinja 自动转义，不执行模型生成的代码。
"""

from __future__ import annotations

import hashlib
import logging
import time
from pathlib import Path

from app.config import Settings
from app.content.design import (
    block_css,
    build_page_number_css,
    grid_cell_metrics,
    resolve_design,
)
from app.content.models import (
    CustomBlock,
    CustomDocument,
    DocumentBlockType,
    PageNumberMode,
    Poem,
    PoemOptions,
    PoemSearchResult,
    RenderedDocument,
)
from app.content.poem import PoemService
from app.renderer.edge_pdf import render_html_to_pdf
from app.renderer.html import render_template

logger = logging.getLogger(__name__)


class ContentError(RuntimeError):
    """内容生成失败，消息可展示给家人。"""


class ContentStudio:
    def __init__(self, settings: Settings, poems: PoemService) -> None:
        self.settings = settings
        self.poems = poems

    async def search_poems(self, query: str) -> PoemSearchResult:
        result = await self.poems.search(query)
        return result

    def render_poem(self, poem: Poem, options: PoemOptions) -> RenderedDocument:
        if not poem.source_url:
            raise ContentError("这首诗没有可靠来源，不能打印。请换一首或粘贴文本。")
        annotated, warnings = self.poems.annotate(poem)
        if poem.variant_note:
            warnings = [*warnings, f"版本提示：{poem.variant_note}"]
        html = render_template(
            "poem.html",
            {
                "poem": poem,
                "options": options,
                "annotated_lines": annotated,
                "warnings": warnings,
            },
        )
        cache_key = hashlib.sha256(
            f"{poem.id}\x00{options.model_dump_json()}\x00{html}".encode()
        ).hexdigest()[:20]
        return RenderedDocument(
            title=f"{poem.title}（注音版）",
            html=html,
            cache_key=cache_key,
            source_url=poem.source_url,
            warnings=warnings,
        )

    def render_poem_pdf(
        self, poem: Poem, options: PoemOptions
    ) -> tuple[Path, RenderedDocument]:
        document = self.render_poem(poem, options)
        return self._render_cached(document)

    # ---------- 通用定制文档 ----------

    @staticmethod
    def _filter_page_breaks(blocks: list[CustomBlock]) -> list[CustomBlock]:
        """丢掉开头、连续和末尾的分页符，避免空白页/页脚单独成页。"""
        filtered: list[CustomBlock] = []
        for index, block in enumerate(blocks):
            if block.type is DocumentBlockType.PAGE_BREAK:
                if not filtered:
                    continue
                if filtered[-1].type is DocumentBlockType.PAGE_BREAK:
                    continue
                if all(
                    later.type is DocumentBlockType.PAGE_BREAK
                    for later in blocks[index + 1 :]
                ):
                    continue
            filtered.append(block)
        return filtered

    def render_custom(
        self,
        document: CustomDocument,
        *,
        show_page_numbers: bool | None = None,
    ) -> RenderedDocument:
        design = resolve_design(document)
        page_numbers = document.design.page_numbers
        if show_page_numbers is None:
            show_page_numbers = page_numbers.mode != PageNumberMode.NEVER
        page_number_css = (
            build_page_number_css(page_numbers, design["font_page_numbers"])
            if show_page_numbers
            else ""
        )

        warnings: list[str] = []
        blocks: list[dict] = []
        for index, block in enumerate(self._filter_page_breaks(document.blocks)):
            entry = block.model_dump(mode="json")
            entry["css"] = block_css(block.style, design)
            classes: list[str] = []
            if block.style.keep_together:
                classes.append("keep-together")
            if block.style.page_break_before and index > 0:
                classes.append("break-before")
            entry["classes"] = " ".join(classes)
            entry["table_style"] = (
                block.style.table_style.value
                if block.style.table_style is not None
                else design["table_style"]
            )
            entry["answer_line_height_mm"] = (
                block.style.answer_line_height_mm
                if block.style.answer_line_height_mm is not None
                else block.answer_line_height_mm
            )

            if block.type is DocumentBlockType.LIST and block.answer_lines_per_item:
                css = entry["css"]
                answer_var = (
                    f"--answer-line-height: {entry['answer_line_height_mm']:g}mm"
                )
                entry["css"] = f"{css}; {answer_var}" if css else answer_var

            if block.type is DocumentBlockType.PINYIN:
                annotated, block_warnings = self.poems.pinyin.annotate_lines(
                    block.lines
                )
                entry["annotated_lines"] = [
                    line.model_dump(mode="json") for line in annotated
                ]
                warnings.extend(block_warnings)

            if block.type is DocumentBlockType.GRID:
                metrics = grid_cell_metrics(block, design)
                if metrics is None:
                    entry["grid_width_mm"] = None
                else:
                    cell, width = metrics
                    entry["cell_size_mm"] = round(cell, 2)
                    entry["grid_width_mm"] = round(width, 2)

            if block.type is DocumentBlockType.FILL_FIELDS:
                entry["fill_columns"] = block.fill_columns

            blocks.append(entry)

        html = render_template(
            "document.html",
            {
                "document": document,
                "design": design,
                "blocks": blocks,
                "warnings": warnings,
                "page_number_css": page_number_css,
            },
        )
        cache_key = hashlib.sha256(
            f"custom-v2\x00{document.model_dump_json()}\x00{html}".encode()
        ).hexdigest()[:20]
        return RenderedDocument(
            title=document.title,
            html=html,
            cache_key=cache_key,
            source_url=document.source_url,
            warnings=warnings,
        )

    def render_custom_pdf(
        self, document: CustomDocument
    ) -> tuple[Path, RenderedDocument]:
        rendered = self.render_custom(document)
        pdf_path, rendered = self._render_cached(rendered)

        # AUTO：单页文档不显示页码；先按带页码渲染，量出页数后必要时重排一次。
        if document.design.page_numbers.mode == PageNumberMode.AUTO:
            import pymupdf

            with pymupdf.open(pdf_path) as pdf:
                page_count = pdf.page_count
            if page_count <= 1:
                rendered = self.render_custom(document, show_page_numbers=False)
                pdf_path, rendered = self._render_cached(rendered)

        return pdf_path, rendered

    # ---------- 缓存与渲染 ----------

    def _render_cached(
        self, document: RenderedDocument
    ) -> tuple[Path, RenderedDocument]:
        cache_dir = self.settings.cache_path / "content" / "pdf"
        cache_dir.mkdir(parents=True, exist_ok=True)
        pdf_path = cache_dir / f"{document.cache_key}.pdf"
        if pdf_path.is_file() and pdf_path.stat().st_size > 0:
            age_days = (time.time() - pdf_path.stat().st_mtime) / 86400
            if age_days <= self.settings.content.cache_days:
                return pdf_path, document
        render_html_to_pdf(document.html, pdf_path, self.settings)
        return pdf_path, document
