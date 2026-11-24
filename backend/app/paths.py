"""运行目录解析与创建。"""

from __future__ import annotations

from pathlib import Path

from app.config import Settings


def ensure_runtime_dirs(settings: Settings) -> dict[str, Path]:
    """创建运行所需目录，返回命名后的路径集合。

    只创建 Agent 自己的工作目录，绝不触碰微信目录。
    """
    dirs = {
        "data": settings.data_path,
        "workspace": settings.workspace_path,
        "previews": settings.preview_path,
        "cache": settings.cache_path,
        "logs": settings.log_path,
        "inbox": settings.inbox_path,
        "mock_printer": settings.mock_printer_path,
        "content_cache": settings.cache_path / "content",
    }
    for path in dirs.values():
        path.mkdir(parents=True, exist_ok=True)
    return dirs
