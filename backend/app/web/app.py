"""FastAPI 应用装配与静态页面托管。"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.config import Settings, load_settings
from app.runtime import AppRuntime
from app.web.routes import (
    chat,
    content,
    files,
    health,
    print_jobs,
    system,
    wechat,
)
from app.web.routes import (
    settings as settings_routes,
)
from app.web.security import is_lan_client
from app.web.ws import router as ws_router

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        runtime = AppRuntime(settings)
        try:
            await runtime.start()
            app.state.runtime = runtime
            yield
        finally:
            await runtime.stop()

    app = FastAPI(
        title="滴滴打印",
        description="家庭打印助手本地服务",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.settings = settings

    @app.middleware("http")
    async def lan_guard(request: Request, call_next):
        if settings.app.lan_only:
            host = request.client.host if request.client else None
            if not is_lan_client(host):
                return JSONResponse(
                    status_code=403,
                    content={"detail": "滴滴打印只允许在家庭局域网内访问。"},
                )
        return await call_next(request)

    app.include_router(health.router)
    app.include_router(system.router)
    app.include_router(settings_routes.router)
    app.include_router(files.router)
    app.include_router(wechat.router)
    app.include_router(chat.router)
    app.include_router(content.router)
    app.include_router(print_jobs.router)
    app.include_router(ws_router)

    if (STATIC_DIR / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        if full_path.startswith(("api/", "ws/")):
            raise HTTPException(status_code=404, detail="接口不存在。")
        if not (STATIC_DIR / "index.html").is_file():
            return JSONResponse(
                {
                    "service": "didi-print",
                    "version": __version__,
                    "message": "前端尚未构建；开发模式请使用 Vite（5173），"
                    "生产构建请运行 npm run build:web。",
                    "api_docs": "/docs",
                }
            )
        candidate = (STATIC_DIR / full_path).resolve()
        if candidate.is_relative_to(STATIC_DIR.resolve()) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(STATIC_DIR / "index.html")

    return app
