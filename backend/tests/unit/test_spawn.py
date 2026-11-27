from __future__ import annotations

import ctypes
import os
import sys

import pytest

from app.utils import spawn

pytestmark = pytest.mark.skipif(os.name != "nt", reason="仅 Windows 需要 DLL 目录处理")


def _dll_directory() -> str:
    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetDllDirectoryW(len(buffer), buffer)
    return buffer.value if length else ""


def test_run_clears_dll_directory_for_child_and_restores(tmp_path):
    kernel32 = ctypes.windll.kernel32
    original = _dll_directory()
    kernel32.SetDllDirectoryW(str(tmp_path))
    try:
        probe = (
            "import ctypes;"
            "b=ctypes.create_unicode_buffer(32768);"
            "ctypes.windll.kernel32.GetDllDirectoryW(32768,b);"
            "print(b.value)"
        )
        completed = spawn.run(
            [sys.executable, "-c", probe], capture_output=True, text=True
        )
        assert completed.returncode == 0
        # 子进程不能继承 PyInstaller 的 _internal，否则 LibreOffice 会 0xC0000142。
        assert completed.stdout.strip() == ""
        # 父进程的 DLL 目录在启动子进程后立即恢复。
        assert _dll_directory() == str(tmp_path)
    finally:
        kernel32.SetDllDirectoryW(original or None)


def test_run_supports_input():
    completed = spawn.run(
        [sys.executable, "-c", "import sys;print(sys.stdin.read().upper())"],
        input=b"hello",
        capture_output=True,
    )

    assert completed.returncode == 0
    assert completed.stdout.strip() == b"HELLO"
