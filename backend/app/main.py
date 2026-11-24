"""后端进程入口。

Electron 生产环境会直接启动打包后的可执行文件；开发环境用
``python -m app``。监听地址默认 0.0.0.0，方便手机在同一局域网访问。
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import uvicorn

from app.config import load_settings
from app.logs import setup_logging
from app.paths import ensure_runtime_dirs
from app.web.app import create_app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="滴滴打印本地后端")
    parser.add_argument("--config", type=Path, default=None, help="YAML 配置文件路径")
    parser.add_argument("--host", default=None, help="覆盖监听地址")
    parser.add_argument("--port", type=int, default=None, help="覆盖监听端口")
    parser.add_argument("--log-level", default=None, help="DEBUG/INFO/WARNING")
    parser.add_argument("--reload", action="store_true", help="开发时自动重载")
    args = parser.parse_args(argv)

    settings = load_settings(args.config)
    if args.host:
        settings.app.host = args.host
    if args.port:
        settings.app.port = args.port
    if args.log_level:
        settings.app.log_level = args.log_level

    setup_logging(settings)
    ensure_runtime_dirs(settings)

    if args.reload:
        if settings.source_path is not None:
            os.environ["DIDI_PRINT_CONFIG"] = str(settings.source_path)
        uvicorn.run(
            "app.web.app:create_app",
            factory=True,
            host=settings.app.host,
            port=settings.app.port,
            reload=True,
            log_config=None,
        )
        return

    uvicorn.run(
        create_app(settings),
        host=settings.app.host,
        port=settings.app.port,
        log_config=None,
    )


if __name__ == "__main__":
    main()
