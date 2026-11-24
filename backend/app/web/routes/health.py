"""健康检查：Electron 启动后轮询此接口。"""

from __future__ import annotations

from fastapi import APIRouter

from app.web.deps import RuntimeDep

router = APIRouter(tags=["system"])


@router.get("/healthz")
def healthz(runtime: RuntimeDep) -> dict:
    return runtime.health()
