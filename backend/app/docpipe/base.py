"""文档转换器接口。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


class ConverterError(RuntimeError):
    """转换失败，消息可展示给家人。"""


class ConverterUnavailable(ConverterError):
    """当前后端不可用（未安装/未配置）。"""


@dataclass(frozen=True)
class ConversionResult:
    pdf_path: Path
    backend: str
    warnings: list[str] = field(default_factory=list)


class DocConverter(Protocol):
    name: str

    def available(self) -> bool: ...

    def convert(self, source: Path, output_dir: Path, timeout_seconds: int) -> Path: ...
