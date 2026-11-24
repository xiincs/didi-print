"""FastAPI 依赖。"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request

from app.runtime import AppRuntime


def get_runtime(request: Request) -> AppRuntime:
    runtime = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="服务正在启动，请稍后刷新。")
    return runtime


RuntimeDep = Annotated[AppRuntime, Depends(get_runtime)]
