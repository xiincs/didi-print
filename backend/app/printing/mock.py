"""模拟打印后端：输出 PDF 副本 + job.json，并可用状态文件注入异常。

调试方法：编辑 ``<data>/mock_printer/printer_state.json``，
把 state 改成 offline / paper_out / jammed / toner_low / error 后重新提交。
"""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path

from app.config import Settings
from app.printing.base import (
    BackendJobState,
    PrinterBackend,
    PrinterCapabilities,
    PrinterError,
    PrinterState,
    PrinterStatus,
    PrintJobState,
    PrintOptions,
)
from app.utils.time import utcnow

logger = logging.getLogger(__name__)

_STATE_HINTS: dict[str, tuple[PrinterState, str]] = {
    "online": (PrinterState.ONLINE, "模拟打印机在线"),
    "offline": (PrinterState.OFFLINE, "打印机脱机了：检查 USB 线和电源，好了说“继续”。"),
    "paper_out": (PrinterState.PAPER_OUT, "打印机缺纸：放入 A4 纸后说“继续”。"),
    "jammed": (PrinterState.JAMMED, "打印机卡纸：打开盖子取出纸张后说“继续”。"),
    "toner_low": (PrinterState.TONER_LOW, "墨粉不足：仍可打印，但效果可能变淡。"),
    "error": (PrinterState.ERROR, "打印机报告故障，请检查面板提示。"),
}


class MockPrinter(PrinterBackend):
    name = "mock"
    printer_name = "模拟打印机"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.root = settings.mock_printer_path
        self.state_file = self.root / "printer_state.json"
        self.root.mkdir(parents=True, exist_ok=True)
        if not self.state_file.exists():
            self._write_state("online")
        self._states: dict[str, BackendJobState] = {}

    def _write_state(self, state: str, message: str = "") -> None:
        self.state_file.write_text(
            json.dumps({"state": state, "message": message}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _read_state(self) -> tuple[PrinterState, str]:
        try:
            payload = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return PrinterState.UNKNOWN, "模拟打印机状态文件不可读"
        raw = str(payload.get("state", "unknown")).lower()
        state, default_hint = _STATE_HINTS.get(raw, (PrinterState.UNKNOWN, "模拟打印机状态未知"))
        return state, str(payload.get("message") or default_hint)

    def capabilities(self) -> PrinterCapabilities:
        state, _ = self._read_state()
        return PrinterCapabilities(
            backend=self.name,
            printer_name="模拟打印机",
            online=state is PrinterState.ONLINE,
            supports_color=False,
            supports_duplex=False,
            papers=["A4", "A5"],
            source="mock",
        )

    def status(self) -> PrinterStatus:
        state, message = self._read_state()
        return PrinterStatus(
            backend=self.name,
            printer_name="模拟打印机",
            state=state,
            message=message,
            queue_jobs=sum(
                1 for value in self._states.values() if value is BackendJobState.SUBMITTED
            ),
        )

    def submit(self, pdf_path: Path, options: PrintOptions, job_id: str) -> PrintJobState:
        if not pdf_path.is_file():
            raise PrinterError("打印文件不存在，无法提交。")

        job_dir = self.root / "output" / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        output_pdf = job_dir / "document.pdf"
        shutil.copy2(pdf_path, output_pdf)

        state, hint = self._read_state()
        if state in {PrinterState.OFFLINE, PrinterState.PAPER_OUT, PrinterState.JAMMED, PrinterState.ERROR}:
            job_state = BackendJobState.FAILED
        else:
            job_state = BackendJobState.SUBMITTED
        self._states[job_id] = job_state

        payload = {
            "job_id": job_id,
            "status": job_state.value,
            "backend": self.name,
            "printer_name": "模拟打印机",
            "options": options.model_dump(mode="json"),
            "source_pdf": str(pdf_path),
            "output_pdf": str(output_pdf),
            "created_at": utcnow().isoformat(),
            "printer_state": state.value,
            "message": hint,
        }
        (job_dir / "job.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        logger.info("模拟打印任务 %s: %s", job_id, job_state.value)
        return PrintJobState(job_id=job_id, state=job_state, message=hint, detail=payload)

    def cancel(self, job_id: str) -> bool:
        if self._states.get(job_id) not in {BackendJobState.SUBMITTED, BackendJobState.PRINTING}:
            return False
        self._states[job_id] = BackendJobState.CANCELLED
        return True

    def job_state(self, job_id: str) -> PrintJobState:
        state = self._states.get(job_id)
        if state is None:
            job_file = self.root / "output" / job_id / "job.json"
            if job_file.is_file():
                try:
                    payload = json.loads(job_file.read_text(encoding="utf-8"))
                    state = BackendJobState(str(payload.get("status", "unknown")))
                    return PrintJobState(
                        job_id=job_id,
                        state=state,
                        message=str(payload.get("message", "")),
                        detail=payload,
                    )
                except (OSError, json.JSONDecodeError, ValueError):
                    pass
            return PrintJobState(job_id=job_id, state=BackendJobState.UNKNOWN, message="找不到打印任务")
        return PrintJobState(job_id=job_id, state=state, message="")
