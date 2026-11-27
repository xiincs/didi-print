"""日志配置：控制台 + 轮转文件。

默认单行文本；设置 ``DIDI_PRINT_LOG_JSON=1`` 输出 JSON 行，便于诊断包解析。
"""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime
from logging.handlers import RotatingFileHandler

from app.config import Settings

_TEXT_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created).astimezone().isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        for key in ("job_id", "file_id", "session_id"):
            if (value := getattr(record, key, None)) is not None:
                payload[key] = value
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(settings: Settings) -> None:
    """幂等配置根 logger。"""
    root = logging.getLogger()
    if getattr(root, "_didi_print_configured", False):
        return

    level_name = settings.app.log_level.upper()
    level = getattr(logging, level_name, logging.INFO)

    settings.log_path.mkdir(parents=True, exist_ok=True)
    use_json = os.getenv("DIDI_PRINT_LOG_JSON", "").strip() in {"1", "true", "yes"}
    formatter: logging.Formatter = JsonFormatter() if use_json else logging.Formatter(_TEXT_FORMAT)

    file_handler = RotatingFileHandler(
        settings.log_path / "didi-print.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    console = logging.StreamHandler(stream=sys.stdout)
    console.setFormatter(formatter)

    root.setLevel(level)
    root.addHandler(file_handler)
    root.addHandler(console)

    # 微信读取专用结构化 trace（JSON Lines，每次点击一个 run_id）。
    trace_logger = logging.getLogger("app.desktop.wechat_trace")
    if not getattr(trace_logger, "_didi_trace_configured", False):
        trace_logger.setLevel(logging.INFO)
        trace_logger.propagate = False
        trace_handler = RotatingFileHandler(
            settings.log_path / "wechat-agent.jsonl",
            maxBytes=5 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        trace_handler.setFormatter(logging.Formatter("%(message)s"))
        trace_logger.addHandler(trace_handler)
        trace_logger._didi_trace_configured = True  # type: ignore[attr-defined]

    # 图片 Agent 专用结构化 trace（JSON Lines，每张图片一个 run_id）。
    image_trace_logger = logging.getLogger("app.imagepipe.trace")
    if not getattr(image_trace_logger, "_didi_trace_configured", False):
        image_trace_logger.setLevel(logging.INFO)
        image_trace_logger.propagate = False
        image_trace_handler = RotatingFileHandler(
            settings.log_path / "image-agent.jsonl",
            maxBytes=5 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        image_trace_handler.setFormatter(logging.Formatter("%(message)s"))
        image_trace_logger.addHandler(image_trace_handler)
        image_trace_logger._didi_trace_configured = True  # type: ignore[attr-defined]

    # 第三方库的 DEBUG 日志噪声过大。
    logging.getLogger("watchdog").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.INFO)

    root._didi_print_configured = True  # type: ignore[attr-defined]
