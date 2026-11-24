"""内容工作台的数据模型。"""

from __future__ import annotations

import hashlib
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

from app.utils.time import utcnow


class PinyinPosition(StrEnum):
    ABOVE = "above"
    BELOW = "below"


class AnnotatedChar(BaseModel):
    char: str
    pinyin: str | None = None
    uncertain: bool = False


class AnnotatedLine(BaseModel):
    text: str
    chars: list[AnnotatedChar]


class Poem(BaseModel):
    id: str
    title: str = Field(min_length=1)
    author: str = ""
    dynasty: str = ""
    lines: list[str] = Field(min_length=1)
    source_url: str = Field(min_length=1)
    source_name: str = ""
    fetched_at: datetime = Field(default_factory=utcnow)
    variant_note: str | None = None

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    @staticmethod
    def make_id(title: str, author: str, lines: list[str]) -> str:
        raw = "\x1f".join([title.strip(), author.strip(), *[line.strip() for line in lines]])
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


class PoemSearchHit(BaseModel):
    title: str = Field(min_length=1)
    author: str = ""
    dynasty: str = ""
    lines: list[str] = Field(min_length=1)
    source_url: str = Field(min_length=1)
    source_name: str = ""
    variant_note: str | None = None

    def to_poem(self) -> Poem:
        return Poem(
            id=Poem.make_id(self.title, self.author, self.lines),
            title=self.title,
            author=self.author,
            dynasty=self.dynasty,
            lines=self.lines,
            source_url=self.source_url,
            source_name=self.source_name,
            variant_note=self.variant_note,
        )


class PoemSearchResponse(BaseModel):
    hits: list[PoemSearchHit] = Field(default_factory=list)
    notes: str = ""


class PoemSearchResult(BaseModel):
    query: str
    hits: list[PoemSearchHit] = Field(default_factory=list)
    notes: str = ""


class PoemOptions(BaseModel):
    pinyin_position: PinyinPosition = PinyinPosition.ABOVE
    font_size_pt: int = Field(default=26, ge=18, le=40)
    pinyin_size_pt: int = Field(default=12, ge=8, le=18)
    show_source: bool = True
    copies: int = Field(default=1, ge=1, le=99)


class RenderedDocument(BaseModel):
    title: str
    html: str
    cache_key: str
    source_url: str
    warnings: list[str] = Field(default_factory=list)


class DocumentBlockType(StrEnum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST = "list"
    TABLE = "table"
    PINYIN = "pinyin"
    GRID = "grid"
    DIVIDER = "divider"
    PAGE_BREAK = "page_break"


class CustomBlock(BaseModel):
    """通用文档块：Agent 自由组合，渲染器只认这些安全类型。"""

    type: DocumentBlockType
    text: str = ""
    level: int = Field(default=1, ge=1, le=3)
    items: list[str] = Field(default_factory=list, max_length=200)
    ordered: bool = False
    headers: list[str] = Field(default_factory=list, max_length=12)
    rows: list[list[str]] = Field(default_factory=list, max_length=200)
    lines: list[str] = Field(default_factory=list, max_length=200)
    pinyin_position: PinyinPosition = PinyinPosition.ABOVE
    grid_rows: int = Field(default=0, ge=0, le=40)
    grid_cols: int = Field(default=0, ge=0, le=30)
    grid_style: Literal["tian", "blank"] = "tian"


class CustomDocument(BaseModel):
    """Agent 生成的完整打印文档；每次对话都输出整份新文档。"""

    title: str = Field(min_length=1, max_length=80)
    subtitle: str = Field(default="", max_length=200)
    blocks: list[CustomBlock] = Field(min_length=1, max_length=120)
    font_size_pt: int = Field(default=16, ge=10, le=32)
    paper: Literal["A4", "A5"] = "A4"
    orientation: Literal["portrait", "landscape"] = "portrait"
    source_url: str = ""
    source_name: str = ""
    notes: str = Field(default="", max_length=1000)


class CustomDraft(BaseModel):
    reply: str
    document: CustomDocument
