from __future__ import annotations

from types import SimpleNamespace

import pymupdf
import pytest
from pydantic import ValidationError

from app.content.design import font_stack
from app.content.models import (
    CustomBlock,
    CustomDocument,
    DocumentDesign,
    FontFamily,
    FooterDesign,
    GridDesign,
    HeadingDesign,
    LatinFont,
    PageMargins,
    PageNumberMode,
    PageNumberPosition,
    PageNumbersDesign,
    ParagraphDesign,
    TableDesign,
    TableStyle,
    TitleDesign,
)
from app.content.pinyin import PinyinEngine
from app.content.studio import ContentStudio


def _studio(settings) -> ContentStudio:
    engine = PinyinEngine()
    return ContentStudio(settings, SimpleNamespace(pinyin=engine))


def _exam_document() -> CustomDocument:
    return CustomDocument(
        title="二年级数学试卷",
        font_size_pt=11,
        design=DocumentDesign(
            font_family=FontFamily.SONG,
            latin_font=LatinFont.TIMES,
            font_size_pt=10.5,
            line_height=1.45,
            title=TitleDesign(font_family=FontFamily.HEI, font_size_pt=18),
            heading=HeadingDesign(font_family=FontFamily.HEI, font_size_pt=14),
            paragraph=ParagraphDesign(space_after_mm=3),
            page_margins=PageMargins(top=20, right=18, bottom=18, left=18),
            page_numbers=PageNumbersDesign(
                mode=PageNumberMode.ALWAYS,
                position=PageNumberPosition.BOTTOM_CENTER,
                format="第 {page} 页 / 共 {pages} 页",
            ),
            table=TableDesign(style=TableStyle.PLAIN, header_background=False),
            footer=FooterDesign(show_source=False, show_notes=False),
        ),
        blocks=[
            {"type": "fill_fields", "items": ["姓名", "班级", "学号"], "fill_columns": 3},
            {"type": "paragraph", "text": "1. 3 + 3 + 3 = （　　）"},
            {
                "type": "table",
                "headers": ["题目", "题目"],
                "rows": [["7×8=", "6×4="]],
                "style": {"table_style": "plain"},
            },
            {
                "type": "list",
                "items": ["小汽车有 4 个轮子，3 辆小汽车一共有多少个轮子？"],
                "answer_lines_per_item": 2,
            },
        ],
    )


def test_font_stack_uses_songti_and_times() -> None:
    stack = font_stack(FontFamily.SONG, LatinFont.TIMES)
    assert "Times New Roman" in stack
    assert "SimSun" in stack
    assert stack.startswith("Times New Roman")


def test_page_number_format_rejects_unsafe_text() -> None:
    with pytest.raises(ValidationError):
        PageNumbersDesign(format='第 {page} 页 </style>')
    with pytest.raises(ValidationError):
        PageNumbersDesign(format="没有页码占位符")


def test_design_tokens_render_in_html(settings) -> None:
    studio = _studio(settings)
    document = _exam_document()
    rendered = studio.render_custom(document)
    html = rendered.html

    assert "Times New Roman, SimSun" in html
    assert "@bottom-center" in html
    assert "第 " in html and "counter(page)" in html
    assert "table-plain" in html
    assert "fill-fields fill-cols-3" in html
    assert "fill-blank" in html
    assert "answer-line" in html
    assert "--answer-line-height: 8mm" in html


def test_page_numbers_always_appear_on_each_page(settings) -> None:
    studio = _studio(settings)
    document = _exam_document()
    document.blocks = [
        CustomBlock(type="paragraph", text="第一页内容"),
        CustomBlock(type="page_break"),
        CustomBlock(type="paragraph", text="第二页内容"),
    ]
    pdf_path, _ = studio.render_custom_pdf(document)
    with pymupdf.open(pdf_path) as pdf:
        assert pdf.page_count == 2
        assert "第 1 页" in pdf[0].get_text()
        assert "第 2 页" in pdf[1].get_text()


def test_page_numbers_auto_hides_on_single_page(settings) -> None:
    studio = _studio(settings)
    document = _exam_document()
    document.design.page_numbers.mode = PageNumberMode.AUTO
    document.blocks = [CustomBlock(type="paragraph", text="只有一页")]
    pdf_path, _ = studio.render_custom_pdf(document)
    with pymupdf.open(pdf_path) as pdf:
        assert pdf.page_count == 1
        assert "第 1 页" not in pdf[0].get_text()


def test_long_table_starts_on_first_page(settings) -> None:
    studio = _studio(settings)
    rows = [[str(index + 1), f"{index + 2} + {index + 3} ="] for index in range(60)]
    document = CustomDocument(
        title="长表格",
        design=DocumentDesign(
            font_family=FontFamily.SONG,
            font_size_pt=12,
            line_height=1.4,
        ),
        blocks=[{"type": "table", "headers": ["序号", "题目"], "rows": rows}],
    )
    pdf_path, _ = studio.render_custom_pdf(document)
    with pymupdf.open(pdf_path) as pdf:
        assert pdf.page_count > 1
        first_page = pdf[0].get_text()
        assert "2 + 3 =" in first_page
        assert "1" in first_page


def test_grid_uses_configured_cell_size(settings) -> None:
    studio = _studio(settings)
    document = CustomDocument(
        title="田字格",
        blocks=[
            {
                "type": "grid",
                "grid_rows": 2,
                "grid_cols": 4,
                "grid_style": "tian",
            }
        ],
        design=DocumentDesign(grid=GridDesign(cell_size_mm=15)),
    )
    html = studio.render_custom(document).html
    assert "width: 60.0mm" in html
    assert "width: 15.0mm; height: 15.0mm" in html
