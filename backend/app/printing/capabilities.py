"""通过 PowerShell 查询 Windows 打印机能力与队列状态。

查询失败一律返回 unknown，不猜测能力（FR-4.3）。
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time

from app.printing.base import PrinterCapabilities, PrinterState, PrinterStatus
from app.utils import spawn

logger = logging.getLogger(__name__)

# 家用电脑上常见的虚拟打印机：默认打印机若是它们，任务会被“打印”成文件。
_VIRTUAL_PRINTER_PATTERN = (
    "Microsoft Print to PDF|Microsoft XPS Document Writer|OneNote|Fax|Send To"
)

_RESOLVE_PS_SCRIPT = rf"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$virtual = '{_VIRTUAL_PRINTER_PATTERN}'
try {{
    $printers = @(Get-Printer -ErrorAction Stop | Where-Object {{ $_.Name -notmatch $virtual }})
}} catch {{
    $printers = @()
}}
if (-not $printers) {{ exit 0 }}
$default = Get-CimInstance Win32_Printer |
    Where-Object {{ $_.Default -eq $true }} |
    Select-Object -First 1 -ExpandProperty Name
$target = ''
if ($default -and $default -notmatch $virtual) {{ $target = $default }}
if (-not $target) {{
    $target = ($printers | Where-Object {{ $_.PrinterStatus -ne 'Offline' }} |
        Select-Object -First 1).Name
}}
if (-not $target) {{ $target = $printers[0].Name }}
[Console]::Out.Write($target)
"""

_PS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$target = $env:DIDI_PRINTER_NAME
if (-not $target) {
    $target = Get-CimInstance Win32_Printer |
        Where-Object { $_.Default -eq $true } |
        Select-Object -First 1 -ExpandProperty Name
}
if (-not $target) { throw '没有找到默认打印机' }
$printer = Get-Printer -Name $target
$cfg = Get-PrintConfiguration -PrinterName $target
$jobs = @(Get-PrintJob -PrinterName $target -ErrorAction SilentlyContinue).Count
[pscustomobject]@{
    name = $target
    status = [string]$printer.PrinterStatus
    color = [bool]$cfg.Color
    duplex = [string]$cfg.DuplexingMode
    paper = [string]$cfg.PaperSize
    queue = [int]$jobs
} | ConvertTo-Json -Compress
"""

_STATUS_MAP = {
    "normal": PrinterState.ONLINE,
    "printing": PrinterState.ONLINE,
    "warmingup": PrinterState.ONLINE,
    "idle": PrinterState.ONLINE,
    "offline": PrinterState.OFFLINE,
    "paperjam": PrinterState.JAMMED,
    "paperout": PrinterState.PAPER_OUT,
    "tonerlow": PrinterState.TONER_LOW,
    "error": PrinterState.ERROR,
}

_STATE_HINTS = {
    PrinterState.ONLINE: "打印机在线",
    PrinterState.OFFLINE: "打印机脱机，检查 USB 线和电源。",
    PrinterState.JAMMED: "打印机卡纸，打开盖子取出纸张。",
    PrinterState.PAPER_OUT: "打印机缺纸，请放入 A4 纸。",
    PrinterState.TONER_LOW: "墨粉不足，仍可打印但颜色会变淡。",
    PrinterState.ERROR: "打印机报错，请查看面板提示。",
    PrinterState.UNKNOWN: "暂时读不到打印机状态。",
}


_resolve_cache: tuple[float, str] | None = None
_RESOLVE_TTL_SECONDS = 60.0
# 没有打印机时尽快重试，插上 USB 后界面能自己恢复。
_RESOLVE_FAILURE_TTL_SECONDS = 5.0


def _run_resolve() -> str:
    """返回一台真实打印机名称；没有找到时返回空字符串。"""
    if os.name != "nt":
        return ""
    try:
        completed = spawn.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                _RESOLVE_PS_SCRIPT,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("探测打印机失败: %s", exc)
        return ""
    if completed.returncode != 0:
        logger.warning("PowerShell 打印机探测失败: %s", completed.stderr.strip())
        return ""
    return completed.stdout.strip()


def resolve_printer_name() -> str:
    """自动选择一台真实打印机（排除“打印到 PDF”等虚拟队列），带缓存。"""
    global _resolve_cache
    now = time.monotonic()
    if _resolve_cache is not None:
        ttl = (
            _RESOLVE_TTL_SECONDS
            if _resolve_cache[1]
            else _RESOLVE_FAILURE_TTL_SECONDS
        )
        if now - _resolve_cache[0] < ttl:
            return _resolve_cache[1]
    name = _run_resolve()
    _resolve_cache = (now, name)
    if not name:
        logger.warning("没有找到可用打印机（已排除虚拟打印机）")
    return name


def _query(printer_name: str = "") -> dict | None:
    if os.name != "nt":
        return None
    target = printer_name.strip() or resolve_printer_name()
    if not target:
        return None
    env = dict(os.environ)
    env["DIDI_PRINTER_NAME"] = target
    try:
        completed = spawn.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                _PS_SCRIPT,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("查询打印机失败: %s", exc)
        return None
    if completed.returncode != 0:
        logger.warning("PowerShell 打印机查询失败: %s", completed.stderr.strip())
        return None
    try:
        payload = json.loads(completed.stdout.strip() or "null")
    except json.JSONDecodeError:
        logger.warning("打印机查询结果不是 JSON: %s", completed.stdout[:200])
        return None
    return payload if isinstance(payload, dict) else None


def query_capabilities(printer_name: str = "") -> PrinterCapabilities:
    payload = _query(printer_name)
    if payload is None:
        return PrinterCapabilities(
            backend="windows",
            printer_name=printer_name,
            source="unknown",
        )

    status = _STATUS_MAP.get(str(payload.get("status", "")).lower(), PrinterState.UNKNOWN)
    duplex = str(payload.get("duplex", "")).lower()
    papers = ["A4"]
    if (paper := payload.get("paper")) and str(paper).upper() not in {p.upper() for p in papers}:
        papers.append(str(paper))
    return PrinterCapabilities(
        backend="windows",
        printer_name=str(payload.get("name", printer_name)),
        online=status is PrinterState.ONLINE,
        supports_color=bool(payload.get("color")),
        supports_duplex=bool(duplex and "onesided" not in duplex),
        papers=papers,
        source="driver",
    )


def query_status(printer_name: str = "") -> PrinterStatus:
    payload = _query(printer_name)
    if payload is None:
        return PrinterStatus(
            backend="windows",
            printer_name=printer_name,
            state=PrinterState.UNKNOWN,
            message=_STATE_HINTS[PrinterState.UNKNOWN],
        )
    status = _STATUS_MAP.get(str(payload.get("status", "")).lower(), PrinterState.UNKNOWN)
    return PrinterStatus(
        backend="windows",
        printer_name=str(payload.get("name", printer_name)),
        state=status,
        message=_STATE_HINTS[status],
        queue_jobs=payload.get("queue") if isinstance(payload.get("queue"), int) else None,
    )
