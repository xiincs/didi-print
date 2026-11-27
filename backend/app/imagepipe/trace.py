"""图片 Agent 的结构化 trace。

每张图片的一次 review 生成一个 run_id，逐事件写入
``<data>/logs/image-agent.jsonl``。用于定位 finish_reason、推理 token、
工具失败和提前退出的真实原因；不记录图片内容，只记录长度和身份字段。
"""

from __future__ import annotations

import contextlib
import json
import logging
import time
import uuid
from datetime import datetime
from typing import Any

logger = logging.getLogger("app.imagepipe.trace")


class ImageTrace:
    def __init__(self, *, source: str = "image-agent") -> None:
        self.run_id = uuid.uuid4().hex[:8]
        self.source = source
        self.started = time.perf_counter()

    def elapsed_ms(self) -> float:
        return round((time.perf_counter() - self.started) * 1000, 1)

    def event(self, name: str, **fields: Any) -> None:
        payload: dict[str, Any] = {
            "ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "run_id": self.run_id,
            "source": self.source,
            "event": name,
            "elapsed_ms": self.elapsed_ms(),
        }
        for key, value in fields.items():
            if isinstance(value, str) and len(value) > 500:
                value = value[:500] + "…"
            payload[key] = value
        # trace 不能影响业务：写盘失败只丢失诊断信息。
        with contextlib.suppress(Exception):
            logger.info(json.dumps(payload, ensure_ascii=False, default=str))
