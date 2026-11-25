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
from app.imagepipe.adjust import (
    ImageAdjustment,
    build_plan,
    compose_preview_page,
    effective_page_count,
    render_file_pages,
)
from app.imagepipe.analysis import ImageReport, image_revision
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
    """``include_all_images`` 用于“查看全部图片”；默认尊重接收名单。"""
    sessions: list[str] | None = None
    if not include_all_images:
        accepted = runtime.accepted_image_sessions()
        if accepted:
            sessions = accepted
    records = runtime.file_repo.list_recent(limit=limit, image_sessions=sessions)
    # 后台预热图片分析；不阻塞列表返回，完成后通过 file.updated 通知前端。
    for record in records:
        if record.kind is FileKind.IMAGE:
            runtime.image_analysis.schedule(record.id)
    return FileListOut(files=[FileOut.from_record(record) for record in records])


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
                runtime.image_analysis.schedule(result.record.id)
        except IngestError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await file.close()
        shutil.rmtree(temp_dir, ignore_errors=True)

    return FileOut.from_record(result.record)


@router.get("/{file_id}", response_model=FileOut)
def get_file(file_id: str, runtime: RuntimeDep) -> FileOut:
    record = runtime.file_repo.get(file_id)
    if record is None:
        raise HTTPException(status_code=404, detail="没有找到这个文件。")
    return FileOut.from_record(record)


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
        report = runtime.image_analysis.analyze(record.id)
        current = runtime.file_repo.get(record.id) or record
        adjustment = ImageAdjustment.from_meta(current.meta)
        page_count = effective_page_count(report, adjustment, runtime.settings)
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
    report: ImageReport,
    page: int,
) -> FileResponse:
    adjustment = ImageAdjustment.from_meta(record.meta)
    plan = build_plan(report, adjustment, runtime.settings)
    if page < 1 or page > plan.page_count:
        raise HTTPException(
            status_code=404,
            detail=f"这张图片只有 {plan.page_count} 页。",
        )
    revision = image_revision(
        record.sha256, record.meta.get("image_report"), adjustment.to_dict()
    )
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
        pages = render_file_pages(
            _source_path(record),
            report,
            plan,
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


def _build_image_report(
    runtime: RuntimeDep,
    record: FileRecord,
    report: ImageReport | None,
) -> ImageReportOut:
    adjustment = ImageAdjustment.from_meta(record.meta)
    plan = build_plan(report, adjustment, runtime.settings)
    revision = image_revision(
        record.sha256, record.meta.get("image_report"), adjustment.to_dict()
    )
    return ImageReportOut(
        file_id=record.id,
        analyzed=report is not None,
        doc_type=report.doc_type if report else "photo",
        width=report.width if report else 0,
        height=report.height if report else 0,
        blur_score=(
            round(report.blur_score, 1)
            if report and report.blur_score is not None
            else None
        ),
        brightness=round(report.brightness, 1) if report else 0,
        page_count=plan.page_count,
        mode="original" if adjustment.mode == "original" else "auto",
        rotation=plan.rotation,
        crop=plan.crop,
        split=plan.split,
        corners=adjustment.corners,
        detected_corners=(
            report.page_quad.points
            if report is not None and report.page_quad is not None
            else None
        ),
        split_available=(
            plan.split
            or (report is not None and report.two_page is not None)
            or (
                report is not None
                and report.doc_type == "document"
                and report.page_aspect is not None
                and report.page_aspect >= 1.9
                and report.width >= report.height * 1.4
            )
        ),
        revision=revision,
        actions=plan.actions,
        issues=(
            [ImageIssueOut(**issue.to_dict()) for issue in report.issues]
            if report
            else []
        ),
        needs_attention=report.needs_attention if report else False,
        suggested={
            "crop": report.suggested_crop if report else False,
            "split": report.suggested_split if report else False,
            "rotation": report.suggested_rotation if report else 0,
        },
    )


@router.get("/{file_id}/image-report", response_model=ImageReportOut)
def get_image_report(file_id: str, runtime: RuntimeDep) -> ImageReportOut:
    record = runtime.file_repo.get(file_id)
    if record is None:
        raise HTTPException(status_code=404, detail="没有找到这个文件。")
    if record.kind is not FileKind.IMAGE:
        raise HTTPException(status_code=422, detail="只有图片可以调整。")
    report = runtime.image_analysis.analyze(record.id)
    current = runtime.file_repo.get(record.id) or record
    return _build_image_report(runtime, current, report)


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

    report = runtime.image_analysis.analyze(record.id)
    current = runtime.file_repo.get(record.id) or record
    page_count = effective_page_count(report, merged, runtime.settings)
    if current.page_count != page_count:
        runtime.file_repo.set_status(
            current.id, current.status, page_count=page_count
        )
    _invalidate_image_previews(runtime, current.id)
    runtime.events.publish_threadsafe({"type": "file.updated", "file_id": current.id})
    return _build_image_report(runtime, current, report)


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
        report = runtime.image_analysis.analyze(record.id)
        current = runtime.file_repo.get(record.id) or record
        if report is None:
            if page != 1:
                raise HTTPException(status_code=404, detail="原图只有一页。")
            return _original_image_response(runtime, current)
        return _processed_image_response(runtime, current, report, page)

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
