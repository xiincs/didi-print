"""桌面读取：LLM Agent 主路径 + 本地确定性兜底。

需求约束（FR-1.13 / 5.1.8）：

- 只在用户点击按钮时执行一次；不持续监听、不读数据库、不注入进程；
- 桌面动作（找窗口、截图、右键、点击、读剪贴板、恢复鼠标/前台）全部交给
  随安装包内置的 `computer-use-mcp` skill（MCP 工具）；
- 主路径在 `app.desktop.wechat_agent`：DeepSeek 模型自己看窗口/OCR/截图，
  自己决定下一步并纠错（不是固定步骤）。模型不可用（无密钥/余额/断网）时，
  本模块的确定性步骤兜底，保证按钮仍可用；
- 无人为干预：微信最小化/隐藏时自动恢复，完全没启动时自动启动第一个实例
  （微信是单实例程序，不会出现第二个实例）；登录页会提示用手机扫码；
- 自动进入「文件传输助手」；只点击右键菜单里的“复制”，出现
  “打开/另存为/播放/转文字”等非文字项立即停止；
- 复制前记录剪贴板序列号，复制后等序列号变化，只读取本次结果；
- 结束后恢复鼠标位置和原前台窗口。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ctypes
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from app.config import Settings
from app.desktop.trace import WechatTrace
from app.utils import spawn

logger = logging.getLogger(__name__)

_WECHAT_BUNDLES = ("weixin.exe", "wechat.exe")
_WECHAT_TITLES = {"微信", "weixin", "wechat"}
_FILE_HELPER = "文件传输助手"
_COPY_LABELS = {"复制", "複製"}
_MESSAGE_MARKERS = (
    "转发",
    "收藏",
    "多选",
    "引用",
    "提醒",
    "删除",
    "翻译",
    "撤回",
    "编辑",
)
_INPUT_MARKERS = ("粘贴", "全选", "剪切", "撤销")
_NON_TEXT_MARKERS = ("打开", "另存为", "保存", "播放", "转文字", "下载")
_LOGIN_BLOCK_MARKERS = ("扫码登录", "手机微信扫码", "切换账号")
_LOGIN_BUTTON = "进入微信"
_ACTION_TOOLS = {
    "click",
    "activate_window",
    "activate_app",
    "key",
    "mouse_move",
    "scroll",
    "type",
}
_USER_ACTIVE_RETRY_SECONDS = 4.5
# 用户刚点完按钮，skill 的 user-active guard 默认 4 秒；先等过这个窗口。
_USER_ACTIVE_INITIAL_WAIT = 4.2
# 窗口被最小化/托盘隐藏时，先尝试恢复；完全没启动时给微信启动留时间。
_WINDOW_WAIT_SECONDS = 20.0


class WechatTextError(RuntimeError):
    """读取失败，消息可直接展示给家人。"""


@dataclass(frozen=True)
class OcrLine:
    text: str
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class WindowInfo:
    window_id: int
    pid: int
    title: str
    bundle_id: str
    bounds: tuple[int, int, int, int]
    focused: bool
    minimized: bool
    on_screen: bool
    kind: str

    @property
    def area(self) -> int:
        left, top, right, bottom = self.bounds
        return max(0, right - left) * max(0, bottom - top)


@dataclass(frozen=True)
class ImageCapture:
    path: Path
    width: int
    height: int


# ---------------------------------------------------------------- 纯函数部分


def normalize_label(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def pick_copy_line(lines: Sequence[OcrLine]) -> OcrLine | None:
    """在菜单 OCR 结果里找“复制”项；按从上到下顺序取第一个。"""
    for line in sorted(lines, key=lambda item: item.y):
        label = normalize_label(line.text)
        if label in _COPY_LABELS:
            return line
        if label.startswith("复制") and len(label) <= 8:
            return line
    return None


def is_message_menu(lines: Sequence[OcrLine]) -> bool:
    return any(
        marker in normalize_label(line.text)
        for line in lines
        for marker in _MESSAGE_MARKERS
    )


def is_input_menu(lines: Sequence[OcrLine]) -> bool:
    return any(
        marker in normalize_label(line.text)
        for line in lines
        for marker in _INPUT_MARKERS
    )


def looks_non_text(lines: Sequence[OcrLine]) -> bool:
    return any(
        marker in normalize_label(line.text)
        for line in lines
        for marker in _NON_TEXT_MARKERS
    )


def is_copyable_message_menu(lines: Sequence[OcrLine]) -> bool:
    """只有“消息菜单”里的复制才算数；输入框菜单也有复制，必须排除。"""
    return (
        not is_input_menu(lines)
        and is_message_menu(lines)
        and pick_copy_line(lines) is not None
    )


def is_file_helper_text(text: str) -> bool:
    normalized = normalize_label(text)
    if _FILE_HELPER in normalized:
        return True
    # OCR 偶尔会把标题拆开或漏字。
    return "传输助手" in normalized or (
        "文件传输" in normalized and "助手" in normalized
    )


def pick_helper_chat_line(
    lines: Sequence[OcrLine],
    image_width: int = 0,
) -> OcrLine | None:
    """在左侧会话列表里找「文件传输助手」，取最上面的一行。"""
    matches: list[OcrLine] = []
    for line in lines:
        if not is_file_helper_text(line.text):
            continue
        # 裁到会话栏右侧时，避免把聊天标题栏的文字当成会话项。
        if image_width and line.x > image_width * 0.9:
            continue
        matches.append(line)
    if not matches:
        return None
    return min(matches, key=lambda line: line.y)


_TIME_LABEL = re.compile(
    r"^(?:(?:昨天|前天|星期[一二三四五六日天])\s*)?\d{1,2}[:：]\d{2}$|"
    r"^(?:\d{4}年)?\d{1,2}月\d{1,2}日(?:\s+\d{1,2}[:：]\d{2})?$|"
    r"^(?:昨天|前天|星期[一二三四五六日天])$"
)
_CHAT_NOISE = (
    "以下为新消息",
    "查看更多消息",
    "消息已发出",
    "对方正在输入",
    "撤回了一条消息",
    "以上是打招呼的内容",
)
# Electron 接管特效可能被 OCR 读进来；即使窗口截图没被排除，也不能把它当消息。
_OVERLAY_OCR_MARKERS = (
    "aitakeover",
    "ai正在接管电脑",
    "请勿操作鼠标键盘",
    "准备接管电脑",
    # 兼容旧版本特效文字，避免升级过程中被当成消息。
    "agenttakeover",
    "agent正在接管电脑",
)


def is_overlay_ocr_text(text: str) -> bool:
    normalized = normalize_label(text).lower()
    return any(marker in normalized for marker in _OVERLAY_OCR_MARKERS)


def pick_last_message_line(lines: Sequence[OcrLine]) -> OcrLine | None:
    """取聊天区最下方的一条可见文字，作为右键目标。"""
    candidates: list[OcrLine] = []
    for line in lines:
        text = normalize_label(line.text)
        if len(text) < 2 or _TIME_LABEL.match(text):
            continue
        if any(marker in text for marker in _CHAT_NOISE):
            continue
        if is_overlay_ocr_text(text):
            continue
        candidates.append(line)
    if not candidates:
        return None
    return max(candidates, key=lambda line: line.y + line.height)


def filter_menu_lines(
    lines: Sequence[OcrLine],
    width: int,
    height: int,
) -> list[OcrLine]:
    """去掉菜单圆角/阴影处透出来的聊天文字。"""
    left = width * 0.06
    right = width * 0.98
    top = height * 0.02
    bottom = height * 0.98
    return [
        line
        for line in lines
        if line.x >= left
        and line.x + line.width <= right
        and line.y >= top
        and line.y + line.height <= bottom
    ]


def point_near_rect(
    x: int,
    y: int,
    rect: tuple[int, int, int, int],
    *,
    margin: int = 24,
) -> bool:
    left, top, right, bottom = rect
    return (
        left - margin <= x <= right + margin
        and top - margin <= y <= bottom + margin
    )


def candidate_points(
    rect: tuple[int, int, int, int],
    *,
    attempts: int = 12,
) -> list[tuple[int, int]]:
    """在聊天消息区内从下往上生成右键候选点。

    只在消息区（不含输入框/标题栏）取点；左右两列交替，兼容自己发出
    （右侧）和收到（左侧）的最后一条消息。坐标与 list_windows 的窗口
    bounds 同空间。
    """
    left, top, right, bottom = chat_message_region(rect)
    width = max(1, right - left)
    height = max(1, bottom - top)
    inset = max(24, min(80, int(width * 0.06)))
    xs = [right - inset, left + inset]
    step = max(36, int(height * 0.08))
    y = bottom - max(18, int(height * 0.03))
    points: list[tuple[int, int]] = []
    index = 0
    while y > top and index < max(1, attempts):
        points.append((xs[index % 2], y))
        y -= step
        index += 1
    return points


def parse_windows(payload: str) -> list[WindowInfo]:
    try:
        data = json.loads(payload)
    except (TypeError, json.JSONDecodeError):
        return []
    windows: list[WindowInfo] = []
    for item in data.get("windows") or []:
        if not isinstance(item, dict):
            continue
        bounds = item.get("bounds") or {}
        try:
            rect = (
                int(bounds.get("x", 0)),
                int(bounds.get("y", 0)),
                int(bounds.get("x", 0)) + int(bounds.get("width", 0)),
                int(bounds.get("y", 0)) + int(bounds.get("height", 0)),
            )
            window_id = int(item.get("windowId", 0))
        except (TypeError, ValueError):
            continue
        windows.append(
            WindowInfo(
                window_id=window_id,
                pid=int(item.get("pid") or 0),
                title=str(item.get("title") or ""),
                bundle_id=str(item.get("bundleId") or ""),
                bounds=rect,
                focused=bool(item.get("isFocused")),
                minimized=bool(item.get("minimized")),
                on_screen=bool(item.get("isOnScreen", True)),
                kind=str(item.get("kind") or ""),
            )
        )
    return windows


def is_wechat_process(bundle_id: str) -> bool:
    """list_windows 的 bundleId 在 Windows 上是进程名，兼容带路径/大小写。"""
    name = (bundle_id or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name in _WECHAT_BUNDLES


def select_wechat_window(windows: Sequence[WindowInfo]) -> WindowInfo | None:
    candidates = [
        window
        for window in windows
        if is_wechat_process(window.bundle_id)
        and window.on_screen
        and not window.minimized
        and window.area > 0
    ]
    if not candidates:
        return None
    titled = [
        window
        for window in candidates
        if normalize_label(window.title).lower() in _WECHAT_TITLES
    ]
    pool = titled or candidates
    return max(pool, key=lambda window: window.area)


def select_wechat_app_window(
    windows: Sequence[WindowInfo],
) -> WindowInfo | None:
    """找任意状态的微信窗口（包括最小化到托盘），用于自动恢复。"""
    candidates = [
        window for window in windows if is_wechat_process(window.bundle_id)
    ]
    if not candidates:
        return None
    titled = [
        window
        for window in candidates
        if normalize_label(window.title).lower() in _WECHAT_TITLES
    ]
    pool = titled or candidates

    def rank(window: WindowInfo) -> tuple[bool, int]:
        return (window.on_screen and not window.minimized, window.area)

    return max(pool, key=rank)


def select_file_helper_window(
    windows: Sequence[WindowInfo],
) -> WindowInfo | None:
    """用户把「文件传输助手」开成独立窗口时，优先用它。"""
    candidates = [
        window
        for window in windows
        if is_wechat_process(window.bundle_id)
        and _FILE_HELPER in normalize_label(window.title)
        and window.on_screen
        and not window.minimized
        and window.area > 0
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda window: window.area)


def _pane_insets(rect: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """按窗口尺寸估算：左侧会话栏、右侧留白、顶部标题栏、底部输入框。

    微信 4.x 是自绘 UI，没有可查询的元素；这些比例只用于裁剪 OCR 区域，
    不用于“必须命中”的坐标，失败会自动退回几何候选点。
    """
    left, top, right, bottom = rect
    width = max(1, right - left)
    height = max(1, bottom - top)
    left_inset = min(420, max(160, int(width * 0.28)))
    right_inset = max(6, int(width * 0.015))
    header_inset = min(96, max(54, int(height * 0.06)))
    input_inset = min(320, max(150, int(height * 0.24)))
    return left_inset, right_inset, header_inset, input_inset


def conversation_list_region(rect: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    left, top, right, bottom = rect
    left_inset, _right_inset, header_inset, _input_inset = _pane_insets(rect)
    return (left, top + header_inset, left + left_inset, bottom - 8)


def chat_header_region(rect: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    left, top, right, bottom = rect
    left_inset, right_inset, header_inset, _input_inset = _pane_insets(rect)
    return (
        left + left_inset,
        top + max(12, int((bottom - top) * 0.012)),
        right - right_inset,
        top + header_inset,
    )


def chat_message_region(rect: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    left, top, right, bottom = rect
    left_inset, right_inset, header_inset, input_inset = _pane_insets(rect)
    return (
        left + left_inset,
        top + header_inset,
        right - right_inset,
        bottom - input_inset,
    )


def padded_window_region(
    rect: tuple[int, int, int, int],
    screen: tuple[int, int],
    padding: int = 260,
) -> tuple[int, int, int, int]:
    """窗口四周留一圈，右键菜单/搜索弹层可能在窗口外。"""
    left, top, right, bottom = rect
    width, height = screen
    return (
        max(0, left - padding),
        max(0, top - padding),
        min(width, right + padding),
        min(height, bottom + padding),
    )


def select_popup_window(
    windows: Sequence[WindowInfo],
    main: WindowInfo,
    before_ids: set[int],
    click: tuple[int, int],
) -> WindowInfo | None:
    candidates = []
    for window in windows:
        if window.window_id in before_ids or window.window_id == main.window_id:
            continue
        if not window.on_screen or window.minimized:
            continue
        if not window.bundle_id.lower().startswith(_WECHAT_BUNDLES):
            continue
        if window.area >= main.area * 0.7:
            continue
        left, top, right, bottom = window.bounds
        center_x = (left + right) / 2
        center_y = (top + bottom) / 2
        if abs(center_x - click[0]) > 900 or abs(center_y - click[1]) > 900:
            continue
        candidates.append(window)
    if not candidates:
        return None
    return min(candidates, key=lambda window: window.area)


def parse_cursor(text: str) -> tuple[int, int] | None:
    match = re.search(r"\(\s*(-?\d+)\s*,\s*(-?\d+)\s*\)", text or "")
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2))


def parse_display_size(text: str) -> tuple[int, int] | None:
    try:
        data = json.loads(text)
        width = int(data.get("width") or 0)
        height = int(data.get("height") or 0)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    if width <= 0 or height <= 0:
        return None
    return width, height


def menu_region(
    click: tuple[int, int],
    screen: tuple[int, int],
) -> tuple[int, int, int, int]:
    """右键菜单可能向左上/左下弹出；截图区域要覆盖点击点四周。"""
    x, y = click
    width, height = screen
    return (
        max(0, x - 520),
        max(0, y - 800),
        min(width, x + 620),
        min(height, y + 500),
    )


def map_ocr_point(
    origin: tuple[int, int, int, int],
    image_size: tuple[int, int],
    line: OcrLine,
) -> tuple[int, int]:
    left, top, right, bottom = origin
    image_width = max(1, image_size[0])
    image_height = max(1, image_size[1])
    scale_x = (right - left) / image_width
    scale_y = (bottom - top) / image_height
    return (
        int(left + (line.x + line.width / 2) * scale_x),
        int(top + (line.y + line.height / 2) * scale_y),
    )


# ---------------------------------------------------------------- 内置 skill

# Windows 自带 OCR 的小脚本；只用于校验右键菜单文字，不识别作业内容。
_OCR_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Storage.StorageFile,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language,Windows.Foundation,ContentType=WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($WinRtTask, $ResultType) {
  $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
  $netTask = $asTask.Invoke($null, @($WinRtTask))
  $netTask.Wait(-1) | Out-Null
  $netTask.Result
}
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:DIDI_OCR_PNG)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('zh-Hans-CN'))
if ($null -eq $engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
if ($null -eq $engine) { throw 'OCR engine unavailable' }
$result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$lines = @()
foreach ($line in $result.Lines) {
  $words = @($line.Words)
  $first = $words[0].BoundingRect
  $last = $words[$words.Length - 1].BoundingRect
  $lines += [pscustomobject]@{
    text = (($words | ForEach-Object { $_.Text }) -join '')
    x = [double]$first.X
    y = [double]$first.Y
    w = [double]($last.X + $last.Width - $first.X)
    h = [double]$first.Y + [double]$first.Height
  }
}
$json = [pscustomobject]@{ lines = @($lines) } | ConvertTo-Json -Depth 5 -Compress
[IO.File]::WriteAllText($env:DIDI_OCR_OUT, $json, (New-Object Text.UTF8Encoding($false)))
"""

_OCR_ENCODED = base64.b64encode(_OCR_SCRIPT.encode("utf-16-le")).decode()
_POWERSHELL = r"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"

# skill 的 desktop profile 工具足够完成只读复制。
# open_application 只用于恢复已经最小化的微信；微信是单实例程序，不会因此
# 启动第二个实例。type 只用于在微信搜索框里输入「文件传输助手」。
_SKILL_TOOLS = [
    "list_windows",
    "get_window",
    "activate_window",
    "activate_app",
    "open_application",
    "discover_applications",
    "screenshot",
    "zoom",
    "click",
    "scroll",
    "type",
    "key",
    "write_clipboard",
    "cursor_position",
    "mouse_move",
    "read_clipboard",
    "get_frontmost_app",
    "get_display_size",
    "wait",
]


def _ensure_windows() -> None:
    if sys.platform != "win32":
        raise WechatTextError("只有 Windows 电脑才能读取文件传输助手。")


def _wechat_pids() -> set[int]:
    try:
        import psutil
    except Exception:  # pragma: no cover - 依赖缺失
        return set()
    pids: set[int] = set()
    try:
        for proc in psutil.process_iter(["pid", "name"]):
            name = str(proc.info.get("name") or "").lower()
            if name in _WECHAT_BUNDLES and proc.info.get("pid"):
                pids.add(int(proc.info["pid"]))
    except Exception:
        return set()
    return pids


def _running_wechat_exe() -> str:
    """托盘里的微信没有可见窗口，但进程还在；返回安装目录里的 exe 路径。"""
    try:
        import psutil
    except Exception:  # pragma: no cover - 依赖缺失
        return ""
    try:
        for proc in psutil.process_iter(["name", "exe"]):
            name = str(proc.info.get("name") or "").lower()
            exe = proc.info.get("exe")
            if name in _WECHAT_BUNDLES and exe and Path(str(exe)).is_file():
                return str(exe)
    except Exception:
        return ""
    return ""


def _find_wechat_main_hwnd() -> int | None:
    """枚举微信进程的顶层窗口（含隐藏/托盘窗口），返回主窗口 HWND。"""
    if sys.platform != "win32":
        return None
    pids = _wechat_pids()
    if not pids:
        return None
    try:
        import win32gui
        import win32process
    except Exception:  # pragma: no cover - pywin32 缺失
        logger.debug("pywin32 不可用，无法操作微信窗口", exc_info=True)
        return None

    candidates: list[tuple[bool, int, int, str]] = []

    def collect(hwnd: int, _param: object) -> bool:
        try:
            _thread, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid not in pids:
                return True
            cls = win32gui.GetClassName(hwnd)
            title = win32gui.GetWindowText(hwnd)
            # 微信 4.x 主窗口是 Qt 的 QWindowIcon；不同版本 Qt 前缀会变，
            # 不能只认 Qt51514。标题兜底兼容旧版/自绘窗口。
            is_qt_window = cls.startswith("Qt") and cls.endswith("QWindowIcon")
            if not is_qt_window and not any(
                marker in title for marker in ("微信", "Weixin", "WeChat")
            ):
                return True
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            area = max(0, right - left) * max(0, bottom - top)
            candidates.append((is_qt_window, area, hwnd, title))
        except Exception:
            pass
        return True

    try:
        win32gui.EnumWindows(collect, None)
    except Exception:
        logger.debug("枚举微信窗口失败", exc_info=True)
        return None
    if not candidates:
        return None
    candidates.sort(reverse=True)
    return int(candidates[0][2])


async def find_wechat_executable(skill: _Skill) -> str:
    """找到已安装的微信 exe；用于微信完全没启动时的冷启动。"""
    names = {"weixin.exe", "wechat.exe"}
    try:
        for query in ("微信", "weixin", "wechat"):
            data = await skill.json(
                "discover_applications", {"query": query}
            )
            for app in data.get("applications") or []:
                if not isinstance(app, dict):
                    continue
                for key in ("id", "targetApp"):
                    candidate = str(app.get(key) or "").strip().strip('"')
                    if not candidate:
                        continue
                    path = Path(candidate)
                    if path.name.lower() in names and path.is_file():
                        return str(path)
    except Exception:
        logger.debug("discover_applications 查找微信失败", exc_info=True)

    try:
        import winreg

        keys = (
            (
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\Weixin.exe",
            ),
            (
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\WeChat.exe",
            ),
            (
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\Weixin.exe",
            ),
            (
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\WeChat.exe",
            ),
        )
        for root, subkey in keys:
            try:
                with winreg.OpenKey(root, subkey) as key:
                    value, _type = winreg.QueryValueEx(key, None)
            except OSError:
                continue
            candidate = str(value or "").strip().strip('"')
            path = Path(candidate)
            if path.name.lower() in names and path.is_file():
                return str(path)
    except Exception:
        logger.debug("注册表查找微信失败", exc_info=True)

    roots = [
        os.environ.get("PROGRAMFILES"),
        os.environ.get("PROGRAMFILES(X86)"),
        r"D:\Program Files",
        r"D:\Program Files (x86)",
    ]
    for root in roots:
        if not root:
            continue
        for sub in (
            r"Tencent\Weixin\Weixin.exe",
            r"Tencent\WeChat\WeChat.exe",
        ):
            candidate = Path(root) / sub
            if candidate.is_file():
                return str(candidate)
    return ""


def launch_wechat_cold(
    exe: str,
    *,
    allow_existing_process: bool = False,
) -> bool:
    """启动微信。

    默认只在完全没有微信进程时执行。`allow_existing_process=True` 用于
    “进程还在、但没有任何微信窗口”的残留状态（例如退出微信后残留的
    Weixin.exe）：微信是单实例程序，再次执行 exe 只会唤出已有实例或
    立即退出，不会打开第二个可登录窗口。
    """
    if not exe:
        return False
    if _wechat_pids() and not allow_existing_process:
        return False
    try:
        os.startfile(exe)  # type: ignore[attr-defined]
        logger.info("已启动微信（冷启动）：%s", exe)
        return True
    except OSError:
        logger.exception("启动微信失败：%s", exe)
        return False


def wechat_window_state() -> tuple[int | None, bool]:
    """返回微信主窗口 HWND 以及它当前是否可见。"""
    hwnd = _find_wechat_main_hwnd()
    if hwnd is None:
        return None, False
    try:
        import win32gui

        return hwnd, bool(win32gui.IsWindowVisible(hwnd))
    except Exception:
        return hwnd, False


def restore_wechat_window() -> int | None:
    """兜底：用窗口句柄显示微信主窗口（只操作已有 HWND，绝不执行 exe）。

    优先让微信自己的全局快捷键恢复（见调用方）；这里仅作兜底。
    用 ShowWindowAsync 异步投递，避免同步跨线程等待导致 Qt 窗口卡住；
    不强制 SetForegroundWindow，前台切换交给 skill。
    """
    if sys.platform != "win32":
        return None
    hwnd = _find_wechat_main_hwnd()
    if hwnd is None:
        return None
    try:
        import win32con
        import win32gui
    except Exception:  # pragma: no cover - pywin32 缺失
        return None
    try:
        show_cmd = win32gui.GetWindowPlacement(hwnd)[1]
        if show_cmd == win32con.SW_SHOWMINIMIZED:
            flag = win32con.SW_RESTORE
        elif show_cmd == win32con.SW_SHOWMAXIMIZED:
            flag = win32con.SW_SHOWMAXIMIZED
        else:
            flag = win32con.SW_SHOW
        win32gui.ShowWindowAsync(hwnd, flag)
        logger.info("已异步显示微信已有窗口 hwnd=%s", hwnd)
        return int(hwnd)
    except Exception:
        logger.exception("显示微信窗口失败 hwnd=%s", hwnd)
        return None


def minimize_wechat_window() -> bool:
    """复制完成后把微信最小化；失败不影响读取结果。"""
    if sys.platform != "win32":
        return False
    hwnd = _find_wechat_main_hwnd()
    if hwnd is None:
        return False
    try:
        import win32con
        import win32gui

        win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
        logger.info("已最小化微信窗口 hwnd=%s", hwnd)
        return True
    except Exception:
        logger.debug("最小化微信窗口失败", exc_info=True)
        return False


def _skill_entry(settings: Settings) -> Path:
    override = os.getenv("DIDI_DESKTOP_SKILL_ENTRY", "").strip()
    relative = Path(
        "desktop-skill/node_modules/@zavora-ai/computer-use-mcp/dist/http.js"
    )
    candidates: list[Path] = []
    if override:
        candidates.append(Path(override))
    for vendor in settings.vendor_dirs:
        candidates.append(vendor / relative)
    # 开发机：仓库根目录 vendor/desktop-skill
    candidates.append(Path(__file__).resolve().parents[3] / "vendor" / relative)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise WechatTextError(
        "内置桌面自动化组件缺失。请重新安装滴滴打印，"
        "或在开发机运行 npm run prepare:desktop-skill。"
    )


def resolve_skill_command(settings: Settings) -> tuple[str, Path, dict[str, str]]:
    """返回 (node 可执行文件, HTTP server 入口, 环境变量)。"""
    node = os.getenv("DIDI_DESKTOP_SKILL_NODE", "").strip()
    if not node:
        node = shutil.which("node") or ""
    if not node:
        raise WechatTextError(
            "找不到 Node 运行时，内置桌面组件无法启动。请重新安装滴滴打印。"
        )
    entry = _skill_entry(settings)
    env = dict(os.environ)
    if (
        os.getenv("DIDI_DESKTOP_SKILL_ELECTRON") == "1"
        or "electron" in Path(node).name.lower()
    ):
        env["ELECTRON_RUN_AS_NODE"] = "1"
    return node, entry, env


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _SkillServer:
    """每次用户点击时启动一次内置 MCP skill 的 loopback HTTP server。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.url = ""
        self._process: subprocess.Popen | None = None

    async def __aenter__(self) -> _SkillServer:
        node, entry, env = resolve_skill_command(self.settings)
        port = _free_port()
        env["COMPUTER_USE_HTTP_PORT"] = str(port)
        env["COMPUTER_USE_HTTP_HOST"] = "127.0.0.1"
        env["COMPUTER_USE_PROFILE"] = "desktop"
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            self._process = spawn.popen(
                [node, str(entry)],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=creationflags,
            )
        except OSError as exc:
            raise WechatTextError(f"内置桌面组件启动失败：{exc}") from exc
        await self._wait_until_ready(port)
        self.url = f"http://127.0.0.1:{port}/mcp"
        return self

    async def _wait_until_ready(self, port: int) -> None:
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if self._process is not None and self._process.poll() is not None:
                detail = ""
                if self._process.stderr is not None:
                    detail = self._process.stderr.read().decode("utf-8", "replace")
                raise WechatTextError(
                    "内置桌面组件启动失败。"
                    + (f" {detail[-300:]}" if detail.strip() else "")
                )
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.close()
                await writer.wait_closed()
                return
            except OSError:
                await asyncio.sleep(0.1)
        raise WechatTextError("内置桌面组件启动超时，请重试。")

    async def __aexit__(self, *exc_info: object) -> None:
        process = self._process
        self._process = None
        if process is None or process.poll() is not None:
            return
        if os.name == "nt":
            with contextlib.suppress(Exception):
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    capture_output=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=10,
                )
        with contextlib.suppress(Exception):
            process.kill()


class _Skill:
    def __init__(self, session: ClientSession) -> None:
        self.session = session

    async def call(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        retries: int = 2,
        ignore_errors: bool = False,
    ) -> tuple[str, list[Any]]:
        last_text = ""
        for attempt in range(max(1, retries)):
            result = await self.session.call_tool(name, arguments or {})
            text = _content_text(result.content)
            last_text = text
            if name in _ACTION_TOOLS:
                if "stopped_by_user" in text:
                    raise WechatTextError(
                        "桌面操作已被停止。请重新点一次“获取文件传输助手内容”。"
                    )
                if "paused_by_user" in text:
                    raise WechatTextError(
                        "桌面操作被暂停了。请重新点一次“获取文件传输助手内容”。"
                    )
                if "user_active" in text:
                    if attempt + 1 < retries:
                        await asyncio.sleep(_USER_ACTIVE_RETRY_SECONDS)
                        continue
                    if ignore_errors:
                        return text, result.content
            if result.isError and not ignore_errors:
                raise WechatTextError(
                    f"桌面自动化执行失败（{name}）：{last_text[:200]}"
                )
            return text, result.content
        if ignore_errors:
            return last_text, []
        raise WechatTextError(
            "桌面操作被用户活动打断。请在读取期间不要动鼠标和键盘，然后重试。"
        )

    async def text(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        retries: int = 2,
    ) -> str:
        text, _content = await self.call(name, arguments, retries=retries)
        return text

    async def json(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        retries: int = 2,
    ) -> dict[str, Any]:
        text = await self.text(name, arguments, retries=retries)
        try:
            data = json.loads(text)
        except (TypeError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    async def image(
        self,
        name: str,
        arguments: dict[str, Any],
    ) -> tuple[str, str]:
        _text, content = await self.call(name, arguments)
        for block in content:
            if getattr(block, "type", "") == "image":
                data = getattr(block, "data", "")
                mime = getattr(block, "mimeType", None) or getattr(
                    block, "mime_type", "image/png"
                )
                if data:
                    return str(data), str(mime)
        raise WechatTextError(f"桌面自动化没有返回截图（{name}），请重试。")


def _content_text(content: Sequence[Any]) -> str:
    parts: list[str] = []
    for block in content:
        if getattr(block, "type", "") == "text":
            text = getattr(block, "text", "")
            if text:
                parts.append(str(text))
    return "\n".join(parts)


def _iter_exceptions(exc: BaseException) -> list[BaseException]:
    if isinstance(exc, BaseExceptionGroup):
        leaves: list[BaseException] = []
        for child in exc.exceptions:
            leaves.extend(_iter_exceptions(child))
        return leaves
    return [exc]


def translate_exception_group(group: BaseExceptionGroup) -> WechatTextError | None:
    """MCP 客户端退出时会把业务异常包进 ExceptionGroup。

    之前这种包装会被路由当成未知异常，家人只看到“读取微信内容时出错了”。
    这里把内部的 WechatTextError / 超时/连接失败还原成可直接展示的中文提示。
    """
    leaves = _iter_exceptions(group)
    logger.debug(
        "桌面 skill 异常组：%s",
        [f"{type(item).__name__}: {item}" for item in leaves],
    )
    for leaf in leaves:
        if isinstance(leaf, WechatTextError):
            return leaf
    for leaf in leaves:
        if isinstance(leaf, TimeoutError):
            return WechatTextError(
                "读取微信内容超时了。请确认微信窗口已打开、最后一条是文字后重试。"
            )
    for leaf in leaves:
        if isinstance(leaf, ConnectionError):
            return WechatTextError(
                "内置桌面自动化组件连接失败，请重试；如果反复失败，请重新启动滴滴打印。"
            )
    return None


async def _emit_progress(
    progress: Callable[[str], Awaitable[None]] | None,
    message: str,
) -> None:
    if progress is None:
        return
    try:
        await progress(message)
    except Exception:  # 进度推送失败不能影响读取
        logger.debug("进度推送失败：%s", message, exc_info=True)


_OVERLAY_WINDOW_TITLE = "__didi_capture_overlay__"


def is_overlay_window(window: WindowInfo) -> bool:
    """识别 Electron 的接管特效窗口，避免被当成微信/前台窗口。"""
    title = window.title.strip()
    return title == _OVERLAY_WINDOW_TITLE or title.startswith(
        "__didi_capture_overlay"
    )


def _windows(payload: str) -> list[WindowInfo]:
    return [
        window
        for window in parse_windows(payload)
        if not is_overlay_window(window)
    ]


def _decode_console(raw: bytes) -> str:
    # 中文 Windows 的 PowerShell stderr 是 GBK/系统代码页。
    for encoding in ("utf-8", "gbk", "cp936"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _ocr_png(png_path: Path) -> list[OcrLine]:
    # WinRT GetFileFromPathAsync 只接受绝对路径。
    png_path = png_path.resolve()
    powershell = os.path.expandvars(_POWERSHELL)
    if not Path(powershell).is_file():
        powershell = shutil.which("powershell.exe") or ""
    if not powershell:
        raise WechatTextError(
            "找不到 Windows PowerShell，无法识别微信界面文字。"
        )
    out_path = png_path.with_suffix(".json")
    env = dict(os.environ)
    env["DIDI_OCR_PNG"] = str(png_path)
    env["DIDI_OCR_OUT"] = str(out_path)
    try:
        completed = subprocess.run(
            [
                powershell,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-EncodedCommand",
                _OCR_ENCODED,
            ],
            capture_output=True,
            timeout=20,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise WechatTextError("识别微信界面文字超时，请重试。") from exc
    if completed.returncode != 0 or not out_path.is_file():
        logger.warning(
            "微信界面 OCR 失败 rc=%s stderr=%s",
            completed.returncode,
            _decode_console(completed.stderr)[:500],
        )
        raise WechatTextError(
            "识别微信界面文字失败。请重试；若反复失败，"
            "请确认 Windows 已安装“中文（简体）”OCR 语言包。"
        )
    try:
        payload = json.loads(out_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WechatTextError("识别微信界面文字失败，请重试。") from exc
    return parse_ocr_lines(payload)


def parse_ocr_lines(payload: dict[str, Any]) -> list[OcrLine]:
    """解析 PowerShell OCR 的 JSON；单行结果可能被序列化成对象。"""
    raw = payload.get("lines") or []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    lines: list[OcrLine] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "")
        if not text.strip():
            continue
        y = float(item.get("y") or 0)
        bottom = float(item.get("h") or 0)
        lines.append(
            OcrLine(
                text=text,
                x=float(item.get("x") or 0),
                y=y,
                width=float(item.get("w") or 0),
                height=max(4.0, bottom - y),
            )
        )
    return lines


def _save_image(data: str, path: Path) -> ImageCapture:
    try:
        raw = base64.b64decode(data, validate=False)
    except (ValueError, TypeError) as exc:
        raise WechatTextError("桌面组件返回的截图无法解析，请重试。") from exc
    path.write_bytes(raw)
    try:
        from PIL import Image

        with Image.open(path) as image:
            return ImageCapture(path=path, width=image.width, height=image.height)
    except Exception as exc:
        raise WechatTextError("桌面组件返回的截图无法读取，请重试。") from exc


def _clipboard_sequence() -> int:
    return int(ctypes.windll.user32.GetClipboardSequenceNumber())


_NON_TEXT_MESSAGE = (
    "最后一条不是纯文字（可能是图片、文件、语音或聊天记录）。"
    "请让老师的文字成为“文件传输助手”的最后一条，再试一次。"
)
_NOT_LOGGED_IN_MESSAGE = (
    "电脑微信还没有登录。请让家人用手机微信扫码登录电脑微信，"
    "再点一次“开始读取”。"
)


class WechatDesktopReader:
    """确定性桌面 Agent：调用内置 skill 完成只读复制。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = asyncio.Lock()
        self._trace: WechatTrace | None = None

    def _max_chars(self) -> int:
        return self.settings.wechat.desktop_read.max_text_chars

    def _trace_event(self, name: str, **fields: object) -> None:
        if self._trace is not None:
            self._trace.event(name, **fields)

    async def capture_last_message(
        self,
        progress: Callable[[str], Awaitable[None]] | None = None,
        trace: WechatTrace | None = None,
    ) -> str:
        _ensure_windows()
        config = self.settings.wechat.desktop_read
        if not config.enabled:
            raise WechatTextError(
                "读取文件传输助手已在配置中关闭（wechat.desktop_read.enabled）。"
            )
        self._trace = trace or WechatTrace()
        self._trace_event(
            "capture_start",
            timeout_seconds=config.capture_timeout_seconds,
            use_llm_agent=config.use_llm_agent,
            model=self.settings.agent.model,
        )
        async with self._lock:
            try:
                text = await asyncio.wait_for(
                    self._capture_in_session(progress),
                    timeout=config.capture_timeout_seconds,
                )
            except WechatTextError as exc:
                self._trace_event("capture_error", error=str(exc))
                raise
            except BaseExceptionGroup as group:
                translated = translate_exception_group(group)
                if translated is not None:
                    logger.warning("桌面 skill 异常已还原：%s", translated)
                    raise translated from None
                logger.exception("桌面 skill 异常组无法还原")
                raise WechatTextError(
                    "读取微信内容时出错了，请重试；"
                    "如果反复失败，请重新启动滴滴打印。"
                ) from None
            except TimeoutError as exc:
                raise WechatTextError(
                    "读取微信内容超时了。请确认微信窗口已打开、最后一条是文字后重试。"
                ) from exc
            if len(text) > self._max_chars():
                raise WechatTextError(
                    f"文字太长了（{len(text)} 字，最多 {self._max_chars()} 字）。"
                    "请把作业分成几条转发后分次打印。"
                )
            logger.info("已读取文件传输助手最后一条：%d 字", len(text))
            return text

    async def _capture_in_session(
        self,
        progress: Callable[[str], Awaitable[None]] | None = None,
    ) -> str:
        async with (
            _SkillServer(self.settings) as server,
            streamablehttp_client(server.url) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            available = {tool.name for tool in (await session.list_tools()).tools}
            missing = sorted(set(_SKILL_TOOLS) - available)
            if missing:
                raise WechatTextError(
                    "内置桌面 skill 缺少必要工具："
                    + "、".join(missing)
                    + "。请重新安装滴滴打印。"
                )
            config = self.settings.wechat.desktop_read
            skill = _Skill(session)
            agent_error: Exception | None = None
            if config.use_llm_agent:
                agent_text, agent_error = await self._run_llm_agent(
                    skill, progress
                )
                if agent_text is not None:
                    return agent_text
            try:
                return await self._capture(session, progress)
            except WechatTextError as fallback_exc:
                if agent_error is not None:
                    from app.desktop.wechat_agent import AgentUnavailable

                    if isinstance(agent_error, AgentUnavailable):
                        # 模型不可用（余额/密钥/网络）时优先告诉家人真正原因。
                        raise WechatTextError(str(agent_error)) from None
                    raise WechatTextError(
                        f"自动操作 AI 失败：{agent_error}。"
                        f"本地兜底也失败：{fallback_exc}"
                    ) from None
                raise

    async def _run_llm_agent(
        self,
        skill: _Skill,
        progress: Callable[[str], Awaitable[None]] | None = None,
    ) -> tuple[str | None, Exception | None]:
        """主路径：LLM 自己看屏幕并调用桌面 skill；返回 (文本, 失败原因)。"""
        try:
            from app.desktop.wechat_agent import (
                AgentUnavailable,
                WechatComputerUseAgent,
            )
        except Exception as exc:  # pragma: no cover - 依赖损坏才会发生
            logger.exception("加载 LLM 桌面 Agent 失败")
            return None, exc

        agent = WechatComputerUseAgent(
            self.settings,
            skill,
            progress=progress,
            trace=self._trace,
        )
        if not agent.available:
            logger.info("未配置 LLM 密钥，跳过 Agent，直接使用本地步骤")
            self._trace_event("agent_skipped", reason="no_api_key")
            return None, None
        agent_error: Exception | None = None
        agent_started = time.perf_counter()
        self._trace_event("agent_start", model=self.settings.agent.model)
        try:
            text = await agent.run()
            if text.strip():
                self._trace_event(
                    "agent_done",
                    duration_ms=round(
                        (time.perf_counter() - agent_started) * 1000, 1
                    ),
                    chars=len(text),
                )
                return text, None
            agent_error = AgentUnavailable("AI 没有返回文字")
        except AgentUnavailable as exc:
            logger.warning("LLM 桌面 Agent 不可用，回退本地步骤：%s", exc)
            self._trace_event(
                "agent_unavailable",
                duration_ms=round(
                    (time.perf_counter() - agent_started) * 1000, 1
                ),
                error=str(exc),
            )
            agent_error = exc
        except WechatTextError as exc:
            message = str(exc)
            self._trace_event(
                "agent_text_error",
                duration_ms=round(
                    (time.perf_counter() - agent_started) * 1000, 1
                ),
                error=message,
            )
            # Agent 已经给出明确结论（非文字/未登录/被停止）时不再重复兜底。
            if any(
                marker in message
                for marker in (
                    "已被停止",
                    "被暂停",
                    "最后一条不是纯文字",
                    "电脑微信还没有登录",
                )
            ):
                raise
            logger.warning("LLM 桌面 Agent 失败，回退本地步骤：%s", exc)
            agent_error = exc
        except Exception as exc:
            logger.exception("LLM 桌面 Agent 异常，回退本地步骤")
            self._trace_event(
                "agent_exception",
                duration_ms=round(
                    (time.perf_counter() - agent_started) * 1000, 1
                ),
                error=type(exc).__name__,
            )
            agent_error = exc
        await _emit_progress(progress, "AI 暂时不可用，改用本地步骤…")
        self._trace_event("fallback_start", agent_error=str(agent_error))
        # 关闭 Agent 可能留下的右键菜单/搜索框，给兜底一个干净状态。
        with contextlib.suppress(Exception):
            await skill.call("key", {"text": "escape"}, retries=1, ignore_errors=True)
            await asyncio.sleep(0.2)
            await skill.call("key", {"text": "escape"}, retries=1, ignore_errors=True)
        return None, agent_error

    async def _capture(
        self,
        session: ClientSession,
        progress: Callable[[str], Awaitable[None]] | None = None,
    ) -> str:
        skill = _Skill(session)
        await _emit_progress(progress, "正在查看微信窗口…")
        # 等过 skill 的 user-active guard；用户刚点完按钮，避免第一次操作被拒。
        await asyncio.sleep(_USER_ACTIVE_INITIAL_WAIT)

        cursor = parse_cursor(await skill.text("cursor_position"))
        windows = _windows(await skill.text("list_windows"))
        previous = next((window for window in windows if window.focused), None)

        workdir = Path(tempfile.mkdtemp(prefix="didi-print-wechat-"))
        copied = False
        try:
            self._trace_event("desktop_start")
            ensure_started = time.perf_counter()
            main, restored = await self._ensure_wechat_window(
                skill, windows, progress
            )
            self._trace_event(
                "window_ready",
                duration_ms=round(
                    (time.perf_counter() - ensure_started) * 1000, 1
                ),
                restored=restored,
                window_id=main.window_id,
                bounds=list(main.bounds),
            )
            if restored:
                # 刚恢复/启动的窗口可能还在渲染，等界面稳定再做 OCR。
                await asyncio.sleep(1.2)
            # 登录页随时可能出现（手动退出、换账号），先确认状态再操作窗口。
            await _emit_progress(progress, "正在确认微信登录状态…")
            login_started = time.perf_counter()
            await self._handle_login_screen(skill, main, workdir)
            self._trace_event(
                "login_check",
                duration_ms=round(
                    (time.perf_counter() - login_started) * 1000, 1
                ),
            )
            if restored:
                windows = _windows(await skill.text("list_windows"))
                main = (
                    select_file_helper_window(windows)
                    or select_wechat_window(windows)
                    or main
                )
            focus_started = time.perf_counter()
            main = await self._focus_wechat_window(skill, main)
            self._trace_event(
                "focus_window",
                duration_ms=round(
                    (time.perf_counter() - focus_started) * 1000, 1
                ),
                focused=main.focused,
            )

            screen = parse_display_size(await skill.text("get_display_size")) or (
                max(main.bounds[2], 1920),
                max(main.bounds[3], 1080),
            )

            await _emit_progress(progress, "正在进入「文件传输助手」…")
            reach_started = time.perf_counter()
            main = await self._reach_file_helper(skill, main, workdir, screen)
            self._trace_event(
                "reach_helper_done",
                duration_ms=round(
                    (time.perf_counter() - reach_started) * 1000, 1
                ),
            )
            scroll_started = time.perf_counter()
            await self._scroll_chat_to_bottom(skill, main)
            self._trace_event(
                "scroll_bottom",
                duration_ms=round(
                    (time.perf_counter() - scroll_started) * 1000, 1
                ),
            )
            await _emit_progress(progress, "正在定位最后一条文字…")
            windows = _windows(await skill.text("list_windows"))

            points: list[tuple[int, int]] = []
            ocr_started = time.perf_counter()
            last_point = await self._find_last_message_point(
                skill, main, workdir
            )
            self._trace_event(
                "last_message_locate",
                duration_ms=round(
                    (time.perf_counter() - ocr_started) * 1000, 1
                ),
                found=last_point is not None,
                point=last_point,
            )
            if last_point is not None:
                points.append(last_point)
            for point in candidate_points(main.bounds):
                if point not in points:
                    points.append(point)

            await _emit_progress(progress, "正在右键最后一条消息…")
            self._trace_event("menu_loop_start", points=len(points))
            seen_message_menu = False
            for attempt, (x, y) in enumerate(points, start=1):
                attempt_started = time.perf_counter()
                before_ids = {window.window_id for window in windows}
                await skill.call(
                    "click",
                    {
                        "coordinate": [x, y],
                        "button": "right",
                        "focus_strategy": "best_effort",
                        "target_window_id": main.window_id,
                    },
                )
                await asyncio.sleep(0.5)
                windows = _windows(await skill.text("list_windows"))
                popup = select_popup_window(windows, main, before_ids, (x, y))
                png_path = workdir / f"menu-{attempt}.png"

                if popup is not None:
                    popup_width = max(
                        1, popup.bounds[2] - popup.bounds[0]
                    )
                    data, _mime = await skill.image(
                        "screenshot",
                        {
                            "target_window_id": popup.window_id,
                            "quality": 0,
                            # 按原始宽度截图，避免默认 1024px 缩放影响菜单小字 OCR。
                            "width": min(popup_width, 1600),
                        },
                    )
                    image = _save_image(data, png_path)
                    origin = popup.bounds
                else:
                    region = menu_region((x, y), screen)
                    data, _mime = await skill.image(
                        "zoom",
                        {"region": list(region), "quality": 0},
                    )
                    image = _save_image(data, png_path)
                    origin = region

                menu_lines = await asyncio.to_thread(_ocr_png, png_path)
                lines = filter_menu_lines(menu_lines, image.width, image.height)
                labels = [normalize_label(line.text) for line in lines]
                logger.debug("右键候选点 %s 的菜单 OCR：%s", (x, y), labels)
                copy_line = pick_copy_line(lines)
                is_msg = is_message_menu(lines)
                is_input = is_input_menu(lines)
                self._trace_event(
                    "menu_attempt",
                    attempt=attempt,
                    point=[x, y],
                    lines=len(lines),
                    labels=labels[:30],
                    copy=copy_line is not None,
                    message_menu=is_msg,
                    input_menu=is_input,
                    non_text=looks_non_text(lines),
                    duration_ms=round(
                        (time.perf_counter() - attempt_started) * 1000, 1
                    ),
                )

                if not lines:
                    # 点在空白处时没有菜单，继续试下一个点，不要直接判失败。
                    await self._escape(skill)
                    continue

                # 图片/文件/语音等非文字项先拒绝，绝不点“打开/另存为/播放”。
                if is_msg and looks_non_text(lines):
                    raise WechatTextError(_NON_TEXT_MESSAGE)

                # 必须确认是“消息菜单”，避免把输入框草稿/选中文字的复制当成消息。
                if not is_input and is_msg and copy_line is not None:
                    before_sequence = _clipboard_sequence()
                    click_x, click_y = map_ocr_point(
                        origin, (image.width, image.height), copy_line
                    )
                    await skill.call(
                        "click",
                        {"coordinate": [click_x, click_y], "button": "left"},
                    )
                    wait_started = time.perf_counter()
                    text = await self._wait_clipboard_text(skill, before_sequence)
                    self._trace_event(
                        "copy_click",
                        attempt=attempt,
                        click_point=[click_x, click_y],
                        wait_ms=round(
                            (time.perf_counter() - wait_started) * 1000, 1
                        ),
                        chars=len(text or ""),
                        ok=bool(text and text.strip()),
                    )
                    if text is None:
                        raise WechatTextError(
                            "复制没有成功。请重试；读取过程中请不要动鼠标和键盘。"
                        )
                    if not text.strip():
                        raise WechatTextError(_NON_TEXT_MESSAGE)
                    copied = True
                    await _emit_progress(progress, "已复制文字，正在生成预览…")
                    return text

                await self._escape(skill)
                if is_message_menu(lines):
                    seen_message_menu = True
                    if looks_non_text(lines) or copy_line is None:
                        raise WechatTextError(_NON_TEXT_MESSAGE)
            hint = (
                "最后一条可能不是文字。请让老师的文字成为"
                "“文件传输助手”的最后一条，再试一次。"
                if seen_message_menu
                else "没有找到可以复制的文字消息。请确认老师发的文字是最后一条，"
                "或让家人先在手机微信里转发一条文字作业。"
            )
            raise WechatTextError(hint)
        finally:
            minimized = False
            if copied:
                minimized = minimize_wechat_window()
            target = (
                previous
                if previous is not None
                and not is_wechat_process(previous.bundle_id)
                else None
            )
            if target is None:
                target = next(
                    (
                        window
                        for window in windows
                        if not is_overlay_window(window)
                        and (
                            "滴滴打印" in window.title
                            or "electron" in window.bundle_id.lower()
                        )
                    ),
                    None,
                )
            activated = False
            if target is not None:
                with contextlib.suppress(Exception):
                    await skill.call(
                        "activate_window",
                        {"window_id": target.window_id, "force": True},
                        retries=1,
                    )
                    activated = True
            if cursor is not None:
                with contextlib.suppress(Exception):
                    await skill.call(
                        "mouse_move",
                        {"coordinate": [cursor[0], cursor[1]]},
                        retries=1,
                    )
            self._trace_event(
                "cleanup",
                minimized_wechat=minimized,
                activated_app=activated,
                target_window=target.window_id if target is not None else None,
            )
            shutil.rmtree(workdir, ignore_errors=True)

    async def _ensure_wechat_window(
        self,
        skill: _Skill,
        windows: Sequence[WindowInfo],
        progress: Callable[[str], Awaitable[None]] | None = None,
    ) -> tuple[WindowInfo, bool]:
        """优先用已打开的窗口；最小化/托盘隐藏时自动恢复，没启动时自动启动。"""
        helper = select_file_helper_window(windows)
        main = select_wechat_window(windows)
        if helper is not None:
            return helper, False
        if main is not None:
            return main, False

        # 关键：进程存在 ≠ 微信在托盘。退出微信后可能残留一个无窗口的
        # Weixin.exe；只有真正枚举到微信主窗口 HWND 才按“托盘/最小化”处理。
        pids = _wechat_pids()
        hwnd, visible = wechat_window_state() if pids else (None, False)
        app_window = select_wechat_app_window(windows)
        self._trace_event(
            "window_lookup",
            visible_wechat_windows=len(
                [w for w in windows if is_wechat_process(w.bundle_id)]
            ),
            wechat_pids=len(pids),
            main_hwnd=hwnd,
            hwnd_visible=visible if hwnd is not None else None,
            minimized_app_window=app_window is not None,
        )

        if hwnd is not None or app_window is not None:
            # 微信确实有窗口（最小化/托盘隐藏）：只恢复已有窗口，绝不执行 exe。
            await _emit_progress(
                progress, "微信已在托盘运行，正在唤出已有窗口…"
            )
            main: WindowInfo | None = None
            method = ""
            if hwnd is not None and not visible:
                # 优先让微信自己的快捷键恢复，避免强制 ShowWindow 卡住 Qt UI。
                with contextlib.suppress(Exception):
                    await skill.call(
                        "key",
                        {"text": "ctrl+alt+w"},
                        retries=1,
                        ignore_errors=True,
                    )
                method = "hotkey"
                await asyncio.sleep(1.2)
                windows = _windows(await skill.text("list_windows"))
                main = select_file_helper_window(
                    windows
                ) or select_wechat_window(windows)
                self._trace_event(
                    "tray_hotkey", restored=main is not None
                )
            if main is None:
                hwnd = restore_wechat_window()
                self._trace_event(
                    "tray_restore", hwnd=hwnd, pids=len(pids)
                )
                method = "show_window"
                await asyncio.sleep(0.8)
                for _attempt in range(4):
                    windows = _windows(await skill.text("list_windows"))
                    main = select_file_helper_window(
                        windows
                    ) or select_wechat_window(windows)
                    if main is not None:
                        break
                    await asyncio.sleep(0.4)
            if main is None and app_window is not None:
                # pywin32 没找到句柄时，交给 skill 再试一次应用级恢复。
                await skill.call(
                    "open_application",
                    {"bundle_id": app_window.bundle_id},
                    retries=1,
                    ignore_errors=True,
                )
                main = await self._wait_for_wechat_window(
                    skill, time.monotonic() + 5.0
                )
                method = "open_application"
            if main is not None:
                logger.info("已唤出微信托盘窗口（%s）", method)
                await asyncio.sleep(1.0)
                self._trace_event(
                    "window_restored",
                    method=method,
                    window_id=main.window_id,
                )
                return main, True
            self._trace_event("window_restore_failed", pids=len(pids))
            raise WechatTextError(
                "微信窗口在系统托盘里，但没能自动唤出。"
                "请点一下系统托盘里的微信图标，再点一次“开始读取”。"
                "不要重新打开微信，否则会出现第二个登录窗口。"
            )

        if pids:
            # 有微信进程但没有任何窗口：可能是刚启动还在加载，也可能是
            # 退出微信后残留的僵尸进程。先短暂等待，等不到就重新启动微信。
            await _emit_progress(
                progress, "检测到微信后台进程但没有窗口，正在确认状态…"
            )
            main = await self._wait_for_wechat_window(
                skill, time.monotonic() + 2.0
            )
            if main is not None:
                self._trace_event(
                    "window_restored",
                    method="startup_wait",
                    window_id=main.window_id,
                )
                return main, True
            self._trace_event("windowless_process", pids=len(pids))
            await _emit_progress(progress, "微信没有可用窗口，正在启动微信…")
        else:
            await _emit_progress(progress, "微信没有运行，正在启动微信…")

        # 微信是单实例程序：即使残留了无窗口进程，再次执行 exe 也只会
        # 唤出已有实例或立即退出，不会出现第二个可登录窗口。
        exe = _running_wechat_exe() or await find_wechat_executable(skill)
        self._trace_event("cold_start", exe=exe, existing_processes=len(pids))
        launched = False
        if exe:
            launched = launch_wechat_cold(
                exe, allow_existing_process=bool(pids)
            )
            self._trace_event("cold_launch", exe=exe, launched=launched)
            if launched:
                main = await self._wait_for_wechat_window(
                    skill, time.monotonic() + 15.0
                )
                if main is not None:
                    await asyncio.sleep(1.0)
                    self._trace_event(
                        "window_restored",
                        method="cold_launch",
                        window_id=main.window_id,
                    )
                    return main, True

        app_window = select_wechat_app_window(windows)
        candidates: list[str] = []
        if app_window is not None:
            candidates.append(app_window.bundle_id)
        candidates.extend([exe, "Weixin.exe", "WeChat.exe"])
        unique: list[str] = []
        for bundle in candidates:
            if bundle and bundle not in unique:
                unique.append(bundle)

        self._trace_event("cold_start_fallback", candidates=unique)
        deadline = time.monotonic() + _WINDOW_WAIT_SECONDS
        for bundle in unique:
            text, _content = await skill.call(
                "open_application",
                {"bundle_id": bundle},
                retries=1,
                ignore_errors=True,
            )
            logger.info("尝试恢复/启动微信 %s：%s", bundle, text[:200])
            main = await self._wait_for_wechat_window(skill, deadline)
            if main is not None:
                logger.info(
                    "微信窗口已就绪：id=%s bounds=%s（%s）",
                    main.window_id,
                    main.bounds,
                    "自动恢复/启动" if app_window is not None else "自动启动",
                )
                self._trace_event(
                    "window_restored",
                    method="open_application",
                    bundle=bundle,
                    window_id=main.window_id,
                )
                return main, True
            if time.monotonic() >= deadline:
                break

        if pids:
            raise WechatTextError(
                "检测到微信后台进程但没有窗口，自动启动微信后窗口仍未出现。"
                "请让家人手动打开电脑微信（如果仍然没有窗口，先在任务管理器"
                "结束 Weixin.exe）后再点一次“开始读取”。"
            )
        if launched:
            raise WechatTextError(
                "微信已经启动，但窗口没有出现；可能仍在加载或需要在手机上"
                "扫码登录。请确认微信登录后再点一次“开始读取”。"
            )
        raise WechatTextError(
            "没有找到微信，已自动尝试启动但没有等到窗口。"
            "请确认电脑已安装微信并已登录，然后再试一次。"
        )

    async def _wait_for_wechat_window(
        self, skill: _Skill, deadline: float
    ) -> WindowInfo | None:
        wake_tried = False
        while time.monotonic() < deadline:
            windows = _windows(await skill.text("list_windows"))
            main = select_file_helper_window(windows) or select_wechat_window(
                windows
            )
            if main is not None:
                return main
            if not wake_tried:
                # 冷启动后微信可能按用户设置直接收进托盘：有 HWND 就发一次
                # 微信自己的恢复快捷键，再继续等可见窗口。
                hwnd, visible = wechat_window_state()
                if hwnd is not None and not visible:
                    wake_tried = True
                    with contextlib.suppress(Exception):
                        await skill.call(
                            "key",
                            {"text": "ctrl+alt+w"},
                            retries=1,
                            ignore_errors=True,
                        )
            await asyncio.sleep(0.5)
        return None

    async def _focus_wechat_window(
        self, skill: _Skill, main: WindowInfo
    ) -> WindowInfo:
        deadline = time.monotonic() + 7.0
        attempt = 0
        last = main
        while time.monotonic() < deadline:
            windows = _windows(await skill.text("list_windows"))
            current = next(
                (window for window in windows if window.window_id == main.window_id),
                None,
            )
            if current is not None:
                last = current
            if last.on_screen and last.focused:
                return last
            if attempt == 0:
                await skill.call(
                    "activate_window",
                    {"window_id": main.window_id, "force": True},
                    retries=2,
                    ignore_errors=True,
                )
            elif attempt == 1:
                # activate_window 偶尔只把窗口提到前台不聚焦；再试一次应用级激活。
                await skill.call(
                    "activate_app",
                    {"bundle_id": main.bundle_id, "force": True},
                    retries=1,
                    ignore_errors=True,
                )
            elif attempt == 2:
                # 对目标窗口发一个无害的 Escape，skill 会在按键前强制聚焦该窗口。
                await skill.call(
                    "key",
                    {"text": "escape", "target_window_id": main.window_id},
                    retries=1,
                    ignore_errors=True,
                )
            else:
                await skill.call(
                    "activate_window",
                    {"window_id": main.window_id, "force": True},
                    retries=1,
                    ignore_errors=True,
                )
            attempt += 1
            await asyncio.sleep(0.45)
        self._trace_event(
            "focus_failed",
            attempts=attempt,
            on_screen=last.on_screen,
            focused=last.focused,
        )
        if not last.on_screen:
            raise WechatTextError(
                "微信窗口还在最小化状态，自动恢复失败。"
                "请手动点开电脑微信的窗口后再试一次。"
            )
        raise WechatTextError(
            "无法自动把微信窗口切到前台。请先手动点一下微信窗口，再点一次“开始读取”。"
        )

    async def _handle_login_screen(
        self, skill: _Skill, main: WindowInfo, workdir: Path
    ) -> None:
        """微信可能停在登录页：能自动进入就进入，要扫码就说明原因。"""
        try:
            window_width = max(1, main.bounds[2] - main.bounds[0])
            data, _mime = await skill.image(
                "screenshot",
                {
                    "target_window_id": main.window_id,
                    "quality": 0,
                    # 按原尺寸截图，登录按钮文字更清晰。
                    "width": min(window_width, 1600),
                },
            )
            image = _save_image(data, workdir / "wechat-window.png")
            lines = await asyncio.to_thread(_ocr_png, image.path)
        except Exception:
            logger.debug("登录状态检查跳过（OCR/截图不可用）", exc_info=True)
            return
        center_hits = [
            normalize_label(line.text)
            for line in lines
            if 0.15 * image.width
            <= line.x + line.width / 2
            <= 0.85 * image.width
            and 0.15 * image.height
            <= line.y + line.height / 2
            <= 0.9 * image.height
        ]
        if any(
            marker in text
            for text in center_hits
            for marker in _LOGIN_BLOCK_MARKERS
        ):
            raise WechatTextError(_NOT_LOGGED_IN_MESSAGE)
        button = next(
            (
                line
                for line in lines
                if normalize_label(line.text).startswith(_LOGIN_BUTTON)
                and len(normalize_label(line.text)) <= 8
                and 0.3 * image.width <= line.x <= 0.7 * image.width
                and 0.3 * image.height <= line.y <= 0.85 * image.height
            ),
            None,
        )
        if button is not None:
            x, y = map_ocr_point(
                main.bounds, (image.width, image.height), button
            )
            logger.info("微信已登录，自动点击“进入微信”")
            await skill.call(
                "click",
                {
                    "coordinate": [x, y],
                    "button": "left",
                    "target_window_id": main.window_id,
                },
                retries=2,
                ignore_errors=True,
            )
            await asyncio.sleep(1.8)

    async def _ocr_zoom(
        self,
        skill: _Skill,
        workdir: Path,
        name: str,
        region: tuple[int, int, int, int],
    ) -> tuple[list[OcrLine], ImageCapture]:
        data, _mime = await skill.image(
            "zoom", {"region": list(region), "quality": 0}
        )
        image = _save_image(data, workdir / name)
        return await asyncio.to_thread(_ocr_png, image.path), image

    async def _ocr_window(
        self,
        skill: _Skill,
        main: WindowInfo,
        workdir: Path,
        name: str,
        screen: tuple[int, int],
    ) -> tuple[list[tuple[OcrLine, int, int]], ImageCapture]:
        """整窗 OCR（含四周菜单/弹层），并把每行映射到屏幕坐标。"""
        region = padded_window_region(main.bounds, screen)
        lines, image = await self._ocr_zoom(skill, workdir, name, region)
        mapped = [
            (
                line,
                *map_ocr_point(region, (image.width, image.height), line),
            )
            for line in lines
        ]
        return mapped, image

    @staticmethod
    def _has_helper_header(
        mapped: Sequence[tuple[OcrLine, int, int]],
        main: WindowInfo,
    ) -> bool:
        left, top, _right, _bottom = main.bounds
        for line, cx, cy in mapped:
            if not is_file_helper_text(line.text):
                continue
            # 聊天标题在右侧标题栏；左侧会话列表同名项不算。
            if cy <= top + 145 and cx >= left + 300:
                return True
        return False

    @staticmethod
    def _helper_candidates(
        mapped: Sequence[tuple[OcrLine, int, int]],
        main: WindowInfo,
        extra_right: int,
    ) -> list[tuple[int, int]]:
        left, top, _right, bottom = main.bounds
        left_inset, _ri, header_inset, _ii = _pane_insets(main.bounds)
        candidates: list[tuple[int, int]] = []
        for line, cx, cy in mapped:
            if not is_file_helper_text(line.text):
                continue
            if not (left <= cx <= left + left_inset + extra_right):
                continue
            # 跳过顶部搜索框/标题；只点会话列表或搜索结果。
            if not (top + header_inset <= cy <= bottom):
                continue
            candidates.append((cy, cx))
        return sorted(candidates, key=lambda item: item[0])

    async def _wait_helper_header(
        self,
        skill: _Skill,
        main: WindowInfo,
        workdir: Path,
        screen: tuple[int, int],
        timeout: float = 2.5,
    ) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                mapped, _image = await self._ocr_window(
                    skill, main, workdir, "window-header.png", screen
                )
            except WechatTextError:
                await asyncio.sleep(0.3)
                continue
            if self._has_helper_header(mapped, main):
                return True
            await asyncio.sleep(0.3)
        return False

    async def _reach_file_helper(
        self,
        skill: _Skill,
        main: WindowInfo,
        workdir: Path,
        screen: tuple[int, int],
    ) -> WindowInfo:
        """自动进入「文件传输助手」会话；不发送、不输入到聊天框。"""
        ocr_error: WechatTextError | None = None
        try:
            mapped, _image = await self._ocr_window(
                skill, main, workdir, "window.png", screen
            )
        except WechatTextError as exc:
            mapped = []
            ocr_error = exc
        header = self._has_helper_header(mapped, main)
        candidates = self._helper_candidates(mapped, main, extra_right=120)
        logger.info(
            "整窗 OCR：%d 行；当前会话是文件传输助手=%s；列表候选=%d",
            len(mapped),
            header,
            len(candidates),
        )
        self._trace_event(
            "helper_ocr",
            lines=len(mapped),
            header=header,
            candidates=len(candidates),
            ocr_error=str(ocr_error) if ocr_error else "",
        )
        if header:
            logger.info("微信当前已在「文件传输助手」")
            self._trace_event("helper_opened", method="already_open")
            return main

        if candidates:
            cy, cx = candidates[0]
            await skill.call(
                "click",
                {
                    "coordinate": [cx, cy],
                    "button": "left",
                    "target_window_id": main.window_id,
                },
            )
            if await self._wait_helper_header(skill, main, workdir, screen):
                logger.info("已从会话列表打开「文件传输助手」")
                self._trace_event("helper_opened", method="conversation_list")
                return main
        else:
            logger.info("左侧会话列表没有找到「文件传输助手」")
            self._trace_event("helper_list_missing")

        # 会话列表没有（被滚动/搜索过滤掉）时用 Ctrl+F 搜索。
        # 只点击搜索出来的会话项，绝不按 Enter，避免把内容发进聊天框。
        logger.info("改用 Ctrl+F 搜索「文件传输助手」")
        self._trace_event("helper_search")
        await skill.call(
            "key",
            {"text": "ctrl+f", "target_window_id": main.window_id},
            retries=2,
        )
        await asyncio.sleep(0.4)
        # 微信 4.x 对合成 Unicode 输入不稳定；用剪贴板粘贴搜索词更可靠。
        # 即使焦点落在聊天框，也只是留下未发送的草稿，不会按 Enter。
        await skill.call(
            "write_clipboard", {"text": _FILE_HELPER}, retries=2
        )
        await skill.call(
            "key",
            {"text": "ctrl+v", "target_window_id": main.window_id},
            retries=2,
        )
        await asyncio.sleep(1.0)
        try:
            mapped, _image = await self._ocr_window(
                skill, main, workdir, "search-results.png", screen
            )
        except WechatTextError as exc:
            mapped = []
            ocr_error = exc
        if self._has_helper_header(mapped, main):
            logger.info("微信当前已在「文件传输助手」")
            self._trace_event("helper_opened", method="search_already_open")
            return main
        candidates = self._helper_candidates(mapped, main, extra_right=260)
        logger.info("搜索结果候选：%d 个", len(candidates))
        self._trace_event(
            "helper_search_results",
            lines=len(mapped),
            candidates=len(candidates),
        )
        if candidates:
            cy, cx = candidates[0]
            await skill.call(
                "click",
                {
                    "coordinate": [cx, cy],
                    "button": "left",
                    "target_window_id": main.window_id,
                },
            )
            if await self._wait_helper_header(skill, main, workdir, screen):
                logger.info("已通过搜索打开「文件传输助手」")
                self._trace_event("helper_opened", method="search_click")
                return main

        if any(
            marker in normalize_label(line.text)
            for line, _cx, _cy in mapped
            for marker in _LOGIN_BLOCK_MARKERS
        ):
            raise WechatTextError(_NOT_LOGGED_IN_MESSAGE)
        self._trace_event("helper_failed", lines=len(mapped))
        if ocr_error is not None:
            raise ocr_error
        raise WechatTextError(
            "没能自动打开「文件传输助手」。请确认电脑微信已登录，"
            "在微信里打开这个聊天后再点一次“开始读取”。"
        )

    async def _scroll_chat_to_bottom(
        self, skill: _Skill, main: WindowInfo
    ) -> None:
        """滚到聊天底部，确保“最后一条”确实是最新消息。"""
        region = chat_message_region(main.bounds)
        if region[2] <= region[0] or region[3] <= region[1]:
            return
        x = (region[0] + region[2]) // 2
        y = (region[1] + region[3]) // 2
        for _ in range(6):
            await skill.call(
                "scroll",
                {
                    "coordinate": [x, y],
                    "direction": "down",
                    "amount": 6,
                    "target_window_id": main.window_id,
                },
                retries=1,
                ignore_errors=True,
            )
            await asyncio.sleep(0.15)

    async def _find_last_message_point(
        self, skill: _Skill, main: WindowInfo, workdir: Path
    ) -> tuple[int, int] | None:
        region = chat_message_region(main.bounds)
        if region[2] <= region[0] or region[3] <= region[1]:
            return None
        try:
            lines, image = await self._ocr_zoom(
                skill, workdir, "chat-area.png", region
            )
        except WechatTextError:
            return None
        target = pick_last_message_line(lines)
        if target is None:
            logger.info("聊天区 OCR 没找到文字，改用几何候选点")
            return None
        point = map_ocr_point(region, (image.width, image.height), target)
        logger.info(
            "OCR 定位到最后一条文字：%s（点击 %s）",
            normalize_label(target.text)[:40],
            point,
        )
        return point

    async def _escape(self, skill: _Skill) -> None:
        with contextlib.suppress(Exception):
            await skill.call("key", {"text": "escape"}, retries=1)
        await asyncio.sleep(0.12)

    async def _wait_clipboard_text(
        self,
        skill: _Skill,
        before_sequence: int,
        timeout: float = 3.0,
    ) -> str | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if _clipboard_sequence() != before_sequence:
                try:
                    return await skill.text("read_clipboard", retries=1)
                except WechatTextError:
                    # 图片/文件复制后剪贴板里没有 CF_UNICODETEXT。
                    return ""
            await asyncio.sleep(0.05)
        return None
