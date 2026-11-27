"""启动外部程序时绕开 PyInstaller 的 DLL 搜索目录。

PyInstaller 打包的进程会把 DLL 搜索目录设为包内的 ``_internal``；Windows
创建子进程时会复制这个目录，LibreOffice / SumatraPDF / Edge / ffmpeg 等
因此加载到包里自带的旧版 ucrtbase/VC 运行库，直接以 0xC0000142
（STATUS_DLL_INIT_FAILED）退出。这里在创建子进程的瞬间清空该目录，
创建完成后立即恢复，对正常开发环境没有任何影响。
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import threading
from typing import Any

_LOCK = threading.Lock()
_KERNEL32: Any = None


def _kernel32() -> Any:
    global _KERNEL32
    if _KERNEL32 is None:
        _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _KERNEL32.SetDllDirectoryW.restype = ctypes.c_int
    return _KERNEL32


def _current_dll_directory() -> str:
    buffer = ctypes.create_unicode_buffer(32768)
    length = _kernel32().GetDllDirectoryW(len(buffer), buffer)
    return buffer.value if length else ""


def _set_dll_directory(path: str | None) -> None:
    _kernel32().SetDllDirectoryW(path)


def popen(args: Any, **kwargs: Any) -> subprocess.Popen:
    """与 :class:`subprocess.Popen` 相同，但在 Windows 上清空 DLL 目录。"""
    if os.name != "nt":
        return subprocess.Popen(args, **kwargs)
    with _LOCK:
        previous = _current_dll_directory()
        try:
            _set_dll_directory(None)
            return subprocess.Popen(args, **kwargs)
        finally:
            _set_dll_directory(previous or None)


def run(
    args: Any,
    *,
    timeout: float | None = None,
    capture_output: bool = False,
    input: bytes | str | None = None,
    check: bool = False,
    **kwargs: Any,
) -> subprocess.CompletedProcess:
    """与 :func:`subprocess.run` 相同，但子进程不继承 PyInstaller 的 DLL 目录。"""
    if capture_output:
        kwargs.setdefault("stdout", subprocess.PIPE)
        kwargs.setdefault("stderr", subprocess.PIPE)
    if input is not None:
        kwargs.setdefault("stdin", subprocess.PIPE)
    process = popen(args, **kwargs)
    try:
        stdout, stderr = process.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        stdout, stderr = process.communicate()
        raise
    if check and process.returncode:
        raise subprocess.CalledProcessError(
            process.returncode, args, output=stdout, stderr=stderr
        )
    return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
