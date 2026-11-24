"""PIN 配对与设备令牌（骨架）。

真正启用前需要：持久化设备、速率限制、二维码与前端配对页。
当前只提供可测试的服务，不拦截任何路由，避免骨架阶段把家人挡在门外。
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.utils.time import utcnow

PIN_TTL = timedelta(minutes=10)


@dataclass
class PairingService:
    _pin: str | None = None
    _pin_created_at: datetime | None = None
    _devices: dict[str, str] = field(default_factory=dict)

    def current_pin(self, *, rotate: bool = False) -> str:
        expired = (
            self._pin_created_at is not None and utcnow() - self._pin_created_at > PIN_TTL
        )
        if rotate or self._pin is None or self._pin_created_at is None or expired:
            self._pin = f"{secrets.randbelow(1_000_000):06d}"
            self._pin_created_at = utcnow()
        return self._pin

    def pair(self, pin: str, device_name: str) -> str:
        if self.current_pin() != pin:
            raise ValueError("配对码不正确或已过期。")
        token = secrets.token_urlsafe(32)
        self._devices[self._digest(token)] = device_name
        self._pin = None
        self._pin_created_at = None
        return token

    def verify(self, token: str) -> bool:
        return self._digest(token) in self._devices

    @staticmethod
    def _digest(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()
