"""打印后端抽象。

所有后端只接受已经生成好的 PDF；文档/图片转换在流水线上完成。
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field


class ColorMode(StrEnum):
    MONO = "mono"
    COLOR = "color"


class DuplexMode(StrEnum):
    SIMPLEX = "simplex"
    DUPLEX = "duplex"


class FitMode(StrEnum):
    FIT = "fit"
    ACTUAL = "actual"


class Orientation(StrEnum):
    PORTRAIT = "portrait"
    LANDSCAPE = "landscape"


class PrinterState(StrEnum):
    ONLINE = "online"
    OFFLINE = "offline"
    PAPER_OUT = "paper_out"
    JAMMED = "jammed"
    TONER_LOW = "toner_low"
    ERROR = "error"
    UNKNOWN = "unknown"


class BackendJobState(StrEnum):
    SUBMITTED = "submitted"
    PRINTING = "printing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


class PrintOptions(BaseModel):
    paper: str = "A4"
    color: ColorMode = ColorMode.MONO
    duplex: DuplexMode = DuplexMode.SIMPLEX
    copies: int = Field(default=1, ge=1, le=999)
    fit: FitMode = FitMode.FIT
    orientation: Orientation = Orientation.PORTRAIT
    page_range: str | None = None
    reverse_order: bool = Field(
        default=False, description="是否按页码从大到小打印。"
    )


class PrinterCapabilities(BaseModel):
    backend: str
    printer_name: str = ""
    online: bool | None = None
    supports_color: bool | None = None
    supports_duplex: bool | None = None
    papers: list[str] = Field(default_factory=lambda: ["A4"])
    source: str = "unknown"  # driver | mock | unknown


class PrinterStatus(BaseModel):
    backend: str
    printer_name: str = ""
    state: PrinterState = PrinterState.UNKNOWN
    message: str = ""
    queue_jobs: int | None = None


class PrintJobState(BaseModel):
    job_id: str
    state: BackendJobState = BackendJobState.UNKNOWN
    message: str = ""
    detail: dict = Field(default_factory=dict)


class PrinterError(RuntimeError):
    """打印失败，消息面向家人。"""


class PrinterUnavailable(PrinterError):
    """后端未配置/工具缺失。"""


class PrinterBackend(Protocol):
    name: str
    printer_name: str

    def capabilities(self) -> PrinterCapabilities: ...

    def status(self) -> PrinterStatus: ...

    def submit(self, pdf_path: Path, options: PrintOptions, job_id: str) -> PrintJobState: ...

    def cancel(self, job_id: str) -> bool: ...

    def job_state(self, job_id: str) -> PrintJobState: ...
