"""通过 PowerShell 查询 Windows 打印机能力与队列状态。

查询失败一律返回 unknown，不猜测能力（FR-4.3）。
"""

from __future__ import annotations

import json
import logging
import os
import subprocess

from app.printing.base import PrinterCapabilities, PrinterState, PrinterStatus

logger = logging.getLogger(__name__)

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


def _query(printer_name: str = "") -> dict | None:
    if os.name != "nt":
        return None
    env = dict(os.environ)
    env["DIDI_PRINTER_NAME"] = printer_name
    try:
        completed = subprocess.run(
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
