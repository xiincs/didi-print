"""文件列表、缩略图与整页预览。"""

from __future__ import annotations

import contextlib
import logging
import shutil
import threading
import uuid
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from app.docpipe.base import ConverterError
from app.docpipe.pdf import PdfAnalysisError
from app.imagepipe.adjust import ImageAdjustment, compose_preview_page
from app.imagepipe.edit import render_image_pages
from app.imagepipe.edit_plan import (
    ImageAIResult,
    ai_revision,
    resolve_effective_plan,
)
from app.imagepipe.enhance import open_image
from app.ingest.service import IngestError, safe_filename
from app.renderer.preview import PreviewError, make_thumbnail
from app.storage.models import FileKind, FileRecord
from app.web.deps import RuntimeDep
from app.web.schemas import (
    FileListOut,
    FileOut,
    FilePagesOut,
    ImageAdjustmentIn,
    ImageIssueOut,
    ImageReportOut,
)

router = APIRouter(prefix="/api/files", tags=["files"])
logger = logging.getLogger(__name__)

# Word 转换（尤其 Word COM）不要并发执行。
_PREVIEW_LOCK = threading.Lock()


@router.get("", response_model=FileListOut)
def list_files(
    runtime: RuntimeDep,
    limit: int = Query(default=50, ge=1, le=200),
    include_all_images: bool = Query(default=False),
) -> FileListOut:
    """默认隐藏 AI 判断为“非学习内容”的图片；``include_all_images`` 显示全部。"""
    records = runtime.file_repo.list_recent(
        limit=limit, include_hidden_images=include_all_images
    )
    review_enabled = runtime.image_review.enabled
    # 入库时已经调度；这里兜底补扫旧图片/失败重启，不阻塞列表返回。
    for record in records:
        if record.kind is FileKind.IMAGE:
            runtime.image_review.schedule(record.id)
    hidden_count = runtime.file_repo.count_hidden_images()
    return FileListOut(
        files=[
            FileOut.from_record(record, review_enabled=review_enabled)
            for record in records
        ],
        hidden_image_count=hidden_count,
    )


_UPLOAD_CHUNK = 1024 * 1024


@router.post("/upload", response_model=FileOut)
async def upload_file(
    runtime: RuntimeDep, file: Annotated[UploadFile, File()]
) -> FileOut:
    """接收“浏览本机文件”选中的文件；只在本机处理，不上传云端。"""
    max_mb = runtime.settings.storage.max_file_mb
    max_bytes = max_mb * 1024 * 1024
    temp_dir = runtime.settings.cache_path / "uploads" / uuid.uuid4().hex
    temp_dir.mkdir(parents=True, exist_ok=True)
    target = temp_dir / safe_filename(file.filename or "本机文件")

    size = 0
    try:
        with target.open("wb") as handle:
            while chunk := await file.read(_UPLOAD_CHUNK):
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"文件太大，最多支持 {max_mb} MB。",
                    )
                handle.write(chunk)
        if size == 0:
            raise HTTPException(status_code=422, detail="这个文件是空的。")
        try:
            result = await run_in_threadpool(
                runtime.ingest_service.ingest, target, origin="upload"
            )
            if result.record.kind is FileKind.IMAGE:
                runtime.image_review.schedule(result.record.id)
        except IngestError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await file.close()
        shutil.rmtree(temp_dir, ignore_errors=True)

    return FileOut.from_record(
        result.record, review_enabled=runtime.image_review.enabled
    )


@router.get("/{file_id}", response_model=FileOut)
def get_file(file_id: str, runtime: RuntimeDep) -> FileOut:
    record = runtime.file_repo.get(file_id)
    if record is None:
        raise HTTPException(status_code=404, detail="没有找到这个文件。")
    if record.kind is FileKind.IMAGE and runtime.image_review.is_pending(record):
        # 兜底：直接按 ID 打开的旧图片也要补进 AI 队列。
        runtime.image_review.schedule(record.id)
        record = runtime.file_repo.get(record.id) or record
    return FileOut.from_record(record, review_enabled=runtime.image_review.enabled)


@router.get("/{file_id}/thumbnail")
def get_thumbnail(file_id: str, runtime: RuntimeDep) -> FileResponse:
    record = runtime.file_repo.get(file_id)
    if record is None or not record.workspace_path:
        raise HTTPException(status_code=404, detail="没有找到这个文件。")
    source = Path(record.workspace_path)
    if not source.is_file():
        raise HTTPException(status_code=404, detail="文件已被清理。")

    cache = runtime.settings.preview_path / f"{file_id}.png"
    if cache.is_file() and cache.stat().st_size > 0:
        return FileResponse(cache, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})

    cache.parent.mkdir(parents=True, exist_ok=True)
    try:
        if record.kind is FileKind.PDF:
            make_thumbnail(source, cache)
        elif record.kind is FileKind.IMAGE:
            image = open_image(source)
            image.thumbnail((720, 1024))
            image.convert("RGB").save(cache, "PNG")
            image.close()
        else:
            raise HTTPException(
                status_code=409,
                detail="Word 文件需要先转换成 PDF 才能预览。",
            )
    except PreviewError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return FileResponse(cache, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


# ---------- 整页预览 ----------


def _source_path(record: FileRecord) -> Path:
    if not record.workspace_path:
        raise HTTPException(status_code=404, detail="没有找到这个文件。")
    source = Path(record.workspace_path)
    if not source.is_file():
        raise HTTPException(status_code=404, detail="文件已被清理。")
    return source


def _preview_pdf(
    runtime: RuntimeDep, record: FileRecord, source: Path
) -> tuple[Path, int]:
    """返回可逐页渲染的 PDF 路径与页数；Word 会转换并缓存。"""
    if record.kind is FileKind.PDF:
        info = runtime.doc_pipeline.analyze(source)
        return source, info.page_count

    if record.kind is FileKind.WORD:
        cache_dir = runtime.settings.cache_path / "previews"
        cache_dir.mkdir(parents=True, exist_ok=True)
        pdf_path = cache_dir / f"{record.id}.pdf"
        if not (pdf_path.is_file() and pdf_path.stat().st_size > 0):
            with _PREVIEW_LOCK:
                if not (pdf_path.is_file() and pdf_path.stat().st_size > 0):
                    result = runtime.doc_pipeline.to_pdf(
                        source, cache_dir / f"{record.id}_convert"
                    )
                    shutil.copy2(result.pdf_path, pdf_path)
        info = runtime.doc_pipeline.analyze(pdf_path)
        return pdf_path, info.page_count

    if record.kind is FileKind.IMAGE:
        return source, 1

    raise HTTPException(status_code=422, detail="这种文件暂不支持预览。")


@router.get("/{file_id}/pages", response_model=FilePagesOut)
def get_pages(file_id: str, runtime: RuntimeDep) -> FilePagesOut:
    """返回页数；Word 首次请求会触发转换（可能较慢）。"""
    record = runtime.file_repo.get(file_id)
    if record is None:
        raise HTTPException(status_code=404, detail="没有找到这个文件。")

    if record.kind is FileKind.IMAGE:
        current = runtime.file_repo.get(record.id) or record
        effective = resolve_effective_plan(current.meta)
        page_count = effective.page_count
        if current.page_count != page_count:
            runtime.file_repo.set_status(
                current.id, current.status, page_count=page_count
            )
        return FilePagesOut(page_count=page_count, kind=current.kind.value)

    source = _source_path(record)
    try:
        _, page_count = _preview_pdf(runtime, record, source)
    except (PreviewError, ConverterError, PdfAnalysisError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if page_count <= 0:
        raise HTTPException(status_code=422, detail="这个文件没有可预览的页面。")
    if record.page_count != page_count:
        runtime.file_repo.set_status(record.id, record.status, page_count=page_count)
    return FilePagesOut(page_count=page_count, kind=record.kind.value)


def _original_image_response(runtime: RuntimeDep, record: FileRecord) -> FileResponse:
    source = _source_path(record)
    cache = runtime.settings.preview_path / f"{record.id}_original.png"
    if not (cache.is_file() and cache.stat().st_size > 0):
        cache.parent.mkdir(parents=True, exist_ok=True)
        image = open_image(source)
        try:
            image.thumbnail((1600, 2000))
            image.convert("RGB").save(cache, "PNG")
        finally:
            image.close()
    return FileResponse(
        cache,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=3600"},
    )


def _processed_image_response(
    runtime: RuntimeDep,
    record: FileRecord,
    page: int,
) -> FileResponse:
    effective = resolve_effective_plan(record.meta)
    if page < 1 or page > effective.page_count:
        raise HTTPException(
            status_code=404,
            detail=f"这张图片只有 {effective.page_count} 页。",
        )
    revision = ai_revision(record.sha256, record.meta)
    cache_dir = runtime.settings.preview_path / "images"
    cache = cache_dir / f"{record.id}_{revision}_p{page}.png"
    if cache.is_file() and cache.stat().st_size > 0:
        return FileResponse(
            cache,
            media_type="image/png",
            headers={"Cache-Control": "private, max-age=300"},
        )

    pages = []
    try:
        pages = render_image_pages(
            _source_path(record),
            effective.plan,
            effective.page_plans,
            manual_corners=(
                None if effective.original else effective.manual_corners
            ),
            max_long_edge=1600,
            grayscale=False,
        )
        index = page - 1
        if index >= len(pages):
            raise HTTPException(status_code=404, detail="这一页暂时无法预览。")
        composed = compose_preview_page(
            pages[index], margin_mm=runtime.settings.image.margin_mm
        )
        cache_dir.mkdir(parents=True, exist_ok=True)
        composed.save(cache, "PNG")
        composed.close()
    except HTTPException:
        raise
    except Exception:
        logger.exception("图片预览处理失败，退回原图: %s", record.display_name)
        if page != 1:
            raise HTTPException(
                status_code=404, detail="这一页暂时无法预览。"
            ) from None
        return _original_image_response(runtime, record)
    finally:
        for item in pages:
            item.close()

    return FileResponse(
        cache,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=300"},
    )


def _invalidate_image_previews(runtime: RuntimeDep, file_id: str) -> None:
    directory = runtime.settings.preview_path / "images"
    if not directory.is_dir():
        return
    for path in directory.glob(f"{file_id}_*.png"):
        with contextlib.suppress(OSError):
            path.unlink()


def _to_original_corner(point: list[float], rotation: int) -> list[float]:
    x, y = float(point[0]), float(point[1])
    if rotation == 90:
        return [y, 1.0 - x]
    if rotation == 180:
        return [1.0 - x, 1.0 - y]
    if rotation == 270:
        return [1.0 - y, x]
    return [x, y]


def _agent_detected_corners(record: FileRecord) -> list[list[float]] | None:
    ai = ImageAIResult.from_meta(record.meta)
    if ai is None or ai.verdict != "printable":
        return None
    # 拆页后每一页有自己的裁剪四角，无法用一组全局四角表示；
    # 手动四角会整体覆盖逐页计划，这里不显示自动四角，避免误导。
    if ai.pages:
        return None
    adjustment = ImageAdjustment.from_meta(record.meta)
    if adjustment.rotation and adjustment.rotation != ai.plan.rotation:
        # 用户手动转了方向，Agent 裁剪坐标不再可直接套用。
        return None
    crop = ai.plan.crop
    if not crop.active:
        return None
    if crop.mode == "rect" and crop.box is not None:
        x0, y0, x1, y1 = crop.box
        points = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
    elif crop.mode == "quad" and crop.corners is not None:
        points = [[x, y] for x, y in crop.corners]
    else:
        return None
    return [_to_original_corner(point, ai.plan.rotation) for point in points]


def _build_image_report(
    runtime: RuntimeDep,
    record: FileRecord,
) -> ImageReportOut:
    adjustment = ImageAdjustment.from_meta(record.meta)
    ai = ImageAIResult.from_meta(record.meta)
    effective = resolve_effective_plan(record.meta)
    review_enabled = runtime.image_review.enabled
    pending = runtime.image_review.is_pending(record)

    issues: list[ImageIssueOut] = []
    if ai is None:
        issues.append(
            ImageIssueOut(
                code="ai_pending" if review_enabled else "ai_off",
                severity="notice",
                message=(
                    "AI 正在识别图片，稍后会自动整理。"
                    if review_enabled
                    else "AI 识别未启用，图片将按原图打印。"
                ),
            )
        )
    else:
        for index, warning in enumerate(ai.warnings):
            severity = (
                "confirm"
                if any(word in warning for word in ("重拍", "模糊", "太暗", "切"))
                else "notice"
            )
            issues.append(
                ImageIssueOut(
                    code=f"ai_warning_{index}",
                    severity=severity,
                    message=warning,
                )
            )
        if ai.verdict == "unreadable":
            issues.insert(
                0,
                ImageIssueOut(
                    code="ai_unreadable",
                    severity="confirm",
                    message=ai.reason or "这张图片太模糊或太暗，建议重拍。",
                ),
            )
        elif ai.verdict == "uncertain":
            issues.insert(
                0,
                ImageIssueOut(
                    code="ai_uncertain",
                    severity="confirm",
                    message=ai.reason or "AI 不确定这是不是学习内容，请预览确认。",
                ),
            )
        if ai.status == "failed":
            issues.append(
                ImageIssueOut(
                    code="ai_failed",
                    severity="notice",
                    message=ai.error or "AI 整理失败，将按原图打印。",
                )
            )
        # queued/reviewing/optimizing 且暂时没有质量提示时，明确显示“还在整理”，
        # 避免前端把“没有问题”误显示成可以直接打印。
        if pending and not issues:
            activity = ai.activity if ai is not None else ""
            issues.append(
                ImageIssueOut(
                    code="ai_pending",
                    severity="notice",
                    message=(
                        f"AI 正在整理：{activity}"
                        if activity
                        else "AI 正在识别/整理图片，完成后会自动更新预览和页数。"
                    ),
                )
            )

    status = ai.status if ai is not None else (
        "queued" if review_enabled else "skipped"
    )
    verdict = ai.verdict if ai is not None else None
    summary = ""
    if adjustment.mode == "original":
        summary = "按原图打印"
    elif effective.manual_override:
        summary = " · ".join(effective.actions)
    elif ai is not None:
        if ai.status in {"queued", "reviewing", "optimizing"}:
            if ai.activity:
                summary = ai.activity
            elif ai.status == "queued":
                summary = "排队等待整理"
            elif ai.status == "optimizing":
                summary = "AI 整理中"
            else:
                summary = "AI 识别中"
        else:
            summary = ai.summary or " · ".join(effective.actions)
    actions = effective.actions
    page_crop = any(plan.crop.active for plan in effective.page_plans)

    return ImageReportOut(
        file_id=record.id,
        analyzed=bool(
            ai is not None
            and ai.verdict is not None
            and ai.status not in {"queued", "reviewing"}
        ),
        doc_type="document" if verdict in {"clean", "printable"} else "photo",
        page_count=effective.page_count,
        mode="original" if adjustment.mode == "original" else "auto",
        rotation=effective.rotation,
        crop=bool(
            not effective.original
            and (
                effective.plan.crop.active
                or effective.manual_corners
                or page_crop
            )
        ),
        split=effective.plan.split.active,
        split_available=bool(verdict == "printable" or effective.plan.split.active),
        corners=adjustment.corners,
        detected_corners=_agent_detected_corners(record),
        revision=ai_revision(record.sha256, record.meta),
        actions=actions,
        issues=issues,
        needs_attention=bool(ai is not None and ai.needs_attention),
        suggested={
            # Agent 计划或手动四角里有裁剪时，即使当前被“不裁边”关掉，
            # 也保留按钮用于恢复；没有可恢复的裁剪时隐藏，避免点击无效果。
            "crop": bool(
                (ai is not None and ai.plan.crop.active)
                or adjustment.corners
                or page_crop
            ),
            "split": verdict in {"printable", "unreadable", "uncertain"},
            "rotation": 0,
        },
        ai_status=status,
        activity=ai.activity if ai is not None else "",
        verdict=verdict,
        reason=ai.reason if ai is not None else "",
        summary=summary,
        warnings=list(ai.warnings) if ai is not None else [],
        ai_pending=pending,
        hidden=bool(ai is not None and ai.hidden),
    )


@router.get("/{file_id}/image-report", response_model=ImageReportOut)
def get_image_report(file_id: str, runtime: RuntimeDep) -> ImageReportOut:
    record = runtime.file_repo.get(file_id)
    if record is None:
        raise HTTPException(status_code=404, detail="没有找到这个文件。")
    if record.kind is not FileKind.IMAGE:
        raise HTTPException(status_code=422, detail="只有图片可以调整。")
    if runtime.image_review.is_pending(record):
        runtime.image_review.schedule(record.id)
    current = runtime.file_repo.get(record.id) or record
    return _build_image_report(runtime, current)


@router.patch("/{file_id}/image-adjustment", response_model=ImageReportOut)
def patch_image_adjustment(
    file_id: str,
    payload: ImageAdjustmentIn,
    runtime: RuntimeDep,
) -> ImageReportOut:
    record = runtime.file_repo.get(file_id)
    if record is None:
        raise HTTPException(status_code=404, detail="没有找到这个文件。")
    if record.kind is not FileKind.IMAGE:
        raise HTTPException(status_code=422, detail="只有图片可以调整。")

    current_adjustment = ImageAdjustment.from_meta(record.meta)
    merged = current_adjustment.merged(payload.model_dump(exclude_none=True))
    runtime.file_repo.patch_meta(record.id, image_adjustment=merged.to_dict())

    current = runtime.file_repo.get(record.id) or record
    page_count = resolve_effective_plan(current.meta).page_count
    if current.page_count != page_count:
        runtime.file_repo.set_status(
            current.id, current.status, page_count=page_count
        )
    _invalidate_image_previews(runtime, current.id)
    runtime.events.publish_threadsafe({"type": "file.updated", "file_id": current.id})
    return _build_image_report(runtime, current)


@router.post("/{file_id}/image-optimize", response_model=ImageReportOut)
async def rerun_image_optimize(
    file_id: str, runtime: RuntimeDep
) -> ImageReportOut:
    """用户手动“AI 重新优化”：清掉旧计划并重新判断。"""
    record = runtime.file_repo.get(file_id)
    if record is None:
        raise HTTPException(status_code=404, detail="没有找到这个文件。")
    if record.kind is not FileKind.IMAGE:
        raise HTTPException(status_code=422, detail="只有图片可以调整。")
    if not runtime.image_review.enabled:
        raise HTTPException(status_code=409, detail="图片 AI 识别未启用。")
    if not await runtime.image_review.rerun(record.id):
        raise HTTPException(status_code=409, detail="这张图片正在整理，请稍候。")
    current = runtime.file_repo.get(record.id) or record
    return _build_image_report(runtime, current)


@router.get("/{file_id}/pages/{page}")
def get_page_image(
    file_id: str,
    page: int,
    runtime: RuntimeDep,
    width: int = Query(default=1400, ge=120, le=2000),
    variant: Literal["processed", "original"] = Query(default="processed"),
) -> FileResponse:
    record = runtime.file_repo.get(file_id)
    if record is None:
        raise HTTPException(status_code=404, detail="没有找到这个文件。")
    if page < 1:
        raise HTTPException(status_code=404, detail="页码从 1 开始。")

    if record.kind is FileKind.IMAGE:
        if variant == "original":
            if page != 1:
                raise HTTPException(status_code=404, detail="原图只有一页。")
            return _original_image_response(runtime, record)
        current = runtime.file_repo.get(record.id) or record
        effective = resolve_effective_plan(current.meta)
        if page > effective.page_count:
            raise HTTPException(
                status_code=404,
                detail=f"这张图片只有 {effective.page_count} 页。",
            )
        return _processed_image_response(runtime, current, page)

    source = _source_path(record)

    # PDF/Word 按需要的宽度分别缓存缩略图。
    suffix = "" if width == 1400 else f"_w{width}"
    cache = runtime.settings.preview_path / f"{file_id}_p{page}{suffix}.png"
    if cache.is_file() and cache.stat().st_size > 0:
        return FileResponse(cache, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})

    try:
        pdf_path, page_count = _preview_pdf(runtime, record, source)
        if page > page_count:
            raise HTTPException(
                status_code=404,
                detail=f"这个文件只有 {page_count} 页。",
            )
        cache.parent.mkdir(parents=True, exist_ok=True)
        make_thumbnail(pdf_path, cache, page_index=page - 1, max_width=width)
    except (PreviewError, ConverterError, PdfAnalysisError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return FileResponse(cache, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})
