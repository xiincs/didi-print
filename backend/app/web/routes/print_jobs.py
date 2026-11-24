"""打印机状态与打印任务接口。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.web.deps import RuntimeDep
from app.web.schemas import PrinterOut, PrintJobOut, PrintSubmitRequest

router = APIRouter(prefix="/api", tags=["print"])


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
def submit_job(payload: PrintSubmitRequest, runtime: RuntimeDep) -> PrintJobOut:
    """校验确认令牌。PDF 准备流水线尚未串联，当前返回 501。"""
    state = runtime.agent_service.state_for(payload.session_id)
    if not state.token_valid(payload.confirmation_token):
        raise HTTPException(status_code=409, detail="确认已经过期，请重新说“打印”。")
    if set(payload.file_ids) != set(state.selected_file_ids):
        raise HTTPException(status_code=409, detail="文件已经变化，请重新确认。")
    if payload.options != state.options:
        raise HTTPException(status_code=409, detail="打印设置已经变化，请重新确认。")
    raise HTTPException(
        status_code=501,
        detail=(
            "打印流水线（PDF/图片合成、文档转换）尚未串联。"
            "Mock 打印后端、任务落库与取消接口已经就绪，等待 M1 接入。"
        ),
    )


@router.post("/print/jobs/{job_id}/cancel", response_model=PrintJobOut)
async def cancel_job(job_id: str, runtime: RuntimeDep) -> PrintJobOut:
    record = await runtime.print_service.cancel(job_id)
    if record is None:
        raise HTTPException(status_code=404, detail="没有找到这个打印任务。")
    return PrintJobOut.from_record(record)
