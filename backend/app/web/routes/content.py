"""个性化内容接口：古诗检索、注音 PDF 预览与打印。"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.content.custom import CustomContentError
from app.content.models import CustomDocument
from app.content.search import SearchUnavailable
from app.content.studio import ContentError
from app.renderer.edge_pdf import RenderError
from app.web.deps import RuntimeDep
from app.web.schemas import (
    ContentPrintRequest,
    ContentRenderOut,
    ContentRenderRequest,
    ContentSearchOut,
    ContentSearchRequest,
    CustomChatOut,
    CustomChatRequest,
    CustomRenderRequest,
    PrintJobOut,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/content", tags=["content"])

_RENDER_ID = re.compile(r"^[0-9a-f]{20}$")


@router.post("/poems/search", response_model=ContentSearchOut)
async def search_poems(
    payload: ContentSearchRequest, runtime: RuntimeDep
) -> ContentSearchOut:
    """联网检索古诗原文与来源（不缓存作业内容，只发送检索词）。"""
    try:
        result = await runtime.content_studio.search_poems(payload.query)
    except SearchUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return ContentSearchOut(query=result.query, hits=result.hits, notes=result.notes)


@router.post("/poems/render", response_model=ContentRenderOut)
async def render_poem(
    payload: ContentRenderRequest, runtime: RuntimeDep
) -> ContentRenderOut:
    """把选中的古诗排版成注音 PDF，返回预览地址；不会打印。"""
    poem = payload.poem.to_poem()
    try:
        _, document = await asyncio.to_thread(
            runtime.content_studio.render_poem_pdf, poem, payload.options
        )
    except ContentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RenderError as exc:
        logger.warning("注音 PDF 渲染失败: %s", exc)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception:
        logger.exception("注音 PDF 渲染异常")
        raise HTTPException(
            status_code=500, detail="生成预览时出错了，请重新搜索或稍后重试。"
        ) from None

    return ContentRenderOut(
        render_id=document.cache_key,
        title=document.title,
        preview_url=f"/api/content/renders/{document.cache_key}/preview.pdf",
        source_url=document.source_url,
        source_name=poem.source_name,
        warnings=document.warnings,
    )


@router.post("/custom/render", response_model=ContentRenderOut)
async def render_custom(
    payload: CustomRenderRequest, runtime: RuntimeDep
) -> ContentRenderOut:
    """渲染 Agent 给出的结构化文档（不调用模型，方便重排/测试）。"""
    return await _render_custom_document(runtime, payload.document)


@router.post("/custom/chat", response_model=CustomChatOut)
async def custom_chat(
    payload: CustomChatRequest, runtime: RuntimeDep
) -> CustomChatOut:
    """自然语言 → Agent 生成结构化文档 → 排版预览。"""
    try:
        draft = await runtime.custom_content_agent.generate(
            payload.message, payload.current_document
        )
    except CustomContentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    rendered = await _render_custom_document(runtime, draft.document)
    return CustomChatOut(
        reply=draft.reply,
        document=draft.document,
        render_id=rendered.render_id,
        preview_url=rendered.preview_url,
        warnings=rendered.warnings,
    )


async def _render_custom_document(
    runtime: RuntimeDep, document: CustomDocument
) -> ContentRenderOut:
    try:
        _, rendered = await asyncio.to_thread(
            runtime.content_studio.render_custom_pdf, document
        )
    except RenderError as exc:
        logger.warning("定制文档渲染失败: %s", exc)
        raise HTTPException(
            status_code=422, detail=f"文档生成好了，但排版失败：{exc}"
        ) from exc
    except Exception:
        logger.exception("定制文档渲染异常")
        raise HTTPException(
            status_code=500, detail="生成好了，但排版时出错了，请重试。"
        ) from None

    return ContentRenderOut(
        render_id=rendered.cache_key,
        title=rendered.title,
        preview_url=f"/api/content/renders/{rendered.cache_key}/preview.pdf",
        source_url=document.source_url,
        source_name=document.source_name,
        warnings=rendered.warnings,
    )


def _render_path(runtime: RuntimeDep, render_id: str) -> Path:
    if not _RENDER_ID.match(render_id):
        raise HTTPException(status_code=404, detail="没有找到这份预览，请重新生成。")
    path = runtime.settings.cache_path / "content" / "pdf" / f"{render_id}.pdf"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="预览已经过期，请重新生成。")
    return path


@router.get("/renders/{render_id}/preview.pdf", include_in_schema=False)
def preview_pdf(render_id: str, runtime: RuntimeDep) -> FileResponse:
    return FileResponse(
        _render_path(runtime, render_id),
        media_type="application/pdf",
        filename="preview.pdf",
        # iframe/内置预览需要 inline；attachment 会触发“另存为”下载窗口。
        content_disposition_type="inline",
    )


@router.post("/renders/{render_id}/print", response_model=PrintJobOut)
async def print_render(
    render_id: str, payload: ContentPrintRequest, runtime: RuntimeDep
) -> PrintJobOut:
    """打印已经预览过的注音 PDF；用户在页面上点击打印即视为确认。"""
    path = _render_path(runtime, render_id)

    if payload.idempotency_key:
        existing = runtime.print_service.find_by_idempotency_key(
            payload.idempotency_key
        )
        if existing is not None:
            return PrintJobOut.from_record(existing)

    job = await runtime.print_service.submit(
        path, [], payload.options, idempotency_key=payload.idempotency_key
    )
    return PrintJobOut.from_record(job)
