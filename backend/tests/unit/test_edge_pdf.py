from __future__ import annotations

import threading
import time

from app.renderer import edge_pdf


def test_wait_for_pdf_allows_late_write(tmp_path) -> None:
    """Edge 子进程可能晚于主进程写 PDF，等待逻辑应正确等到文件稳定。"""
    target = tmp_path / "late.pdf"

    def write_later() -> None:
        time.sleep(0.4)
        target.write_bytes(b"%PDF-1.4\n" + b"0" * 1024)

    thread = threading.Thread(target=write_later)
    thread.start()
    try:
        assert edge_pdf._wait_for_pdf(target, timeout_seconds=5) is True
    finally:
        thread.join()


def test_wait_for_pdf_returns_false_on_timeout(tmp_path) -> None:
    assert edge_pdf._wait_for_pdf(tmp_path / "missing.pdf", timeout_seconds=0.2) is False


def test_cleanup_work_dir_ignores_locked_files(monkeypatch, tmp_path) -> None:
    """Windows 上 Edge 延迟释放 lockfile 时，清理失败不能影响渲染结果。"""
    calls: list[object] = []

    def locked_rmtree(path: object) -> None:
        calls.append(path)
        raise PermissionError(32, "另一个程序正在使用此文件")

    monkeypatch.setattr(edge_pdf.shutil, "rmtree", locked_rmtree)
    monkeypatch.setattr(edge_pdf, "_CLEANUP_RETRY_SECONDS", 0)

    edge_pdf._cleanup_work_dir(tmp_path)

    assert len(calls) == edge_pdf._CLEANUP_ATTEMPTS
