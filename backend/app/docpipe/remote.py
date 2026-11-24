"""可选服务器转换后端（默认关闭）。

只在配置了 converter.remote_url 时使用；上传文件 → 下载 PDF → 服务端删除临时文件。
这是隐私取舍，家庭默认不启用。
"""

from __future__ import annotations

import logging
from pathlib import Path

import httpx

from app.config import Settings
from app.docpipe.base import ConverterError, ConverterUnavailable

logger = logging.getLogger(__name__)


class RemoteConverter:
    name = "remote"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def available(self) -> bool:
        return bool(self.settings.converter.remote_url.strip())

    def convert(self, source: Path, output_dir: Path, timeout_seconds: int) -> Path:
        base_url = self.settings.converter.remote_url.strip().rstrip("/")
        if not base_url:
            raise ConverterUnavailable("未配置远程转换服务。")
        output_dir.mkdir(parents=True, exist_ok=True)
        destination = output_dir / f"{source.stem}.pdf"
        try:
            with httpx.Client(timeout=timeout_seconds) as client:
                with source.open("rb") as fp:
                    response = client.post(
                        f"{base_url}/convert",
                        files={"file": (source.name, fp, "application/octet-stream")},
                    )
                response.raise_for_status()
                destination.write_bytes(response.content)
        except httpx.HTTPError as exc:
            raise ConverterError(f"远程转换失败：{exc}") from exc
        if not destination.is_file() or destination.stat().st_size == 0:
            raise ConverterError("远程转换没有返回有效 PDF。")
        return destination
