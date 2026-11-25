"""文件列表、缩略图与整页预览。"""

from __future__ import annotations

import shutil
import threading
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from app.docpipe.base import ConverterError
from app.docpipe.pdf import PdfAnalysisError
from app.imagepipe.enhance import open_image
from app.ingest.service import IngestError, safe_filename
from app.renderer.preview import PreviewError, make_thumbnail
from app.storage.models import FileKind, FileRecord
from app.web.deps import RuntimeDep
from app.web.schemas import FileListOut, FileOut, FilePagesOut

router = APIRouter(prefix="/api/files", tags=["files"])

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


@router.get("/{file_id}/pages/{page}")
def get_page_image(
    file_id: str,
    page: int,
    runtime: RuntimeDep,
    width: int = Query(default=1400, ge=120, le=2000),
) -> FileResponse:
    record = runtime.file_repo.get(file_id)
    if record is None:
        raise HTTPException(status_code=404, detail="没有找到这个文件。")
    if page < 1:
        raise HTTPException(status_code=404, detail="页码从 1 开始。")
    source = _source_path(record)

    # 图片只有一页，直接复用整页缓存；PDF 按需要的宽度分别缓存缩略图。
    suffix = "" if record.kind is FileKind.IMAGE or width == 1400 else f"_w{width}"
    cache = runtime.settings.preview_path / f"{file_id}_p{page}{suffix}.png"
    if cache.is_file() and cache.stat().st_size > 0:
        return FileResponse(cache, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})

    try:
        if record.kind is FileKind.IMAGE:
            if page != 1:
                raise HTTPException(status_code=404, detail="图片只有一页。")
            image = open_image(source)
            image.thumbnail((1600, 2000))
            cache.parent.mkdir(parents=True, exist_ok=True)
            image.convert("RGB").save(cache, "PNG")
            image.close()
        else:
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
