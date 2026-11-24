"""探测微信 3.x / 4.x 常见接收目录。

目录结构可能随微信升级变化；这里只做只读探测，任何路径都可被配置覆盖。
除了默认的“文档”目录，还会：

- 读取微信 4.x 自己的存储位置配置（``%APPDATA%\\Tencent\\xwechat\\config``）；
- 在固定磁盘根目录按两层浅扫描 ``xwechat_files`` / ``WeChat Files``，
  以覆盖微信“更改文件保存位置”后放在其他盘的情况。

探测只读取目录名，不读取聊天内容，也不修改微信文件。
"""

from __future__ import annotations

import logging
import os
import string
from dataclasses import dataclass, field
from pathlib import Path

from app.config import Settings

logger = logging.getLogger(__name__)

_ROOT_NAMES = ("xwechat_files", "WeChat Files")
_CONFIG_ROOT_NAMES = {"xwechat_files", "WeChat Files"}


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


def _xwechat_config_dir() -> Path | None:
    """微信 4.x 在 APPDATA 下记录文件保存位置的位置。"""
    if os.name != "nt":
        return None
    appdata = os.getenv("APPDATA")
    if not appdata:
        return None
    return Path(appdata) / "Tencent" / "xwechat" / "config"


def _roots_from_xwechat_config() -> list[Path]:
    """读取微信 4.x 配置里的自定义存储根目录。

    配置文件通常只有一行绝对路径，例如 ``E:\\him69``；微信的数据目录
    是它下面的 ``xwechat_files``。也兼容直接写着数据目录本身的情况。
    """
    config_dir = _xwechat_config_dir()
    if config_dir is None or not config_dir.is_dir():
        return []

    found: list[Path] = []
    try:
        entries = list(config_dir.glob("*.ini"))
    except OSError:
        return found

    for entry in entries:
        try:
            text = entry.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for raw_line in text.splitlines():
            line = raw_line.strip().strip('"')
            if not line:
                continue
            candidate = Path(os.path.expandvars(line))
            if not candidate.is_absolute() or not candidate.is_dir():
                continue
            if candidate.name in _CONFIG_ROOT_NAMES:
                found.append(candidate)
                continue
            for name in _ROOT_NAMES:
                nested = candidate / name
                if nested.is_dir():
                    found.append(nested)
    return _dedupe(found)


def _fixed_drives() -> list[Path]:
    """只枚举本地固定磁盘，避免访问离线的网络盘/可移动盘时卡住。"""
    if os.name != "nt":
        return []
    import ctypes

    drive_fixed = 3
    drives: list[Path] = []
    for letter in string.ascii_uppercase:
        root = f"{letter}:\\"
        try:
            if ctypes.windll.kernel32.GetDriveTypeW(root) == drive_fixed:
                drives.append(Path(root))
        except (AttributeError, OSError):
            continue
    return drives


def _roots_from_drive_scan() -> list[Path]:
    """在固定磁盘根目录做两层浅扫描，兜底“自定义保存位置”。"""
    found: list[Path] = []
    for drive in _fixed_drives():
        try:
            entries = list(drive.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir():
                continue
            if entry.name in _ROOT_NAMES:
                found.append(entry)
                continue
            for name in _ROOT_NAMES:
                nested = entry / name
                if nested.is_dir():
                    found.append(nested)
    return _dedupe(found)


def _dedupe(paths: list[Path]) -> list[Path]:
    seen: set[str] = set()
    result: list[Path] = []
    for path in paths:
        key = os.path.normcase(str(path))
        if key in seen:
            continue
        seen.add(key)
        result.append(path)
    return result


def detect(settings: Settings) -> WechatDetection:
    notes: list[str] = []
    roots: list[Path] = []

    for configured in settings.wechat.watch_dirs:
        roots.append(settings.resolve_path(configured))

    auto_found: list[Path] = []
    if settings.wechat.auto_detect:
        auto_found.extend(_roots_from_xwechat_config())
        auto_found.extend(default_roots())
        auto_found.extend(_roots_from_drive_scan())
        roots.extend(auto_found)

    roots = _dedupe(roots)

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

    auto_existing = [path for path in existing if path in auto_found]
    if auto_existing:
        notes.append(
            "自动探测到微信目录: " + "；".join(str(path) for path in auto_existing)
        )

    if not existing:
        notes.append("没有可监听的微信目录；可使用打印收件箱兜底。")

    return WechatDetection(roots=existing, accounts=accounts, notes=notes)
