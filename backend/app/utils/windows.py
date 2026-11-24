"""Windows 专用工具：DPAPI 密钥与单实例互斥。

DPAPI 仅当前 Windows 用户可解密；日志与配置都不应出现明文密钥。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)


def is_windows() -> bool:
    return os.name == "nt"


def dpapi_protect(data: bytes, *, description: str = "didi-print secret") -> bytes:
    if not is_windows():
        raise RuntimeError("DPAPI 只适用于 Windows。")
    import win32crypt

    return win32crypt.CryptProtectData(data, description, None, None, None, 0)


def dpapi_unprotect(blob: bytes) -> bytes:
    if not is_windows():
        raise RuntimeError("DPAPI 只适用于 Windows。")
    import win32crypt

    _description, data = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
    return data


def secret_dir() -> Path:
    base = Path(os.getenv("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    path = base / "DidiPrint" / "secrets"
    path.mkdir(parents=True, exist_ok=True)
    return path


def store_secret(name: str, value: str) -> Path:
    path = secret_dir() / f"{name}.bin"
    path.write_bytes(dpapi_protect(value.encode("utf-8")))
    return path


def load_secret(name: str) -> str | None:
    path = secret_dir() / f"{name}.bin"
    if not path.is_file():
        return None
    try:
        return dpapi_unprotect(path.read_bytes()).decode("utf-8")
    except Exception:
        logger.exception("读取 DPAPI 密钥失败: %s", name)
        return None


def acquire_single_instance(name: str = "Local\\DidiPrintBackend"):
    """返回互斥句柄；已有实例运行时返回 None。"""
    if not is_windows():
        return object()
    import win32event
    import winerror

    handle = win32event.CreateMutex(None, False, name)
    already_exists = win32api_get_last_error() == winerror.ERROR_ALREADY_EXISTS
    if already_exists:
        return None
    return handle


def win32api_get_last_error() -> int:
    import win32api

    return win32api.GetLastError()
