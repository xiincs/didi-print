"""LibreOffice portable / 系统安装的 headless 转换后端（家里默认）。"""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

from app.config import Settings
from app.docpipe.base import ConverterError, ConverterUnavailable
from app.utils import spawn

logger = logging.getLogger(__name__)


class LibreOfficeConverter:
    name = "libreoffice"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def find_executable(self) -> Path | None:
        configured = self.settings.converter.libreoffice_path
        if configured is not None:
            candidate = self.settings.resolve_path(configured)
            if candidate.is_file():
                return candidate
        for vendor in self.settings.vendor_dirs:
            for candidate in (
                vendor / "LibreOffice" / "program" / "soffice.exe",
                vendor / "LibreOfficePortable" / "App" / "libreoffice" / "program" / "soffice.exe",
            ):
                if candidate.is_file():
                    return candidate
        for candidate in (
            Path("C:/Program Files/LibreOffice/program/soffice.exe"),
            Path("C:/Program Files (x86)/LibreOffice/program/soffice.exe"),
        ):
            if candidate.is_file():
                return candidate
        found = shutil.which("soffice")
        return Path(found) if found else None

    def available(self) -> bool:
        return self.find_executable() is not None

    def convert(self, source: Path, output_dir: Path, timeout_seconds: int) -> Path:
        executable = self.find_executable()
        if executable is None:
            raise ConverterUnavailable(
                "未找到 LibreOffice。请安装 LibreOffice portable 并放到 vendor/LibreOffice。"
            )
        output_dir.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory(prefix="didi-lo-profile-") as profile:
            profile_uri = Path(profile).resolve().as_uri()
            args = [
                str(executable),
                f"-env:UserInstallation={profile_uri}",
                "--headless",
                "--norestore",
                "--convert-to",
                "pdf:writer_pdf_Export",
                "--outdir",
                str(output_dir),
                str(source),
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
                raise ConverterError("文档转换超时，请重试或换一份文件。") from exc
            except OSError as exc:
                raise ConverterError(f"无法启动 LibreOffice：{exc}") from exc

        stdout = (completed.stdout or "").strip()
        stderr = (completed.stderr or "").strip()
        if completed.returncode != 0:
            logger.warning(
                "LibreOffice 返回码 %s stdout=%r stderr=%r",
                completed.returncode,
                stdout[:500],
                stderr[:500],
            )
        destination = output_dir / f"{source.stem}.pdf"
        if not destination.is_file():
            detail = (stderr or stdout)[:300]
            raise ConverterError(
                f"文档转换失败，没有生成 PDF（退出码 {completed.returncode}）。{detail}"
            )
        if completed.returncode != 0:
            logger.warning("LibreOffice 返回码 %s，但已生成 PDF", completed.returncode)
        return destination
