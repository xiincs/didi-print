"""把“文件传输助手”复制的纯文本转成可排版的 CustomDocument。

只做本地确定性排版：按空行切段、限制总长度和块数；不调用模型，
不改写、不补充、不纠错，原文（含段落内换行）原样保留。
"""

from __future__ import annotations

import re

from app.content.models import (
    CustomBlock,
    CustomDocument,
    DocumentBlockType,
    DocumentDesign,
    FontFamily,
    FooterDesign,
    ParagraphDesign,
    TextAlign,
    TitleDesign,
)

WECHAT_TEXT_TITLE = "作业"
# CustomDocument.blocks 的上限是 120；留一点余量。
_MAX_BLOCKS = 110


class WechatTextBuildError(ValueError):
    """文字无法排版，消息可直接展示给家人。"""


def build_wechat_text_document(
    text: str,
    *,
    max_chars: int = 10000,
) -> CustomDocument:
    """纯文本兜底文档（模型不可用时）；空白段落只用于分隔，不进入正文。"""
    normalized = (
        text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿").strip()
    )
    if not normalized:
        raise WechatTextBuildError("没有读取到文字内容，请确认最后一条是文字后重试。")
    if len(normalized) > max_chars:
        raise WechatTextBuildError(
            f"文字太长了（{len(normalized)} 字，最多 {max_chars} 字）。"
            "请把作业分成几条转发后分次打印。"
        )

    paragraphs = [
        part.strip()
        for part in re.split(r"\n[ \t]*\n+", normalized)
        if part.strip()
    ]
    if not paragraphs:
        raise WechatTextBuildError("没有读取到文字内容，请确认最后一条是文字后重试。")

    # 段落太多时两两合并（保留原文与空行），避免超过文档块上限。
    while len(paragraphs) > _MAX_BLOCKS:
        paragraphs = [
            "\n\n".join(paragraphs[index : index + 2])
            for index in range(0, len(paragraphs), 2)
        ]

    blocks = [
        CustomBlock(type=DocumentBlockType.PARAGRAPH, text=paragraph)
        for paragraph in paragraphs
    ]
    design = DocumentDesign(
        font_family=FontFamily.SONG,
        font_size_pt=14,
        line_height=1.6,
        title=TitleDesign(font_family=FontFamily.HEI, font_size_pt=20),
        paragraph=ParagraphDesign(
            indent_em=0,
            align=TextAlign.LEFT,
            space_after_mm=3,
        ),
        footer=FooterDesign(
            show_source=False,
            show_notes=False,
            show_warnings=False,
        ),
    )
    return CustomDocument(
        title=WECHAT_TEXT_TITLE,
        blocks=blocks,
        font_size_pt=14,
        design=design,
    )
