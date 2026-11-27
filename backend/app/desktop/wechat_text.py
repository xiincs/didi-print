"""桌面 Agent：通过内置 computer-use-mcp skill 读取微信最后一条纯文本。

需求约束（FR-1.13 / 5.1.8）：

- 只在用户点击按钮时执行一次；不持续监听、不读数据库、不注入进程；
- 桌面动作（找窗口、截图、右键、点击、读剪贴板、恢复鼠标/前台）全部交给
  随安装包内置的 `computer-use-mcp` skill（MCP 工具），本模块只做步骤编排；
- 不启动新的微信实例：找不到已打开的微信窗口时提示家人手动打开；
- 只点击右键菜单里的“复制”，菜单出现“打开/另存为/播放/转文字”等非文字项
  时立即停止；本地 OCR 只用于校验菜单文字，不识别作业内容；
- 复制前记录剪贴板序列号，复制后等序列号变化，只读取本次结果；
- 结束后恢复鼠标位置和原前台窗口。

注意：这个 Agent 是确定性的（不调用 LLM），因此断网、没有 DeepSeek 额度时
按钮仍可用；这与“打印关键路径不依赖 LLM”的设计一致。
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
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from app.config import Settings
from app.utils import spawn

logger = logging.getLogger(__name__)

_WECHAT_BUNDLES = ("weixin.exe", "wechat.exe")
_COPY_LABELS = {"复制", "複製"}
_MESSAGE_MARKERS = ("转发", "收藏", "多选", "引用", "提醒", "删除")
_INPUT_MARKERS = ("粘贴", "全选", "剪切")
_NON_TEXT_MARKERS = ("打开", "另存为", "保存", "播放", "转文字", "下载")
_ACTION_TOOLS = {"click", "activate_window", "key", "mouse_move"}
_USER_ACTIVE_RETRY_SECONDS = 4.5
# 用户刚点完按钮，skill 的 user-active guard 默认 4 秒；先等过这个窗口。
_USER_ACTIVE_INITIAL_WAIT = 4.2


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
    attempts: int = 10,
) -> list[tuple[int, int]]:
    """从聊天区底部向上生成右键候选点（坐标与 skill 的窗口 bounds 同空间）。"""
    left, top, right, bottom = rect
    height = max(1, bottom - top)
    # skill 的坐标空间是物理像素；距离右边缘 80px，避开滚动条和气泡留白。
    x = right - 80
    y = bottom - 60
    step = 90
    min_y = top + max(80, int(height * 0.30))
    points: list[tuple[int, int]] = []
    for _ in range(max(1, attempts)):
        if y <= min_y:
            break
        points.append((x, y))
        y -= step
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


def select_wechat_window(windows: Sequence[WindowInfo]) -> WindowInfo | None:
    candidates = [
        window
        for window in windows
        if window.bundle_id.lower().startswith(_WECHAT_BUNDLES)
        and window.on_screen
        and not window.minimized
        and window.area > 0
    ]
    if not candidates:
        return None
    titled = [
        window
        for window in candidates
        if normalize_label(window.title).lower() in {"微信", "weixin", "wechat"}
    ]
    pool = titled or candidates
    return max(pool, key=lambda window: window.area)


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
    x, y = click
    width, height = screen
    return (
        max(0, x - 160),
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
$json = [pscustomobject]@{ lines = $lines } | ConvertTo-Json -Depth 5 -Compress
[IO.File]::WriteAllText($env:DIDI_OCR_OUT, $json, (New-Object Text.UTF8Encoding($false)))
"""

_OCR_ENCODED = base64.b64encode(_OCR_SCRIPT.encode("utf-16-le")).decode()
_POWERSHELL = r"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"

# skill 的 desktop profile 工具足够完成只读复制；不暴露 type/key 之外的
# 输入工具，也不暴露 open_application（不能启动第二个微信）。
_SKILL_TOOLS = [
    "list_windows",
    "get_window",
    "activate_window",
    "screenshot",
    "zoom",
    "click",
    "key",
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
                if "user_active" in text and attempt + 1 < retries:
                    await asyncio.sleep(_USER_ACTIVE_RETRY_SECONDS)
                    continue
            if result.isError:
                raise WechatTextError(
                    f"桌面自动化执行失败（{name}）：{last_text[:200]}"
                )
            return text, result.content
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


def _windows(payload: str) -> list[WindowInfo]:
    return parse_windows(payload)


def _ocr_png(png_path: Path) -> list[OcrLine]:
    powershell = os.path.expandvars(_POWERSHELL)
    if not Path(powershell).is_file():
        powershell = shutil.which("powershell.exe") or ""
    if not powershell:
        raise WechatTextError(
            "找不到 Windows PowerShell，无法校验微信右键菜单。"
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
        raise WechatTextError("校验微信右键菜单超时，请重试。") from exc
    if completed.returncode != 0 or not out_path.is_file():
        logger.warning(
            "微信菜单 OCR 失败 rc=%s stderr=%s",
            completed.returncode,
            completed.stderr.decode("utf-8", "replace")[:500],
        )
        raise WechatTextError(
            "校验微信右键菜单失败。请重试；若反复失败，"
            "请确认 Windows 已安装“中文（简体）”OCR 语言包。"
        )
    try:
        payload = json.loads(out_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WechatTextError("校验微信右键菜单失败，请重试。") from exc
    lines: list[OcrLine] = []
    for item in payload.get("lines") or []:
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
_NO_WINDOW_MESSAGE = (
    "请先手动打开电脑微信的「文件传输助手」窗口（不要最小化到托盘），"
    "再点一次“获取文件传输助手内容”。"
)


class WechatDesktopReader:
    """确定性桌面 Agent：调用内置 skill 完成只读复制。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = asyncio.Lock()

    def _max_chars(self) -> int:
        return self.settings.wechat.desktop_read.max_text_chars

    async def capture_last_message(self) -> str:
        _ensure_windows()
        config = self.settings.wechat.desktop_read
        if not config.enabled:
            raise WechatTextError(
                "读取文件传输助手已在配置中关闭（wechat.desktop_read.enabled）。"
            )
        async with self._lock:
            try:
                async with (
                    _SkillServer(self.settings) as server,
                    streamablehttp_client(server.url) as (read, write, _),
                    ClientSession(read, write) as session,
                ):
                    await session.initialize()
                    available = {
                        tool.name for tool in (await session.list_tools()).tools
                    }
                    missing = sorted(set(_SKILL_TOOLS) - available)
                    if missing:
                        raise WechatTextError(
                            "内置桌面 skill 缺少必要工具："
                            + "、".join(missing)
                            + "。请重新安装滴滴打印。"
                        )
                    text = await asyncio.wait_for(
                        self._capture(session),
                        timeout=config.capture_timeout_seconds,
                    )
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

    async def _capture(self, session: ClientSession) -> str:
        skill = _Skill(session)
        # 等过 skill 的 user-active guard；用户刚点完按钮，避免第一次操作被拒。
        await asyncio.sleep(_USER_ACTIVE_INITIAL_WAIT)

        cursor = parse_cursor(await skill.text("cursor_position"))
        windows = _windows(await skill.text("list_windows"))
        previous = next((window for window in windows if window.focused), None)
        main = select_wechat_window(windows)
        if main is None:
            raise WechatTextError(_NO_WINDOW_MESSAGE)

        activation = await skill.json(
            "activate_window", {"window_id": main.window_id}
        )
        if activation.get("activated") is False:
            raise WechatTextError(
                "无法激活微信窗口。请先手动点一下微信窗口，再重试。"
            )
        await asyncio.sleep(0.45)
        windows = _windows(await skill.text("list_windows"))
        main = next(
            (window for window in windows if window.window_id == main.window_id),
            None,
        )
        if main is None or not main.on_screen:
            raise WechatTextError(_NO_WINDOW_MESSAGE)
        if not main.focused:
            # 有些版本第一次激活只把窗口提到前台，需要再点一次。
            await skill.call("activate_window", {"window_id": main.window_id})
            await asyncio.sleep(0.35)
            windows = _windows(await skill.text("list_windows"))
            main = next(
                (window for window in windows if window.window_id == main.window_id),
                None,
            )
            if main is None or not main.focused:
                raise WechatTextError(
                    "无法把微信窗口切到前台。请先手动点一下微信窗口，再重试。"
                )

        screen = parse_display_size(await skill.text("get_display_size")) or (
            max(main.bounds[2], 1920) + 800,
            max(main.bounds[3], 1080) + 800,
        )

        workdir = Path(tempfile.mkdtemp(prefix="didi-print-wechat-"))
        try:
            for attempt, (x, y) in enumerate(candidate_points(main.bounds), start=1):
                before_ids = {window.window_id for window in windows}
                await skill.call(
                    "click",
                    {
                        "coordinate": [x, y],
                        "button": "right",
                        "focus_strategy": "best_effort",
                    },
                )
                await asyncio.sleep(0.35)
                windows = _windows(await skill.text("list_windows"))
                popup = select_popup_window(windows, main, before_ids, (x, y))
                png_path = workdir / f"menu-{attempt}.png"

                if popup is not None:
                    data, _mime = await skill.image(
                        "screenshot",
                        {"target_window_id": popup.window_id, "quality": 0},
                    )
                    image = _save_image(data, png_path)
                    origin = popup.bounds
                    lines = filter_menu_lines(
                        _ocr_png(png_path), image.width, image.height
                    )
                else:
                    region = menu_region((x, y), screen)
                    data, _mime = await skill.image(
                        "zoom",
                        {"region": list(region), "quality": 0},
                    )
                    image = _save_image(data, png_path)
                    origin = region
                    lines = filter_menu_lines(
                        _ocr_png(png_path), image.width, image.height
                    )

                if not lines:
                    await self._escape(skill)
                    raise WechatTextError(
                        "校验微信右键菜单失败，请重试；若反复失败，"
                        "请确认 Windows 已安装“中文（简体）”OCR 语言包。"
                    )

                copy_line = pick_copy_line(lines)
                # 必须确认是“消息菜单”，避免把输入框草稿/选中文字的复制当成消息。
                if copy_line is not None and is_message_menu(lines):
                    before_sequence = _clipboard_sequence()
                    click_x, click_y = map_ocr_point(
                        origin, (image.width, image.height), copy_line
                    )
                    await skill.call(
                        "click",
                        {"coordinate": [click_x, click_y], "button": "left"},
                    )
                    text = await self._wait_clipboard_text(skill, before_sequence)
                    if text is None:
                        raise WechatTextError(
                            "复制没有成功。请重试；读取过程中请不要动鼠标和键盘。"
                        )
                    if not text.strip():
                        raise WechatTextError(_NON_TEXT_MESSAGE)
                    return text

                await self._escape(skill)
                if copy_line is None and (
                    looks_non_text(lines) or is_message_menu(lines)
                ):
                    raise WechatTextError(_NON_TEXT_MESSAGE)
            raise WechatTextError(
                "没有找到可以复制的文字消息。请打开“文件传输助手”，"
                "确认老师的文字是最后一条后再试一次。"
            )
        finally:
            if cursor is not None:
                with contextlib.suppress(Exception):
                    await skill.call(
                        "mouse_move",
                        {"coordinate": [cursor[0], cursor[1]]},
                        retries=1,
                    )
            if previous is not None:
                with contextlib.suppress(Exception):
                    await skill.call(
                        "activate_window",
                        {"window_id": previous.window_id},
                        retries=1,
                    )
            shutil.rmtree(workdir, ignore_errors=True)

    async def _escape(self, skill: _Skill) -> None:
        with contextlib.suppress(Exception):
            await skill.call("key", {"text": "escape"}, retries=1)
        await asyncio.sleep(0.12)

    async def _wait_clipboard_text(
        self,
        skill: _Skill,
        before_sequence: int,
        timeout: float = 2.5,
    ) -> str | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if _clipboard_sequence() != before_sequence:
                text = await skill.text("read_clipboard", retries=1)
                return text
            await asyncio.sleep(0.05)
        return None
