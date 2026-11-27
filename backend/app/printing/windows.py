"""真实 Windows 打印后端：SumatraPDF CLI + 打印队列查询。

开发机未连接 HP 打印机，先用 Mock 后端；家里再按 M2 验收。
打印调用成功只代表“已提交队列”，不代表纸已输出。
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import time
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
    PrinterState,
    PrinterStatus,
    PrinterUnavailable,
    PrintJobState,
    PrintOptions,
)
from app.printing.capabilities import (
    query_capabilities,
    query_status,
    resolve_printer_name,
)
from app.utils import spawn

logger = logging.getLogger(__name__)

# 这些状态继续提交只会让任务堆在队列里，家人却以为已经打印。
_BLOCKING_STATES = {
    PrinterState.OFFLINE,
    PrinterState.PAPER_OUT,
    PrinterState.JAMMED,
    PrinterState.ERROR,
}


def _find_sumatra(settings: Settings) -> Path | None:
    configured = settings.print.sumatra_path
    if configured is not None:
        candidate = settings.resolve_path(configured)
        if candidate.is_file():
            return candidate
    for vendor in settings.vendor_dirs:
        for candidate in (
            vendor / "SumatraPDF" / "SumatraPDF.exe",
            vendor / "SumatraPDF.exe",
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
    # 每次查询要启动一次 PowerShell（约 1.5 秒），界面和多个 API 会重复读取。
    # 界面缓存 10 秒；打印监控走 _fresh_status() 强制实时查询。
    _STATUS_TTL_SECONDS = 10.0
    _CAPABILITIES_TTL_SECONDS = 60.0

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._configured_printer_name = settings.print.printer_name
        self._capabilities_cache: tuple[float, PrinterCapabilities] | None = None
        self._status_cache: tuple[float, PrinterStatus] | None = None
        # 串行化 PowerShell 查询：/api/printers 与 /api/system/status 会并发刷新。
        self._query_lock = threading.RLock()

    @property
    def printer_name(self) -> str:
        """显式配置优先；留空时自动选一台真实打印机。"""
        configured = self._configured_printer_name.strip()
        return configured or resolve_printer_name()

    def _fresh_status(self) -> PrinterStatus:
        with self._query_lock:
            status = query_status(self.printer_name)
            self._status_cache = (time.monotonic(), status)
            return status

    def capabilities(self) -> PrinterCapabilities:
        with self._query_lock:
            now = time.monotonic()
            if (
                self._capabilities_cache is not None
                and now - self._capabilities_cache[0] < self._CAPABILITIES_TTL_SECONDS
            ):
                return self._capabilities_cache[1]
            capabilities = query_capabilities(self.printer_name)
            self._capabilities_cache = (now, capabilities)
            return capabilities

    def status(self) -> PrinterStatus:
        printer_name = self.printer_name
        if not printer_name:
            return PrinterStatus(
                backend=self.name,
                state=PrinterState.UNKNOWN,
                message="没有找到可用打印机，请检查电源、USB 连接和驱动。",
            )
        with self._query_lock:
            now = time.monotonic()
            if (
                self._status_cache is not None
                and now - self._status_cache[0] < self._STATUS_TTL_SECONDS
            ):
                return self._status_cache[1]
            status = query_status(printer_name)
            self._status_cache = (now, status)
            return status

    def submit(self, pdf_path: Path, options: PrintOptions, job_id: str) -> PrintJobState:
        if not pdf_path.is_file():
            raise PrinterError("打印文件不存在，无法提交。")

        # 必须显式指定真实打印机：系统默认可能是 Microsoft Print to PDF，
        # 留空会让家人以为打印了，实际只生成了一个文件。
        printer_name = self.printer_name
        if not printer_name:
            raise PrinterUnavailable(
                "没有找到可用打印机。请确认打印机已开机、USB 已连接并安装好驱动，然后重试。"
            )

        # 真机预检：脱机/缺纸/卡纸时直接给出中文指引，避免任务悄悄堆在队列里。
        # 读不到状态（UNKNOWN）时不拦截，仍按原流程提交。
        status = self._fresh_status()
        if status.state in _BLOCKING_STATES:
            raise PrinterError(
                status.message or "打印机当前不可用，请检查电源和 USB 线后重试。"
            )

        sumatra = _find_sumatra(self.settings)
        if sumatra is None:
            raise PrinterUnavailable(
                "找不到 SumatraPDF。请把 SumatraPDF.exe 放到 vendor/SumatraPDF/ 或修改配置。"
            )

        args: list[str] = [
            str(sumatra),
            "-silent",
            "-print-to",
            printer_name,
        ]
        args.extend(["-print-settings", _print_settings(options), str(pdf_path)])

        try:
            completed = spawn.run(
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

        logger.info("已提交 Windows 打印任务 %s -> %s", job_id, printer_name)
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
        """按 Windows 队列推断任务状态（FR-4.5）。

        队列清空且打印机没有报错 → 视为完成；这是家用打印机能拿到的最强信号，
        文案仍然提醒家人到打印机旁确认纸张，不宣称“物理输出已完成”。
        """
        status = self._fresh_status()
        if status.queue_jobs is None:
            return PrintJobState(
                job_id=job_id,
                state=BackendJobState.UNKNOWN,
                message=status.message or "暂时读不到打印队列，请到打印机旁确认。",
            )
        if status.queue_jobs > 0:
            return PrintJobState(
                job_id=job_id,
                state=BackendJobState.PRINTING,
                message=status.message or "正在打印…",
            )
        if status.state in {PrinterState.ONLINE, PrinterState.TONER_LOW}:
            return PrintJobState(
                job_id=job_id,
                state=BackendJobState.COMPLETED,
                message="打印队列已清空，请到打印机旁确认纸张。",
            )
        return PrintJobState(
            job_id=job_id,
            state=BackendJobState.UNKNOWN,
            message=status.message or "暂时读不到打印机状态。",
        )
