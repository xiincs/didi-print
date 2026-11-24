"""文件列表与缩略图。"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from app.imagepipe.enhance import open_image
from app.renderer.preview import PreviewError, make_thumbnail
from app.storage.models import FileKind
from app.web.deps import RuntimeDep
from app.web.schemas import FileListOut, FileOut

router = APIRouter(prefix="/api/files", tags=["files"])


@router.get("", response_model=FileListOut)
def list_files(runtime: RuntimeDep, limit: int = Query(default=50, ge=1, le=200)) -> FileListOut:
    records = runtime.file_repo.list_recent(limit=limit)
    return FileListOut(files=[FileOut.from_record(record) for record in records])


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
