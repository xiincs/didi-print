"""探测微信 3.x / 4.x 常见接收目录。

目录结构可能随微信升级变化；这里只做只读探测，任何路径都可被配置覆盖。
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

from app.config import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WechatDetection:
    roots: list[Path] = field(default_factory=list)
    accounts: list[Path] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def available(self) -> bool:
        return bool(self.roots)


def default_roots() -> list[Path]:
    home = Path(os.path.expandvars("%USERPROFILE%")) if os.name == "nt" else Path.home()
    documents = home / "Documents"
    return [documents / "WeChat Files", documents / "xwechat_files"]


def detect(settings: Settings) -> WechatDetection:
    notes: list[str] = []
    roots: list[Path] = []

    for configured in settings.wechat.watch_dirs:
        roots.append(settings.resolve_path(configured))

    if settings.wechat.auto_detect:
        for candidate in default_roots():
            if candidate not in roots:
                roots.append(candidate)

    existing: list[Path] = []
    accounts: list[Path] = []
    for root in roots:
        if not root.exists():
            notes.append(f"未找到目录: {root}")
            continue
        existing.append(root)
        try:
            accounts.extend(p for p in root.iterdir() if p.is_dir())
        except OSError as exc:
            notes.append(f"无法读取目录 {root}: {exc}")

    if not existing:
        notes.append("没有可监听的微信目录；可使用打印收件箱兜底。")

    return WechatDetection(roots=existing, accounts=accounts, notes=notes)
