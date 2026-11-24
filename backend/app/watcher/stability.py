"""文件写入完成检测：大小与修改时间连续稳定，并且可独占读取。"""

from __future__ import annotations

import logging
import time
from pathlib import Path

logger = logging.getLogger(__name__)


def _sample(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_size, stat.st_mtime_ns


def _readable(path: Path) -> bool:
    try:
        with path.open("rb") as fp:
            fp.read(1)
        return True
    except OSError:
        return False


def wait_until_stable(
    path: Path,
    *,
    stable_seconds: float = 3.0,
    timeout_seconds: float = 120.0,
    poll_seconds: float = 0.4,
) -> bool:
    """等待文件稳定。超时返回 False，调用方可稍后重试。"""
    deadline = time.monotonic() + timeout_seconds
    previous = _sample(path)
    if previous is None:
        return False

    stable_since = time.monotonic()
    while time.monotonic() < deadline:
        time.sleep(poll_seconds)
        current = _sample(path)
        if current is None:
            return False
        if current != previous:
            previous = current
            stable_since = time.monotonic()
            continue
        if time.monotonic() - stable_since >= stable_seconds and _readable(path):
            return True
    logger.warning("等待文件稳定超时: %s", path)
    return False
