"""系统状态与脱敏配置。"""

from __future__ import annotations

from fastapi import APIRouter

from app import __version__
from app.web.deps import RuntimeDep

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/status")
def status(runtime: RuntimeDep) -> dict:
    return runtime.system_status()


@router.get("/info")
def info(runtime: RuntimeDep) -> dict:
    settings = runtime.settings
    return {
        "version": __version__,
        "app": {
            "name": settings.app.name,
            "lan_only": settings.app.lan_only,
            "port": settings.app.port,
            "kiosk": settings.app.kiosk,
        },
        "printing": {
            "backend": settings.print.backend,
            "printer_name": settings.print.printer_name,
            "defaults": settings.print.defaults.model_dump(mode="json"),
        },
        "agent": {
            "model": settings.agent.model,
            "llm_ready": runtime.agent_service.llm_ready,
            "fallback_rules": settings.agent.fallback_rules,
        },
        "storage": {
            "retention_days": settings.storage.retention_days,
            "max_file_mb": settings.storage.max_file_mb,
        },
        "features": {
            "wechat_watcher_running": runtime.watcher.running,
            "poem_search": settings.agent.web_search,
        },
    }
