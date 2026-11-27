"""打印机状态与打印任务接口。"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Query

from app.printing.base import PrintOptions
from app.printing.prepare import PrintPrepareError
from app.storage.models import (
    FileKind,
    FileRecord,
    FileStatus,
    PrintJobRecord,
    PrintJobStatus,
)
from app.web.deps import RuntimeDep
from app.web.schemas import (
    PrintDirectRequest,
    PrinterOut,
    PrintJobOut,
    PrintSubmitRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["print"])

_BLOCKED_FILE_STATUSES = {FileStatus.FAILED, FileStatus.IGNORED, FileStatus.DELETED}


def _load_records(runtime: RuntimeDep, file_ids: list[str]) -> list[FileRecord]:
    records: list[FileRecord] = []
    for file_id in file_ids:
        record = runtime.file_repo.get(file_id)
        if record is None:
            raise HTTPException(
                status_code=404, detail="有文件找不到了，请刷新文件列表后重试。"
            )
        if record.status in _BLOCKED_FILE_STATUSES:
            raise HTTPException(
                status_code=409,
                detail=f"“{record.display_name}”现在不能打印，请重新放入文件。",
            )
        records.append(record)
    return records


def _pending_reviews(runtime: RuntimeDep, records: list[FileRecord]) -> list[FileRecord]:
    return [
        record
        for record in records
        if record.kind is FileKind.IMAGE and runtime.image_review.is_pending(record)
    ]


def _check_pending(
    runtime: RuntimeDep,
    records: list[FileRecord],
    *,
    allow_pending: bool,
) -> None:
    if allow_pending:
        return
    pending = _pending_reviews(runtime, records)
    if not pending:
        return
    raise HTTPException(
        status_code=409,
        detail={
            "code": "image_review_pending",
            "message": (
                f"还有 {len(pending)} 张图片正在 AI 整理，"
                "要等完成后再打印，还是按当前效果直接打印？"
            ),
            "count": len(pending),
            "file_ids": [record.id for record in pending],
            "names": [record.display_name for record in pending],
        },
    )


async def _prepare_and_submit(
    runtime: RuntimeDep,
    records: list[FileRecord],
    options: PrintOptions,
    idempotency_key: str | None,
) -> PrintJobRecord:
    try:
        prepared = await asyncio.to_thread(
            runtime.print_pipeline.prepare, records, options
        )
    except PrintPrepareError as exc:
        logger.warning("打印准备失败: %s", exc)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception:
        logger.exception("准备打印文件时出现异常")
        raise HTTPException(
            status_code=500,
            detail="准备打印文件时出错了，请重试或换一份文件。",
        ) from None

    if prepared.warnings:
        logger.info("打印准备提示: %s", "；".join(prepared.warnings))

    return await runtime.print_service.submit(
        prepared.pdf_path,
        [record.id for record in records],
        options,
        idempotency_key=idempotency_key,
    )


@router.get("/printers", response_model=PrinterOut)
def printers(runtime: RuntimeDep) -> PrinterOut:
    return PrinterOut(
        status=runtime.print_service.status(),
        capabilities=runtime.print_service.capabilities(),
    )


@router.get("/print/jobs", response_model=list[PrintJobOut])
def list_jobs(runtime: RuntimeDep, limit: int = Query(default=50, ge=1, le=200)) -> list[PrintJobOut]:
    return [PrintJobOut.from_record(record) for record in runtime.print_service.list_jobs(limit)]


@router.get("/print/jobs/{job_id}", response_model=PrintJobOut)
def get_job(job_id: str, runtime: RuntimeDep) -> PrintJobOut:
    record = runtime.print_service.get_job(job_id)
    if record is None:
        raise HTTPException(status_code=404, detail="没有找到这个打印任务。")
    return PrintJobOut.from_record(record)


@router.post("/print/jobs", response_model=PrintJobOut)
async def submit_job(payload: PrintSubmitRequest, runtime: RuntimeDep) -> PrintJobOut:
    """确认后把文件合成一个 PDF 并提交到打印后端。"""
    # 幂等优先：重复点击/超时重试直接返回同一个任务，即便确认令牌已失效。
    if payload.idempotency_key:
        existing = runtime.print_service.find_by_idempotency_key(payload.idempotency_key)
        if existing is not None:
            logger.info("打印任务幂等命中: %s", existing.id)
            return PrintJobOut.from_record(existing)

    state = runtime.agent_service.state_for(payload.session_id)
    if not state.token_valid(payload.confirmation_token):
        raise HTTPException(status_code=409, detail="确认已经过期，请重新说“打印”。")
    if set(payload.file_ids) != set(state.selected_file_ids):
        raise HTTPException(status_code=409, detail="文件已经变化，请重新确认。")
    if payload.options != state.options:
        raise HTTPException(status_code=409, detail="打印设置已经变化，请重新确认。")

    records = _load_records(runtime, payload.file_ids)
    _check_pending(runtime, records, allow_pending=payload.allow_pending)
    job = await _prepare_and_submit(
        runtime, records, payload.options, payload.idempotency_key
    )

    if job.status is PrintJobStatus.SUBMITTED:
        state.mark_submitted()
    elif job.status in {
        PrintJobStatus.FAILED,
        PrintJobStatus.CANCELLED,
        PrintJobStatus.UNKNOWN,
    }:
        state.mark_error()

    return PrintJobOut.from_record(job)


@router.post("/print/jobs/direct", response_model=PrintJobOut)
async def submit_direct(payload: PrintDirectRequest, runtime: RuntimeDep) -> PrintJobOut:
    """首页一键打印：不生成确认卡，直接提交选中的文件与当前参数。"""
    if payload.idempotency_key:
        existing = runtime.print_service.find_by_idempotency_key(
            payload.idempotency_key
        )
        if existing is not None:
            logger.info("直接打印幂等命中: %s", existing.id)
            return PrintJobOut.from_record(existing)

    records = _load_records(runtime, payload.file_ids)
    _check_pending(runtime, records, allow_pending=payload.allow_pending)
    job = await _prepare_and_submit(
        runtime, records, payload.options, payload.idempotency_key
    )
    return PrintJobOut.from_record(job)


@router.post("/print/jobs/{job_id}/cancel", response_model=PrintJobOut)
async def cancel_job(job_id: str, runtime: RuntimeDep) -> PrintJobOut:
    record = await runtime.print_service.cancel(job_id)
    if record is None:
        raise HTTPException(status_code=404, detail="没有找到这个打印任务。")
    return PrintJobOut.from_record(record)
