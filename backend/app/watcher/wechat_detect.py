"""探测微信 3.x / 4.x 常见接收目录。

目录结构可能随微信升级变化；这里只做只读探测，任何路径都可被配置覆盖。
除了默认的“文档”目录，还会：

- 通过 Windows 已知文件夹接口解析“文档”的真实位置（兼容 OneDrive 重定向、
  中文物理目录名）；
- 读取微信 4.x 自己的存储位置配置（``%APPDATA%\\Tencent\\xwechat\\config``）；
- 检查 OneDrive（个人/商业）下可能被重定向的文档目录；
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
_CONFIG_ROOT_NAMES = set(_ROOT_NAMES)
# FOLDERID_Documents，见 Windows SDK knownfolders.h。
_DOCUMENTS_FOLDER_ID = "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"


@dataclass(frozen=True)
class WechatDetection:
    roots: list[Path] = field(default_factory=list)
    accounts: list[Path] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def available(self) -> bool:
        return bool(self.roots)


def _known_documents() -> Path | None:
    """用 Windows 已知文件夹 API 取“文档”，能跟随 OneDrive 重定向。"""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        ole32 = ctypes.WinDLL("ole32")
        shell32 = ctypes.WinDLL("shell32")
        ole32.CLSIDFromString.argtypes = [
            ctypes.c_wchar_p,
            ctypes.POINTER(_GUID),
        ]
        ole32.CLSIDFromString.restype = ctypes.c_long
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(_GUID),
            wintypes.DWORD,
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_wchar_p),
        ]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole32.CoTaskMemFree.restype = None

        guid = _GUID()
        if ole32.CLSIDFromString(_DOCUMENTS_FOLDER_ID, ctypes.byref(guid)) != 0:
            return None
        value = ctypes.c_wchar_p()
        if (
            shell32.SHGetKnownFolderPath(
                ctypes.byref(guid), 0, None, ctypes.byref(value)
            )
            != 0
            or not value.value
        ):
            return None
        try:
            path = Path(value.value)
        finally:
            ole32.CoTaskMemFree(ctypes.cast(value, ctypes.c_void_p))
        return path if path.is_dir() else None
    except Exception:
        logger.debug("读取系统“文档”目录失败", exc_info=True)
        return None


def _registry_documents() -> Path | None:
    """已知文件夹 API 不可用时的兜底：读注册表里的“文档”位置。"""
    if os.name != "nt":
        return None
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "Personal")
    except (OSError, ValueError):
        return None
    path = Path(os.path.expandvars(str(value)))
    return path if path.is_dir() else None


def _roots_under(base: Path) -> list[Path]:
    """在 base 的直接子目录和再下一层里查找微信数据根。"""
    found: list[Path] = []
    try:
        entries = list(base.iterdir())
    except OSError:
        return found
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
    return found


def _documents_candidates() -> list[Path]:
    """所有可能是“文档”的目录；重复项最后统一去重。"""
    candidates: list[Path] = []
    for resolver in (_known_documents, _registry_documents):
        path = resolver()
        if path is not None:
            candidates.append(path)
    home = (
        Path(os.path.expandvars("%USERPROFILE%")) if os.name == "nt" else Path.home()
    )
    candidates.append(home / "Documents")
    return _dedupe(candidates)


def default_roots() -> list[Path]:
    roots: list[Path] = []
    for documents in _documents_candidates():
        for name in _ROOT_NAMES:
            roots.append(documents / name)
    # OneDrive 会把“文档”重定向到 OneDrive\\文档（中文物理名），
    # 直接枚举 OneDrive 根目录，避免依赖具体语言。
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        base = os.getenv(var, "").strip()
        if base:
            roots.extend(_roots_under(Path(os.path.expandvars(base))))
    return _dedupe(roots)


def _xwechat_config_dir() -> Path | None:
    """微信 4.x 在 APPDATA 下记录文件保存位置的位置。"""
    if os.name != "nt":
        return None
    appdata = os.getenv("APPDATA")
    if not appdata:
        return None
    return Path(appdata) / "Tencent" / "xwechat" / "config"


def _read_config_text(entry: Path) -> str:
    """读取配置文件，兼容 UTF-8 与 UTF-16（微信新旧版本写法不同）。"""
    try:
        data = entry.read_bytes()
    except OSError:
        return ""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in data[:64]:
        return data.decode("utf-16", errors="ignore")
    return data.decode("utf-8-sig", errors="ignore")


def _iter_config_paths(text: str):
    """从配置文本里提取存在的绝对目录，兼容裸路径和 key=value 两种写法。"""
    for raw_line in text.splitlines():
        line = raw_line.strip().strip("\x00").strip().strip('"').strip()
        if not line or line[0] in "#;[":
            continue
        is_drive_path = (
            len(line) >= 3 and line[1] == ":" and line[2] in ("\\", "/")
        )
        if "=" in line and not is_drive_path:
            line = line.split("=", 1)[1].strip().strip('"').strip()
        try:
            path = Path(os.path.expandvars(os.path.expanduser(line)))
        except (OSError, ValueError):
            continue
        if path.is_absolute() and path.is_dir():
            yield path


def _roots_from_xwechat_config() -> list[Path]:
    """读取微信 4.x 配置里的自定义存储根目录。

    配置文件通常只有一行绝对路径，例如 ``D:\\Weixin``；微信的数据目录
    是它下面的 ``xwechat_files``。也兼容直接写着数据目录本身的情况。
    """
    config_dir = _xwechat_config_dir()
    if config_dir is None or not config_dir.is_dir():
        return []

    found: list[Path] = []
    try:
        entries = sorted(config_dir.glob("*.ini"))
    except OSError:
        return found

    for entry in entries:
        for candidate in _iter_config_paths(_read_config_text(entry)):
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
        found.extend(_roots_under(drive))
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
