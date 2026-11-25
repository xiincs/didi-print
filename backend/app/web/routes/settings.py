"""本地设置：定制打印自定义系统提示词等。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.web.deps import RuntimeDep
from app.web.schemas import CustomPromptIn, CustomPromptOut

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("/custom-prompt", response_model=CustomPromptOut)
def get_custom_prompt(runtime: RuntimeDep) -> CustomPromptOut:
    return CustomPromptOut(prompt=runtime.custom_system_prompt())


@router.put("/custom-prompt", response_model=CustomPromptOut)
def set_custom_prompt(
    payload: CustomPromptIn, runtime: RuntimeDep
) -> CustomPromptOut:
    try:
        prompt = runtime.set_custom_system_prompt(payload.prompt)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return CustomPromptOut(prompt=prompt)
