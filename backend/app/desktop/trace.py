"""微信读取的结构化 trace。

每次点击「开始读取」生成一个 run_id，逐事件写入
`<data>/logs/wechat-agent.jsonl`。用于汇总每一步耗时和失败点。
"""

from __future__ import annotations

import contextlib
import json
import logging
import time
import uuid
from datetime import datetime
from typing import Any

logger = logging.getLogger("app.desktop.wechat_trace")


class WechatTrace:
    def __init__(self, *, source: str = "wechat-capture") -> None:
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
            "elapsed_ms": round((time.perf_counter() - self.started) * 1000, 1),
        }
        for key, value in fields.items():
            if isinstance(value, str) and len(value) > 500:
                value = value[:500] + "…"
            payload[key] = value
        with contextlib.suppress(Exception):  # trace 不能影响业务
            logger.info(json.dumps(payload, ensure_ascii=False, default=str))
