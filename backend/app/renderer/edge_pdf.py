"""Microsoft Edge headless `--print-to-pdf`。

家里和开发机 Windows 11 自带 Edge，无需额外浏览器运行时。
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from app.config import Settings
from app.utils import spawn

logger = logging.getLogger(__name__)

# Edge 退出后仍可能有子进程短暂持有 profile 里的 lockfile/Crashpad，
# 或 PDF 由子进程晚于主进程写完，因此需要轮询等待再清理。
_PDF_WAIT_SECONDS = 10.0
_CLEANUP_ATTEMPTS = 10
_CLEANUP_RETRY_SECONDS = 0.3


class RenderError(RuntimeError):
    """PDF 渲染失败，消息可展示给家人。"""


def _wait_for_pdf(path: Path, timeout_seconds: float = _PDF_WAIT_SECONDS) -> bool:
    """等待 Edge 把 PDF 写完：文件存在、非空，且大小稳定。"""
    deadline = time.monotonic() + timeout_seconds
    last_size = -1
    stable_at: float | None = None
    while time.monotonic() < deadline:
        try:
            size = path.stat().st_size
        except OSError:
            size = -1
        if size > 0:
            if size != last_size:
                last_size = size
                stable_at = time.monotonic()
            elif stable_at is not None and time.monotonic() - stable_at >= 0.2:
                return True
        else:
            last_size = -1
            stable_at = None
        time.sleep(0.1)
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _cleanup_work_dir(path: Path) -> None:
    """尽力清理临时目录；Windows 上 Edge 延迟释放句柄不应导致渲染失败。"""
    for attempt in range(_CLEANUP_ATTEMPTS):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError as exc:
            if attempt == _CLEANUP_ATTEMPTS - 1:
                logger.warning("临时目录清理失败，留给系统稍后清理: %s (%s)", path, exc)
                return
            time.sleep(_CLEANUP_RETRY_SECONDS)


def find_edge(settings: Settings) -> Path | None:
    configured = settings.content.edge_path
    if configured is not None:
        candidate = settings.resolve_path(configured)
        if candidate.is_file():
            return candidate
    candidates = [
        Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"),
        Path("C:/Program Files/Microsoft/Edge/Application/msedge.exe"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    found = shutil.which("msedge.exe") or shutil.which("microsoft-edge")
    return Path(found) if found else None


def render_html_to_pdf(
    html: str,
    output_pdf: Path,
    settings: Settings,
    *,
    timeout_seconds: int = 60,
) -> Path:
    edge = find_edge(settings)
    if edge is None:
        raise RenderError("找不到 Microsoft Edge，无法生成注音 PDF。")

    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    work_dir = Path(tempfile.mkdtemp(prefix="didi-render-"))
    try:
        html_path = work_dir / "document.html"
        html_path.write_text(html, encoding="utf-8")
        profile_dir = work_dir / "edge-profile"
        args = [
            str(edge),
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--no-pdf-header-footer",
            f"--user-data-dir={profile_dir}",
            "--virtual-time-budget=3000",
            f"--print-to-pdf={output_pdf}",
            html_path.as_uri(),
        ]
        try:
            completed = spawn.run(
                args,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout_seconds,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            raise RenderError("页面渲染超时，请重试。") from exc
        except OSError as exc:
            raise RenderError(f"无法启动 Edge：{exc}") from exc

        # Edge 主进程可能先于实际写文件的子进程退出；等 PDF 稳定后再判断结果。
        if not _wait_for_pdf(output_pdf):
            detail = (completed.stderr or completed.stdout or "").strip()[:300]
            raise RenderError(f"没有生成 PDF。{detail}")
    finally:
        _cleanup_work_dir(work_dir)

    logger.info("Edge 渲染完成: %s (%d bytes)", output_pdf, output_pdf.stat().st_size)
    return output_pdf
