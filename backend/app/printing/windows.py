"""真实 Windows 打印后端：SumatraPDF CLI + 打印队列查询。

开发机未连接 HP 打印机，先用 Mock 后端；家里再按 M2 验收。
打印调用成功只代表“已提交队列”，不代表纸已输出。
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path

from app.config import Settings
from app.printing.base import (
    BackendJobState,
    ColorMode,
    DuplexMode,
    FitMode,
    PrinterBackend,
    PrinterCapabilities,
    PrinterError,
    PrinterStatus,
    PrinterUnavailable,
    PrintJobState,
    PrintOptions,
)
from app.printing.capabilities import query_capabilities, query_status

logger = logging.getLogger(__name__)


def _find_sumatra(settings: Settings) -> Path | None:
    configured = settings.print.sumatra_path
    if configured is not None:
        candidate = settings.resolve_path(configured)
        if candidate.is_file():
            return candidate
    for candidate in (
        settings.config_dir / "vendor" / "SumatraPDF" / "SumatraPDF.exe",
        settings.config_dir / "vendor" / "SumatraPDF.exe",
    ):
        if candidate.is_file():
            return candidate
    found = shutil.which("SumatraPDF.exe")
    return Path(found) if found else None


def _print_settings(options: PrintOptions) -> str:
    parts: list[str] = []
    parts.append("monochrome" if options.color is ColorMode.MONO else "color")
    if options.duplex is DuplexMode.DUPLEX:
        parts.append("duplexlong")
    else:
        parts.append("simplex")
    parts.append("noscale" if options.fit is FitMode.ACTUAL else "fit")
    if options.copies > 1:
        parts.append(f"{options.copies}x")
    if options.paper:
        parts.append(f"paper={options.paper}")
    return ",".join(parts)


class WindowsPrinter(PrinterBackend):
    name = "windows"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.printer_name = settings.print.printer_name

    def capabilities(self) -> PrinterCapabilities:
        return query_capabilities(self.printer_name)

    def status(self) -> PrinterStatus:
        return query_status(self.printer_name)

    def submit(self, pdf_path: Path, options: PrintOptions, job_id: str) -> PrintJobState:
        if not pdf_path.is_file():
            raise PrinterError("打印文件不存在，无法提交。")
        sumatra = _find_sumatra(self.settings)
        if sumatra is None:
            raise PrinterUnavailable(
                "找不到 SumatraPDF。请把 SumatraPDF.exe 放到 vendor/SumatraPDF/ 或修改配置。"
            )

        args: list[str] = [str(sumatra), "-silent"]
        if self.printer_name:
            args.extend(["-print-to", self.printer_name])
        args.extend(["-print-settings", _print_settings(options), str(pdf_path)])

        try:
            completed = subprocess.run(
                args,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=90,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PrinterError(f"调用打印机失败：{exc}") from exc

        if completed.returncode != 0:
            raise PrinterError(
                "打印程序返回错误，请检查打印机是否在线。"
                f"（代码 {completed.returncode}）"
            )

        logger.info("已提交 Windows 打印任务 %s -> %s", job_id, self.printer_name or "默认打印机")
        return PrintJobState(
            job_id=job_id,
            state=BackendJobState.SUBMITTED,
            message="已发送到打印机，请到打印机旁确认。",
            detail={"returncode": completed.returncode},
        )

    def cancel(self, job_id: str) -> bool:
        # SumatraPDF 不返回 spooler job id；按任务匹配队列过于脆弱，暂不支持取消。
        logger.warning("Windows 后端暂不支持取消任务: %s", job_id)
        return False

    def job_state(self, job_id: str) -> PrintJobState:
        status = self.status()
        if status.queue_jobs == 0:
            return PrintJobState(
                job_id=job_id,
                state=BackendJobState.UNKNOWN,
                message="打印队列已清空；打印机无传感器反馈，请到打印机旁确认。",
            )
        return PrintJobState(
            job_id=job_id,
            state=BackendJobState.PRINTING if status.queue_jobs else BackendJobState.UNKNOWN,
            message=status.message,
        )
