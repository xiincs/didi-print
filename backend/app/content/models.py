"""内容工作台的数据模型。"""

from __future__ import annotations

import hashlib
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, field_validator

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
    ANSWER_LINES = "answer_lines"
    FILL_FIELDS = "fill_fields"
    DIVIDER = "divider"
    PAGE_BREAK = "page_break"


# ---------- 版式设计 token ----------
# 只接受白名单枚举和数值范围，不能由模型直接写 CSS/HTML。


class FontFamily(StrEnum):
    SONG = "song"  # 宋体
    HEI = "hei"  # 黑体
    KAI = "kai"  # 楷体
    FANG = "fang"  # 仿宋
    SANS = "sans"  # 雅黑/无衬线


class LatinFont(StrEnum):
    TIMES = "times"
    ARIAL = "arial"


class TextAlign(StrEnum):
    LEFT = "left"
    CENTER = "center"
    RIGHT = "right"
    JUSTIFY = "justify"


class TableStyle(StrEnum):
    GRID = "grid"  # 全网格
    THREE_LINE = "three_line"  # 三线表
    PLAIN = "plain"  # 无边框（口算/单词表）


class PageNumberMode(StrEnum):
    AUTO = "auto"  # 多页才显示
    ALWAYS = "always"
    NEVER = "never"


class PageNumberPosition(StrEnum):
    TOP_LEFT = "top-left"
    TOP_CENTER = "top-center"
    TOP_RIGHT = "top-right"
    BOTTOM_LEFT = "bottom-left"
    BOTTOM_CENTER = "bottom-center"
    BOTTOM_RIGHT = "bottom-right"


class GridInnerStyle(StrEnum):
    DASHED = "dashed"
    SOLID = "solid"
    NONE = "none"


class PageMargins(BaseModel):
    top_mm: float = Field(default=16, ge=8, le=40)
    right_mm: float = Field(default=15, ge=8, le=40)
    bottom_mm: float = Field(default=16, ge=8, le=40)
    left_mm: float = Field(default=15, ge=8, le=40)


class TitleDesign(BaseModel):
    font_family: FontFamily | None = None
    font_size_pt: float | None = Field(default=None, ge=8, le=48)
    bold: bool = True
    align: TextAlign = TextAlign.CENTER
    letter_spacing_em: float = Field(default=0.06, ge=0, le=0.3)


class HeadingDesign(BaseModel):
    font_family: FontFamily | None = None
    font_size_pt: float | None = Field(default=None, ge=8, le=36)
    bold: bool = True


class ParagraphDesign(BaseModel):
    indent_em: float = Field(default=0, ge=0, le=4)
    align: TextAlign = TextAlign.LEFT
    space_after_mm: float = Field(default=4, ge=0, le=20)


class PageNumbersDesign(BaseModel):
    mode: PageNumberMode = PageNumberMode.AUTO
    position: PageNumberPosition = PageNumberPosition.BOTTOM_CENTER
    format: str = Field(default="第 {page} 页 / 共 {pages} 页", max_length=80)
    font_family: FontFamily | None = None
    font_size_pt: float = Field(default=9, ge=6, le=14)
    skip_first: bool = False

    @field_validator("format")
    @classmethod
    def _validate_format(cls, value: str) -> str:
        if any(char in value for char in "<>\r\n\x00"):
            raise ValueError("页码格式包含不允许的字符")
        if "{page}" not in value and "{pages}" not in value:
            raise ValueError("页码格式必须包含 {page} 或 {pages}")
        stripped = value.replace("{page}", "").replace("{pages}", "")
        if "{" in stripped or "}" in stripped:
            raise ValueError("页码格式中的花括号只能用于 {page}/{pages}")
        return value


class TableDesign(BaseModel):
    style: TableStyle = TableStyle.GRID
    header_background: bool = True
    border_pt: float = Field(default=0.6, ge=0.2, le=2)
    header_bold: bool = True


class GridDesign(BaseModel):
    cell_size_mm: float | None = Field(default=None, ge=5, le=30)
    line_pt: float = Field(default=0.6, ge=0.2, le=2)
    inner_style: GridInnerStyle = GridInnerStyle.DASHED


class PinyinDesign(BaseModel):
    font_family: FontFamily | None = None
    font_size_pt: float | None = Field(default=None, ge=6, le=20)
    position: PinyinPosition | None = None


class FooterDesign(BaseModel):
    show_source: bool = True
    show_notes: bool = False
    show_warnings: bool = False
    font_size_pt: float = Field(default=8.5, ge=6, le=12)


class DocumentDesign(BaseModel):
    """Agent 可自由选择的版式参数；渲染器只做白名单翻译。"""

    font_family: FontFamily = FontFamily.SANS
    latin_font: LatinFont = LatinFont.TIMES
    font_size_pt: float | None = Field(default=None, ge=8, le=32)
    line_height: float = Field(default=1.75, ge=1.0, le=2.5)
    title: TitleDesign = Field(default_factory=TitleDesign)
    heading: HeadingDesign = Field(default_factory=HeadingDesign)
    paragraph: ParagraphDesign = Field(default_factory=ParagraphDesign)
    page_margins: PageMargins = Field(default_factory=PageMargins)
    page_numbers: PageNumbersDesign = Field(default_factory=PageNumbersDesign)
    table: TableDesign = Field(default_factory=TableDesign)
    grid: GridDesign = Field(default_factory=GridDesign)
    pinyin: PinyinDesign = Field(default_factory=PinyinDesign)
    footer: FooterDesign = Field(default_factory=FooterDesign)


class BlockStyle(BaseModel):
    """单个块的局部版式覆盖；未设置的项继承文档设计。"""

    font_family: FontFamily | None = None
    font_size_pt: float | None = Field(default=None, ge=6, le=48)
    bold: bool | None = None
    italic: bool | None = None
    align: TextAlign | None = None
    line_height: float | None = Field(default=None, ge=1.0, le=2.5)
    indent_em: float | None = Field(default=None, ge=0, le=4)
    space_before_mm: float = Field(default=0, ge=0, le=20)
    space_after_mm: float | None = Field(default=None, ge=0, le=20)
    keep_together: bool | None = None
    page_break_before: bool = False
    table_style: TableStyle | None = None
    cell_size_mm: float | None = Field(default=None, ge=5, le=30)
    answer_line_height_mm: float | None = Field(default=None, ge=4, le=20)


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
    # 列表题目的作答空间；每道题下面画 answer_lines_per_item 条横线。
    answer_lines_per_item: int = Field(default=0, ge=0, le=10)
    # answer_lines 块：独立作答横线。
    answer_count: int = Field(default=0, ge=0, le=40)
    answer_line_height_mm: float = Field(default=8, ge=4, le=20)
    # fill_fields 块：姓名/班级/学号等填空字段的列数。
    fill_columns: int = Field(default=3, ge=1, le=4)
    style: BlockStyle = Field(default_factory=BlockStyle)


class CustomDocument(BaseModel):
    """Agent 生成的完整打印文档；每次对话都输出整份新文档。"""

    title: str = Field(min_length=1, max_length=80)
    subtitle: str = Field(default="", max_length=200)
    blocks: list[CustomBlock] = Field(min_length=1, max_length=120)
    font_size_pt: float = Field(default=16, ge=10, le=32)
    paper: Literal["A4", "A5"] = "A4"
    orientation: Literal["portrait", "landscape"] = "portrait"
    design: DocumentDesign = Field(default_factory=DocumentDesign)
    source_url: str = ""
    source_name: str = ""
    notes: str = Field(default="", max_length=1000)


class CustomDraft(BaseModel):
    reply: str
    document: CustomDocument
