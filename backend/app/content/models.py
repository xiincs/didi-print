"""内容工作台的数据模型。"""

from __future__ import annotations

import hashlib
from datetime import datetime
from enum import StrEnum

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
