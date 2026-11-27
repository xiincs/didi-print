"""个性化内容接口：古诗检索、注音 PDF 预览与打印。"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import logging
import os
import re
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from app.content.custom import CustomContentError
from app.content.models import CustomDocument
from app.content.search import SearchUnavailable
from app.content.studio import ContentError
from app.desktop.trace import WechatTrace
from app.desktop.wechat_text import WechatTextError
from app.docpipe.pdf import PdfAnalysisError
from app.printing.prepare import PrintPrepareError, merge_pdfs
from app.renderer.edge_pdf import RenderError
from app.renderer.preview import PreviewError, make_thumbnail
from app.runtime import AppRuntime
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
    FilePagesOut,
    PrintJobOut,
    WechatTextCaptureOut,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/content", tags=["content"])

_RENDER_ID = re.compile(r"^[0-9a-f]{20}$")

# 同一时间只允许一次桌面自动化，避免两次读取互相抢鼠标和剪贴板。
_capture_lock = asyncio.Lock()

# 聊天里输入这些说法也触发同一读取流程（FR-3.13）。
_WECHAT_CAPTURE_PHRASES = (
    "获取文件传输助手内容",
    "读取文件传输助手内容",
    "获取文件传输助手的最后一条",
    "打印文件传输助手里的作业",
    "打印文件传输助手的作业",
)


def is_loopback_host(host: str | None) -> bool:
    """桌面自动化只允许本机页面触发，手机/局域网访问一律拒绝。"""
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if address.is_loopback:
        return True
    mapped = getattr(address, "ipv4_mapped", None)
    return bool(mapped is not None and mapped.is_loopback)


def _is_wechat_capture_request(message: str) -> bool:
    normalized = re.sub(r"[\s，。！？,.!?：:]+", "", message or "")
    return any(phrase in normalized for phrase in _WECHAT_CAPTURE_PHRASES)


async def _capture_wechat_text(
    runtime: AppRuntime,
    request: Request,
) -> tuple[str, CustomDocument, ContentRenderOut]:
    """用户主动触发：读取 → 本地排版 → 预览，不自动打印。"""
    host = request.client.host if request.client else None
    if not is_loopback_host(host):
        raise HTTPException(
            status_code=403,
            detail="只能在电脑本机读取文件传输助手；手机或局域网页面不能触发桌面自动化。",
        )
    if not runtime.settings.wechat.desktop_read.enabled:
        raise HTTPException(
            status_code=422,
            detail="读取文件传输助手已在配置中关闭（wechat.desktop_read.enabled）。",
        )
    if _capture_lock.locked():
        raise HTTPException(status_code=409, detail="正在读取微信内容，请稍候再试。")

    async def progress(message: str) -> None:
        trace.event("progress", message=message)
        await runtime.events.publish(
            {"type": "wechat.capture.progress", "message": message}
        )

    trace = WechatTrace(source="wechat-capture")
    trace.event(
        "request_start",
        client=host,
        use_llm_agent=runtime.settings.wechat.desktop_read.use_llm_agent,
        model=runtime.settings.agent.model,
    )

    async with _capture_lock:
        # 前端用这两个生命周期事件驱动屏幕边缘的“接管”特效；进度事件沿用 progress。
        await runtime.events.publish(
            {
                "type": "wechat.capture.started",
                "message": "正在接管电脑，准备读取文件传输助手…",
                "seconds": 3,
            }
        )
        capture_ok = False
        capture_error: str | None = None
        try:
            try:
                text = await runtime.wechat_text_reader.capture_last_message(
                    progress=progress, trace=trace
                )
            except WechatTextError as exc:
                capture_error = str(exc)
                trace.event("capture_error", error=capture_error)
                raise HTTPException(status_code=422, detail=capture_error) from exc
            except Exception:
                logger.exception("读取文件传输助手失败")
                capture_error = (
                    "读取微信内容时出错了，请重试；如果反复失败，请确认微信已打开。"
                )
                trace.event("capture_exception")
                raise HTTPException(
                    status_code=500,
                    detail=capture_error,
                ) from None
            capture_ok = True
            trace.event("capture_done", chars=len(text))
            await progress("正在交给定制打印 AI 处理…")
        finally:
            await runtime.events.publish(
                {
                    "type": "wechat.capture.finished",
                    "ok": capture_ok,
                    "message": (
                        "读取完成"
                        if capture_ok
                        else capture_error or "读取未完成"
                    ),
                }
            )
        layout_started = time.perf_counter()
        try:
            # 和聊天里的“定制打印”完全同一条流程：微信原文直接作为提示词。
            draft = await runtime.custom_content_agent.generate(text)
        except CustomContentError as exc:
            trace.event(
                "layout_error",
                duration_ms=round(
                    (time.perf_counter() - layout_started) * 1000, 1
                ),
                error=str(exc),
            )
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        document = draft.document
        trace.event(
            "layout_done",
            duration_ms=round((time.perf_counter() - layout_started) * 1000, 1),
            title=document.title,
            blocks=len(document.blocks),
        )

    await progress("正在生成预览…")
    render_started = time.perf_counter()
    rendered = await _render_custom_document(runtime, document)
    trace.event(
        "render_done",
        duration_ms=round((time.perf_counter() - render_started) * 1000, 1),
        render_id=rendered.render_id,
    )
    trace.event("request_done", total_ms=trace.elapsed_ms())
    return text, document, rendered


@router.post("/wechat-text/capture", response_model=WechatTextCaptureOut)
async def capture_wechat_text(
    request: Request,
    runtime: RuntimeDep,
) -> WechatTextCaptureOut:
    """读取电脑微信“文件传输助手”最后一条纯文本并生成预览。

    仅电脑本机可用；只读复制最后一条，不发送、不修改、不删除消息。
    """
    text, document, rendered = await _capture_wechat_text(runtime, request)
    return WechatTextCaptureOut(
        text=text,
        char_count=len(text.strip()),
        document=document,
        render_id=rendered.render_id,
        preview_url=rendered.preview_url,
        warnings=rendered.warnings,
    )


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
    payload: CustomChatRequest,
    request: Request,
    runtime: RuntimeDep,
) -> CustomChatOut:
    """自然语言 → Agent 生成结构化文档 → 排版预览。

    聊天里说“获取文件传输助手内容 / 打印文件传输助手里的作业”时，
    不经过 LLM，直接走同一套只读桌面自动化。
    """
    if _is_wechat_capture_request(payload.message):
        text, document, rendered = await _capture_wechat_text(runtime, request)
        char_count = len(text.strip())
        return CustomChatOut(
            reply=f"已读取文件传输助手最后一条（{char_count} 字），请预览；"
            "满意后点“打印这份”。",
            document=document,
            render_id=rendered.render_id,
            preview_url=rendered.preview_url,
            warnings=rendered.warnings,
            wechat_text=text,
            wechat_char_count=char_count,
        )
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


def _render_page_count(runtime: RuntimeDep, source: Path) -> int:
    try:
        info = runtime.doc_pipeline.analyze(source)
    except PdfAnalysisError as exc:
        raise HTTPException(status_code=422, detail=f"预览文件打不开：{exc}") from exc
    if info.page_count <= 0:
        raise HTTPException(status_code=422, detail="预览文件没有可打印的页面。")
    return info.page_count


@router.get("/renders/{render_id}/pages", response_model=FilePagesOut)
def render_pages(render_id: str, runtime: RuntimeDep) -> FilePagesOut:
    """返回预览稿的页数，供定制打印的页码选择使用。"""
    source = _render_path(runtime, render_id)
    return FilePagesOut(page_count=_render_page_count(runtime, source), kind="pdf")


@router.get("/renders/{render_id}/pages/{page}")
def render_page_image(
    render_id: str,
    page: int,
    runtime: RuntimeDep,
    width: int = Query(default=1400, ge=120, le=2000),
) -> FileResponse:
    """把预览稿的某一页渲染成缩略图。"""
    source = _render_path(runtime, render_id)
    if page < 1:
        raise HTTPException(status_code=404, detail="页码从 1 开始。")
    page_count = _render_page_count(runtime, source)
    if page > page_count:
        raise HTTPException(status_code=404, detail=f"这份预览只有 {page_count} 页。")

    suffix = "" if width == 1400 else f"_w{width}"
    cache = (
        runtime.settings.preview_path
        / "content"
        / f"{render_id}_p{page}{suffix}.png"
    )
    if not (cache.is_file() and cache.stat().st_size > 0):
        try:
            make_thumbnail(source, cache, page_index=page - 1, max_width=width)
        except PreviewError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return FileResponse(
        cache,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=3600"},
    )


def _selected_render_pdf(
    runtime: RuntimeDep,
    render_id: str,
    source: Path,
    page_range: str | None,
    reverse_order: bool,
) -> Path:
    """按页码选择生成打印用 PDF；没有选页码时直接用预览稿。"""
    if not page_range and not reverse_order:
        return source

    key = hashlib.sha256(
        f"{page_range or ''}|{int(reverse_order)}".encode()
    ).hexdigest()[:12]
    target = (
        runtime.settings.cache_path
        / "content"
        / "print"
        / f"{render_id}_{key}.pdf"
    )
    if target.is_file() and target.stat().st_size > 0:
        return target

    temp = target.with_name(f"{target.stem}.{uuid.uuid4().hex}.pdf")
    try:
        merge_pdfs(
            [source], temp, page_range, reverse_order=reverse_order
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(temp, target)
    except PrintPrepareError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        temp.unlink(missing_ok=True)
    return target


@router.post("/renders/{render_id}/print", response_model=PrintJobOut)
async def print_render(
    render_id: str, payload: ContentPrintRequest, runtime: RuntimeDep
) -> PrintJobOut:
    """打印已经预览过的注音 PDF；用户在页面上点击打印即视为确认。"""
    source = _render_path(runtime, render_id)

    if payload.idempotency_key:
        existing = runtime.print_service.find_by_idempotency_key(
            payload.idempotency_key
        )
        if existing is not None:
            return PrintJobOut.from_record(existing)

    path = await asyncio.to_thread(
        _selected_render_pdf,
        runtime,
        render_id,
        source,
        payload.options.page_range,
        payload.options.reverse_order,
    )
    job = await runtime.print_service.submit(
        path, [], payload.options, idempotency_key=payload.idempotency_key
    )
    return PrintJobOut.from_record(job)
