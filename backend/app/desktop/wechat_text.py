"""桌面自动化：读取电脑微信“文件传输助手”的最后一条纯文本。

实现约束（对应需求 FR-1.13 / 5.1.8）：

- 只在用户主动点击按钮时执行一次，不持续监听、不读数据库、不注入进程；
- 只做只读动作：激活微信 → 右键最后一条消息 → 点“复制” → 读剪贴板；
- 微信 4.x 使用自绘 UI，UIA 树里没有消息和菜单元素，因此先用屏幕像素
  定位聊天区，再用 Windows 自带 OCR 校验右键菜单里确实有“复制”，
  确认后才点击；绝不盲点“打开/另存为”；
- 从窗口底部向上逐点尝试，命中最后一条消息即停止；菜单显示“打开/
  另存为/播放/转文字”等非文字项时立即停止，不继续向上找旧消息；
- 复制前记录剪贴板序列号，复制后等序列号变化，只读取本次结果；
- 结束后恢复鼠标位置和原前台窗口。
"""

from __future__ import annotations

import base64
import contextlib
import ctypes
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from app.config import Settings

logger = logging.getLogger(__name__)

if sys.platform == "win32":  # pragma: no cover - 仅 Windows 有 pywin32
    import win32api
    import win32clipboard
    import win32con
    import win32gui
    import win32process
    from PIL import ImageGrab


class WechatTextError(RuntimeError):
    """读取失败，消息可直接展示给家人。"""


# ---------------------------------------------------------------- 纯函数部分


@dataclass(frozen=True)
class OcrLine:
    """Windows OCR 识别出的一行菜单文字（坐标为菜单截图内像素）。"""

    text: str
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class MenuInfo:
    hwnd: int
    rect: tuple[int, int, int, int]


@dataclass(frozen=True)
class WechatWindow:
    hwnd: int
    pid: int
    visible: bool
    minimized: bool
    area: int
    title: str


_COPY_LABELS = {"复制", "複製"}
_MESSAGE_MARKERS = ("转发", "收藏", "多选", "引用", "提醒", "删除")
_INPUT_MARKERS = ("粘贴", "全选", "剪切")
_NON_TEXT_MARKERS = ("打开", "另存为", "保存", "播放", "转文字", "下载")


def normalize_label(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def pick_copy_line(lines: Sequence[OcrLine]) -> OcrLine | None:
    """在菜单 OCR 结果里找“复制”项；按从上到下顺序取第一个。"""
    for line in sorted(lines, key=lambda item: item.y):
        label = normalize_label(line.text)
        if label in _COPY_LABELS:
            return line
        # 某些 OCR/缩放会把快捷键一起识别出来，如“复制(C)”。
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


def point_near_rect(
    x: int,
    y: int,
    rect: tuple[int, int, int, int],
    *,
    margin: int = 24,
) -> bool:
    """右键菜单通常出现在光标处；用来排除上一次残留的菜单窗口。"""
    left, top, right, bottom = rect
    return (
        left - margin <= x <= right + margin
        and top - margin <= y <= bottom + margin
    )


def filter_menu_lines(
    lines: Sequence[OcrLine],
    rect: tuple[int, int, int, int],
) -> list[OcrLine]:
    """去掉菜单圆角/阴影处透出来的聊天文字，只保留菜单内部文字。

    Qt 自绘菜单的 GetWindowRect 含一圈透明/阴影边；OCR 可能把后面的聊天
    内容也读出来。若作业正文里恰好有“复制”，不过滤就可能误点聊天区。
    """
    width = max(1, rect[2] - rect[0])
    height = max(1, rect[3] - rect[1])
    left = width * 0.10
    right = width * 0.95
    top = height * 0.03
    bottom = height * 0.97
    return [
        line
        for line in lines
        if line.x >= left
        and line.x + line.width <= right
        and line.y >= top
        and line.y + line.height <= bottom
    ]


def candidate_points(
    rect: tuple[int, int, int, int],
    *,
    scale: float = 1.0,
    attempts: int = 10,
) -> list[tuple[int, int]]:
    """从聊天区底部向上生成右键候选点。

    自己发出的消息（转发到文件传输助手的文字一定是自己发的）靠右显示，
    所以 x 固定在右侧；家人短消息也不会落在气泡外。
    """
    left, top, right, bottom = rect
    height = max(1, bottom - top)
    x = right - max(24, int(round(38 * scale)))
    y = bottom - max(16, int(round(30 * scale)))
    step = max(30, int(round(55 * scale)))
    min_y = top + max(80, int(round(height * 0.30)))
    points: list[tuple[int, int]] = []
    for _ in range(max(1, attempts)):
        if y <= min_y:
            break
        points.append((x, y))
        y -= step
    return points


# ---------------------------------------------------------------- 自动化部分

# Windows 自带 OCR 的小脚本；通过环境变量传路径，避免命令行转义问题。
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
_WINDOW_CLASS_PREFIX = re.compile(r"^Qt\d+QWindowIcon$")
_WECHAT_PROCESS_NAMES = {"weixin.exe", "wechat.exe"}
_MENU_CLASSES = ("ToolSaveBits", "#32768", "QMenu")
_POWERSHELL = r"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"

_dpi_ready = False


def _ensure_windows() -> None:
    if sys.platform != "win32":
        raise WechatTextError("只有 Windows 电脑才能读取文件传输助手。")


def _ensure_dpi_awareness() -> None:
    """GetWindowRect/截图使用物理像素；微信 4.x 常见 150%/200% 缩放。"""
    global _dpi_ready
    if _dpi_ready:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        with contextlib.suppress(Exception):
            ctypes.windll.user32.SetProcessDPIAware()
    _dpi_ready = True


def _dpi_scale(hwnd: int) -> float:
    try:
        dpi = int(ctypes.windll.user32.GetDpiForWindow(hwnd))
        return max(1.0, dpi / 96.0)
    except Exception:
        return 1.0


def _process_name(pid: int) -> str:
    try:
        import psutil

        return psutil.Process(pid).name().lower()
    except Exception:
        return ""


def _wechat_windows() -> list[WechatWindow]:
    candidates: list[WechatWindow] = []

    def callback(hwnd: int, _lparam: object) -> bool:
        try:
            cls = win32gui.GetClassName(hwnd)
            if not (
                cls == "WeChatMainWndForPC"
                or _WINDOW_CLASS_PREFIX.match(cls)
            ):
                return True
            _thread, pid = win32process.GetWindowThreadProcessId(hwnd)
            if _process_name(pid) not in _WECHAT_PROCESS_NAMES:
                return True
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            area = max(0, right - left) * max(0, bottom - top)
            candidates.append(
                WechatWindow(
                    hwnd=hwnd,
                    pid=pid,
                    visible=bool(win32gui.IsWindowVisible(hwnd)),
                    minimized=bool(win32gui.IsIconic(hwnd)),
                    area=area,
                    title=win32gui.GetWindowText(hwnd) or "",
                )
            )
        except Exception:
            return True
        return True

    win32gui.EnumWindows(callback, None)
    return candidates


def _best_window(candidates: Sequence[WechatWindow]) -> WechatWindow | None:
    if not candidates:
        return None
    # 主窗口标题是“微信/Weixin”；优先它，避免误选独立聊天/图片窗口。
    titled = [
        item
        for item in candidates
        if normalize_label(item.title).lower() in {"微信", "weixin", "wechat"}
    ]
    pool = titled or list(candidates)
    normal = [
        item
        for item in pool
        if item.visible and not item.minimized and item.area > 0
    ]
    minimized = [item for item in pool if item.visible and item.minimized]
    hidden = [item for item in pool if not item.visible and item.area > 0]
    selected = normal or minimized or hidden
    if not selected:
        return None
    return max(selected, key=lambda item: item.area)


def _show_existing_window(candidate: WechatWindow) -> WechatWindow:
    """微信常驻托盘时只恢复已有窗口，绝不启动第二个微信实例。"""
    try:
        win32gui.ShowWindow(candidate.hwnd, win32con.SW_SHOW)
        win32gui.ShowWindow(candidate.hwnd, win32con.SW_RESTORE)
        win32gui.SetWindowPos(
            candidate.hwnd,
            win32con.HWND_TOP,
            0,
            0,
            0,
            0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW,
        )
    except Exception:
        logger.debug("显示微信窗口失败", exc_info=True)
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        if win32gui.IsWindow(candidate.hwnd) and win32gui.IsWindowVisible(
            candidate.hwnd
        ):
            return WechatWindow(
                hwnd=candidate.hwnd,
                pid=candidate.pid,
                visible=True,
                minimized=bool(win32gui.IsIconic(candidate.hwnd)),
                area=candidate.area,
                title=candidate.title,
            )
        time.sleep(0.1)
    raise WechatTextError(
        "微信窗口在托盘里。请先手动打开微信窗口（点任务栏或托盘图标），"
        "再点一次“获取文件传输助手内容”。"
    )


def _locate_wechat() -> WechatWindow:
    candidates = _wechat_windows()
    if not candidates:
        raise WechatTextError(
            "没有找到电脑微信。请先打开并登录微信，"
            "再把老师发的文字转发到“文件传输助手”。"
        )
    best = _best_window(candidates)
    if best is None:
        raise WechatTextError(
            "没有找到电脑微信窗口。请先打开并登录微信，再试一次。"
        )
    if not best.visible:
        best = _show_existing_window(best)
    return best


def _force_foreground(hwnd: int) -> None:
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    foreground = win32gui.GetForegroundWindow()
    current = win32api.GetCurrentThreadId()
    threads: set[int] = set()
    for window in (foreground, hwnd):
        thread_id, _pid = win32process.GetWindowThreadProcessId(window)
        if thread_id and thread_id != current:
            threads.add(thread_id)
    for thread_id in threads:
        ctypes.windll.user32.AttachThreadInput(thread_id, current, True)
    try:
        win32gui.BringWindowToTop(hwnd)
        win32gui.SetForegroundWindow(hwnd)
    finally:
        for thread_id in threads:
            ctypes.windll.user32.AttachThreadInput(thread_id, current, False)


def _activate(hwnd: int) -> None:
    for _ in range(2):
        _force_foreground(hwnd)
        time.sleep(0.25)
        if win32gui.GetForegroundWindow() == hwnd:
            return
    raise WechatTextError(
        "无法切换到微信窗口。请先手动点一下微信，再点一次“获取文件传输助手内容”。"
    )


def _popup_windows(pid: int, main_hwnd: int) -> list[MenuInfo]:
    popups: list[MenuInfo] = []

    def callback(hwnd: int, _lparam: object) -> bool:
        if hwnd == main_hwnd or not win32gui.IsWindowVisible(hwnd):
            return True
        _thread, window_pid = win32process.GetWindowThreadProcessId(hwnd)
        if window_pid != pid:
            return True
        cls = win32gui.GetClassName(hwnd)
        if not any(marker in cls for marker in _MENU_CLASSES):
            return True
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        if right - left < 40 or bottom - top < 40:
            return True
        popups.append(MenuInfo(hwnd=hwnd, rect=(left, top, right, bottom)))
        return True

    win32gui.EnumWindows(callback, None)
    return popups


def _wait_for_menu(
    pid: int,
    main_hwnd: int,
    before: set[int],
    *,
    timeout: float = 1.0,
) -> MenuInfo | None:
    deadline = time.monotonic() + timeout
    fallback: MenuInfo | None = None
    while time.monotonic() < deadline:
        popups = _popup_windows(pid, main_hwnd)
        fresh = [item for item in popups if item.hwnd not in before]
        if fresh:
            time.sleep(0.12)  # 等菜单完成淡入再截图
            return fresh[0]
        if popups and fallback is None:
            fallback = popups[0]
        time.sleep(0.04)
    return fallback


def _right_click(x: int, y: int) -> None:
    win32api.SetCursorPos((x, y))
    time.sleep(0.03)
    win32api.mouse_event(win32con.MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
    time.sleep(0.02)
    win32api.mouse_event(win32con.MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)


def _left_click(x: int, y: int) -> None:
    win32api.SetCursorPos((x, y))
    time.sleep(0.03)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.02)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def _press_escape() -> None:
    win32api.keybd_event(win32con.VK_ESCAPE, 0, 0, 0)
    win32api.keybd_event(win32con.VK_ESCAPE, 0, win32con.KEYEVENTF_KEYUP, 0)


def _clipboard_sequence() -> int:
    return int(ctypes.windll.user32.GetClipboardSequenceNumber())


def _read_clipboard_text() -> str | None:
    for _ in range(10):
        try:
            win32clipboard.OpenClipboard()
            try:
                if not win32clipboard.IsClipboardFormatAvailable(
                    win32con.CF_UNICODETEXT
                ):
                    return None
                return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT) or ""
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            time.sleep(0.05)
    raise WechatTextError(
        "剪贴板正被其他程序占用，读取失败。请关闭其他复制工具后再试一次。"
    )


def _wait_clipboard_text(before_sequence: int, timeout: float = 2.0) -> str | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _clipboard_sequence() != before_sequence:
            return _read_clipboard_text()
        time.sleep(0.04)
    return None


def _ocr_png(png_path: Path) -> list[OcrLine]:
    powershell = os.path.expandvars(_POWERSHELL)
    if not Path(powershell).is_file():
        powershell = shutil.which("powershell.exe") or ""
    if not powershell:
        raise WechatTextError(
            "找不到 Windows PowerShell，无法识别微信右键菜单。"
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
        raise WechatTextError("识别微信右键菜单超时，请重试。") from exc
    if completed.returncode != 0 or not out_path.is_file():
        logger.warning(
            "微信菜单 OCR 失败 rc=%s stderr=%s",
            completed.returncode,
            completed.stderr.decode("utf-8", "replace")[:500],
        )
        raise WechatTextError(
            "识别微信右键菜单失败。请重试；若反复失败，"
            "请确认 Windows 已安装“中文（简体）”OCR 语言包。"
        )
    try:
        payload = json.loads(out_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WechatTextError("识别微信右键菜单失败，请重试。") from exc
    lines: list[OcrLine] = []
    for item in payload.get("lines") or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "")
        if not text.strip():
            continue
        lines.append(
            OcrLine(
                text=text,
                x=float(item.get("x") or 0),
                y=float(item.get("y") or 0),
                width=float(item.get("w") or 0),
                height=max(4.0, float(item.get("h") or 0) - float(item.get("y") or 0)),
            )
        )
    return lines


def _capture_rect(
    rect: tuple[int, int, int, int],
    png_path: Path,
) -> None:
    left, top, right, bottom = rect
    virtual_left = win32api.GetSystemMetrics(win32con.SM_XVIRTUALSCREEN)
    virtual_top = win32api.GetSystemMetrics(win32con.SM_YVIRTUALSCREEN)
    virtual_width = win32api.GetSystemMetrics(win32con.SM_CXVIRTUALSCREEN)
    virtual_height = win32api.GetSystemMetrics(win32con.SM_CYVIRTUALSCREEN)
    max_right = virtual_left + virtual_width
    max_bottom = virtual_top + virtual_height
    left = max(virtual_left, min(left, max_right - 1))
    top = max(virtual_top, min(top, max_bottom - 1))
    right = max(left + 1, min(right, max_right))
    bottom = max(top + 1, min(bottom, max_bottom))
    ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True).save(png_path)


class WechatDesktopReader:
    """读取电脑微信最后一条消息；实例方法可被测试替换。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = threading.Lock()

    def _max_chars(self) -> int:
        return self.settings.wechat.desktop_read.max_text_chars

    def capture_last_message(self) -> str:
        _ensure_windows()
        config = self.settings.wechat.desktop_read
        if not config.enabled:
            raise WechatTextError(
                "读取文件传输助手已在配置中关闭（wechat.desktop_read.enabled）。"
            )
        with self._lock:
            return self._capture_locked()

    def _capture_locked(self) -> str:
        _ensure_dpi_awareness()
        # 先记住触发前的窗口和鼠标；微信在托盘时启动它可能改变前台窗口。
        previous_foreground = win32gui.GetForegroundWindow()
        previous_cursor = win32api.GetCursorPos()
        window = _locate_wechat()
        workdir = Path(tempfile.mkdtemp(prefix="didi-print-wechat-"))
        try:
            _activate(window.hwnd)
            rect = win32gui.GetWindowRect(window.hwnd)
            scale = _dpi_scale(window.hwnd)
            points = candidate_points(rect, scale=scale)
            logger.info(
                "开始读取文件传输助手：窗口 %s，候选点 %d 个",
                rect,
                len(points),
            )
            for attempt, (x, y) in enumerate(points, start=1):
                before = {item.hwnd for item in _popup_windows(window.pid, window.hwnd)}
                _right_click(x, y)
                menu = _wait_for_menu(window.pid, window.hwnd, before)
                if menu is None or not point_near_rect(x, y, menu.rect):
                    _press_escape()
                    time.sleep(0.1)
                    continue

                png_path = workdir / f"menu-{attempt}.png"
                try:
                    _capture_rect(menu.rect, png_path)
                    lines = filter_menu_lines(_ocr_png(png_path), menu.rect)
                except WechatTextError:
                    _press_escape()
                    raise
                if not lines:
                    _press_escape()
                    raise WechatTextError(
                        "识别微信右键菜单失败，请重试；若反复失败，"
                        "请确认 Windows 已安装“中文（简体）”OCR 语言包。"
                    )

                copy_line = pick_copy_line(lines)
                # 必须确认是“消息菜单”（转发/收藏/多选/引用/删除），
                # 避免把输入框草稿或选中文字的“复制”当成消息内容。
                if copy_line is not None and is_message_menu(lines):
                    center_x = int(
                        menu.rect[0] + copy_line.x + copy_line.width / 2
                    )
                    center_y = int(
                        menu.rect[1] + copy_line.y + copy_line.height / 2
                    )
                    before_sequence = _clipboard_sequence()
                    _left_click(center_x, center_y)
                    text = _wait_clipboard_text(before_sequence)
                    if text is None:
                        raise WechatTextError(
                            "复制没有成功。请重试；读取过程中请不要动鼠标和键盘。"
                        )
                    if not text.strip():
                        raise WechatTextError(self._non_text_message())
                    if len(text) > self._max_chars():
                        raise WechatTextError(
                            f"文字太长了（{len(text)} 字，最多 "
                            f"{self._max_chars()} 字）。请把作业分成几条转发后分次打印。"
                        )
                    logger.info(
                        "已读取文件传输助手最后一条：%d 字（第 %d 次尝试）",
                        len(text),
                        attempt,
                    )
                    return text

                _press_escape()
                time.sleep(0.12)
                if copy_line is None and (
                    looks_non_text(lines) or is_message_menu(lines)
                ):
                    raise WechatTextError(self._non_text_message())

            raise WechatTextError(
                "没有找到可以复制的文字消息。请打开“文件传输助手”，"
                "确认老师的文字是最后一条后再试一次。"
            )
        finally:
            try:
                win32api.SetCursorPos(previous_cursor)
            except Exception:
                logger.debug("恢复鼠标位置失败", exc_info=True)
            if previous_foreground and win32gui.IsWindow(previous_foreground):
                try:
                    win32gui.SetForegroundWindow(previous_foreground)
                except Exception:
                    logger.debug("恢复前台窗口失败", exc_info=True)
            shutil.rmtree(workdir, ignore_errors=True)

    @staticmethod
    def _non_text_message() -> str:
        return (
            "最后一条不是纯文字（可能是图片、文件、语音或聊天记录）。"
            "请让老师的文字成为“文件传输助手”的最后一条，再试一次。"
        )
