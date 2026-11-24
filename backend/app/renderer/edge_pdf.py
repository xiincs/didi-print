"""Microsoft Edge headless `--print-to-pdf`。

家里和开发机 Windows 11 自带 Edge，无需额外浏览器运行时。
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

from app.config import Settings

logger = logging.getLogger(__name__)


class RenderError(RuntimeError):
    """PDF 渲染失败，消息可展示给家人。"""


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
    with tempfile.TemporaryDirectory(prefix="didi-render-") as work:
        work_dir = Path(work)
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
            completed = subprocess.run(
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

    if not output_pdf.is_file() or output_pdf.stat().st_size == 0:
        detail = (completed.stderr or completed.stdout or "").strip()[:300]
        raise RenderError(f"没有生成 PDF。{detail}")
    logger.info("Edge 渲染完成: %s (%d bytes)", output_pdf, output_pdf.stat().st_size)
    return output_pdf
