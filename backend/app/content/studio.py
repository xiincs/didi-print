"""内容工作台：检索 → 拼音 → 注音 HTML → PDF 缓存。

模板只接受结构化数据；所有文本经过 Jinja 自动转义，不执行模型生成的代码。
"""

from __future__ import annotations

import hashlib
import logging
import time
from pathlib import Path

from app.config import Settings
from app.content.models import Poem, PoemOptions, PoemSearchResult, RenderedDocument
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
        cache_dir = self.settings.cache_path / "content" / "pdf"
        cache_dir.mkdir(parents=True, exist_ok=True)
        pdf_path = cache_dir / f"{document.cache_key}.pdf"
        if pdf_path.is_file() and pdf_path.stat().st_size > 0:
            age_days = (time.time() - pdf_path.stat().st_mtime) / 86400
            if age_days <= self.settings.content.cache_days:
                return pdf_path, document
        render_html_to_pdf(document.html, pdf_path, self.settings)
        return pdf_path, document
