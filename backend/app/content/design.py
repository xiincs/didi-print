"""版式 token → CSS 的安全翻译。

模型只输出枚举和数值；这里负责拼字体栈、页码 CSS、格子尺寸等。
不允许模型直接输出 CSS/HTML，也不允许外部资源。
"""

from __future__ import annotations

import re

from app.content.models import (
    BlockStyle,
    FontFamily,
    LatinFont,
    PageNumberMode,
    PageNumbersDesign,
)

_PAGE_SIZES_MM = {"A4": (210.0, 297.0), "A5": (148.0, 210.0)}

_CN_FONT_STACKS = {
    FontFamily.SONG: "SimSun, Songti SC, serif",
    FontFamily.HEI: "SimHei, Microsoft YaHei, sans-serif",
    FontFamily.KAI: "KaiTi, Kaiti SC, STKaiti, serif",
    FontFamily.FANG: "FangSong, Fangsong SC, serif",
    FontFamily.SANS: "Microsoft YaHei, PingFang SC, sans-serif",
}

_LATIN_FONT_STACKS = {
    LatinFont.TIMES: "Times New Roman",
    LatinFont.ARIAL: "Arial",
}

_PAGE_TOKEN = re.compile(r"\{(page|pages)\}")


def font_stack(family: FontFamily, latin: LatinFont = LatinFont.TIMES) -> str:
    """中文走 family，数字/英文走 latin；不需要引号，避免 Jinja 转义。"""
    return f"{_LATIN_FONT_STACKS[latin]}, {_CN_FONT_STACKS[family]}"


def page_size_mm(paper: str, orientation: str) -> tuple[float, float]:
    width, height = _PAGE_SIZES_MM.get(paper, (210.0, 297.0))
    if orientation == "landscape":
        return height, width
    return width, height


def resolve_design(document) -> dict:
    """把 CustomDocument 的 design 合并成模板可直接使用的数值/字体栈。"""
    design = document.design
    body_size = float(design.font_size_pt or document.font_size_pt)
    page_width, page_height = page_size_mm(document.paper, document.orientation)
    usable_width = (
        page_width - design.page_margins.left_mm - design.page_margins.right_mm
    )
    title_size = float(
        design.title.font_size_pt or round(body_size * 1.8, 1)
    )
    heading_size = float(
        design.heading.font_size_pt or round(body_size * 1.45, 1)
    )
    pinyin_size = float(
        design.pinyin.font_size_pt or round(body_size * 0.55, 1)
    )
    return {
        "font_body": font_stack(design.font_family, design.latin_font),
        "font_title": font_stack(
            design.title.font_family or design.font_family, design.latin_font
        ),
        "font_heading": font_stack(
            design.heading.font_family or design.font_family, design.latin_font
        ),
        "font_pinyin": font_stack(
            design.pinyin.font_family or design.font_family, design.latin_font
        ),
        "font_page_numbers": font_stack(
            design.page_numbers.font_family or design.font_family,
            design.latin_font,
        ),
        "latin_font": design.latin_font,
        "body_size_pt": body_size,
        "line_height": design.line_height,
        "title_size_pt": title_size,
        "title_bold": design.title.bold,
        "title_align": design.title.align.value,
        "title_letter_spacing_em": design.title.letter_spacing_em,
        "heading_size_pt": heading_size,
        "heading3_size_pt": round(heading_size * 0.9, 1),
        "heading4_size_pt": round(heading_size * 0.8, 1),
        "heading_bold": design.heading.bold,
        "paragraph_indent_em": design.paragraph.indent_em,
        "paragraph_align": design.paragraph.align.value,
        "paragraph_space_after_mm": design.paragraph.space_after_mm,
        "margin_top_mm": design.page_margins.top_mm,
        "margin_right_mm": design.page_margins.right_mm,
        "margin_bottom_mm": design.page_margins.bottom_mm,
        "margin_left_mm": design.page_margins.left_mm,
        "table_style": design.table.style.value,
        "table_header_background": design.table.header_background,
        "table_border_pt": design.table.border_pt,
        "table_header_bold": design.table.header_bold,
        "grid_cell_size_mm": design.grid.cell_size_mm,
        "grid_line_pt": design.grid.line_pt,
        "grid_inner_style": design.grid.inner_style.value,
        "pinyin_size_pt": pinyin_size,
        "footer_size_pt": design.footer.font_size_pt,
        "show_source": design.footer.show_source,
        "show_notes": design.footer.show_notes,
        "show_warnings": design.footer.show_warnings,
        "page_width_mm": page_width,
        "page_height_mm": page_height,
        "usable_width_mm": usable_width,
    }


def block_css(style: BlockStyle, design: dict) -> str:
    """把单个块的覆盖项拼成 inline style；只包含白名单属性。"""
    parts: list[str] = []
    if style.font_family is not None:
        parts.append(
            f"font-family: {font_stack(style.font_family, design['latin_font'])}"
        )
    if style.font_size_pt is not None:
        parts.append(f"font-size: {style.font_size_pt:g}pt")
    if style.bold is not None:
        parts.append(f"font-weight: {'700' if style.bold else '400'}")
    if style.italic is not None:
        parts.append(f"font-style: {'italic' if style.italic else 'normal'}")
    if style.align is not None:
        parts.append(f"text-align: {style.align.value}")
    if style.line_height is not None:
        parts.append(f"line-height: {style.line_height:g}")
    if style.indent_em is not None:
        parts.append(f"text-indent: {style.indent_em:g}em")
    if style.space_before_mm:
        parts.append(f"margin-top: {style.space_before_mm:g}mm")
    if style.space_after_mm is not None:
        parts.append(f"margin-bottom: {style.space_after_mm:g}mm")
    return "; ".join(parts)


def grid_cell_metrics(block, design: dict) -> tuple[float, float] | None:
    """返回 (格子边长 mm, 网格总宽 mm)；超出可用宽度时自动缩小。"""
    cols = block.grid_cols
    if cols <= 0:
        return None
    cell = (
        block.style.cell_size_mm
        or design["grid_cell_size_mm"]
        or 18.0
    )
    cell = min(float(cell), design["usable_width_mm"] / cols)
    cell = max(5.0, cell)
    return cell, cell * cols


def _css_string(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def page_number_content(fmt: str) -> str:
    """把「第 {page} 页 / 共 {pages} 页」变成 CSS content 表达式。"""
    parts: list[str] = []
    position = 0
    for match in _PAGE_TOKEN.finditer(fmt):
        literal = fmt[position : match.start()]
        if literal:
            parts.append(_css_string(literal))
        parts.append(f"counter({match.group(1)})")
        position = match.end()
    tail = fmt[position:]
    if tail:
        parts.append(_css_string(tail))
    return " ".join(parts) if parts else "counter(page)"


def build_page_number_css(page_numbers: PageNumbersDesign, font: str) -> str:
    if page_numbers.mode == PageNumberMode.NEVER:
        return ""
    content = page_number_content(page_numbers.format)
    position = page_numbers.position.value
    rules = [
        f"@page {{ @{position} {{ content: {content}; "
        f"font-family: {font}; font-size: {page_numbers.font_size_pt:g}pt; "
        "color: #333; } }"
    ]
    if page_numbers.skip_first:
        rules.append(f"@page:first {{ @{position} {{ content: none; }} }}")
    return "\n    ".join(rules)
