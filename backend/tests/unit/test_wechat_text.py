from __future__ import annotations

import base64
import json
from typing import Any

import pytest

from app.content.wechat_text import WechatTextBuildError, build_wechat_text_document
from app.desktop import wechat_text as wechat_module
from app.desktop.wechat_text import (
    OcrLine,
    WechatDesktopReader,
    WechatTextError,
    WindowInfo,
    candidate_points,
    chat_header_region,
    chat_message_region,
    conversation_list_region,
    filter_menu_lines,
    find_wechat_executable,
    is_copyable_message_menu,
    is_input_menu,
    is_message_menu,
    is_wechat_process,
    launch_wechat_cold,
    looks_non_text,
    map_ocr_point,
    menu_region,
    normalize_label,
    parse_cursor,
    parse_display_size,
    parse_ocr_lines,
    parse_windows,
    pick_copy_line,
    pick_helper_chat_line,
    pick_last_message_line,
    point_near_rect,
    select_file_helper_window,
    select_popup_window,
    select_wechat_app_window,
    select_wechat_window,
    translate_exception_group,
)


def line(text: str, *, y: float = 0, x: float = 0) -> OcrLine:
    return OcrLine(text=text, x=x, y=y, width=40, height=20)


def window(
    window_id: int,
    *,
    title: str = "微信",
    bundle: str = "Weixin.exe",
    bounds: tuple[int, int, int, int] = (0, 0, 1000, 800),
    focused: bool = False,
    minimized: bool = False,
    on_screen: bool = True,
    kind: str = "main",
) -> WindowInfo:
    return WindowInfo(
        window_id=window_id,
        pid=10,
        title=title,
        bundle_id=bundle,
        bounds=bounds,
        focused=focused,
        minimized=minimized,
        on_screen=on_screen,
        kind=kind,
    )


def test_build_keeps_original_paragraphs() -> None:
    document = build_wechat_text_document(
        "一、口算\n1 + 1 = 2\n\n二、读一读\n\n\n  你好  "
    )
    assert document.title == "作业"
    assert [block.text for block in document.blocks] == [
        "一、口算\n1 + 1 = 2",
        "二、读一读",
        "你好",
    ]
    assert all(block.type.value == "paragraph" for block in document.blocks)


def test_build_normalizes_line_endings() -> None:
    document = build_wechat_text_document("第一行\r\n第二行\r\n\r\n第二段")
    assert document.blocks[0].text == "第一行\n第二行"


@pytest.mark.parametrize("text", ["", "   ", "\r\n\r\n"])
def test_build_rejects_empty(text: str) -> None:
    with pytest.raises(WechatTextBuildError):
        build_wechat_text_document(text)


def test_build_rejects_too_long() -> None:
    with pytest.raises(WechatTextBuildError, match="太长"):
        build_wechat_text_document("字" * 21, max_chars=20)


def test_build_caps_block_count_without_losing_text() -> None:
    text = "\n\n".join(f"第 {index} 段" for index in range(300))
    document = build_wechat_text_document(text)
    assert len(document.blocks) <= 110
    assert "\n\n".join(block.text for block in document.blocks) == text


def test_pick_copy_line_uses_topmost_copy_item() -> None:
    lines = [line("放大阅读", y=60), line("复制", y=10), line("转发...", y=100)]
    assert pick_copy_line(lines) is not None
    assert pick_copy_line(lines).text == "复制"


def test_menu_classification_for_text_image_and_input() -> None:
    text_menu = [line("复制"), line("转发..."), line("收藏"), line("删除")]
    assert is_message_menu(text_menu)
    assert not is_input_menu(text_menu)
    assert not looks_non_text(text_menu)

    file_menu = [line("打开"), line("另存为..."), line("转发...")]
    assert looks_non_text(file_menu)
    assert is_message_menu(file_menu)

    input_menu = [line("粘贴"), line("全选")]
    assert is_input_menu(input_menu)
    assert not is_message_menu(input_menu)


def test_input_menu_copy_requires_message_markers() -> None:
    # 输入框草稿也可能有“复制”，但没有转发/收藏等消息项，不能当成作业。
    input_menu = [line("复制"), line("粘贴"), line("全选")]
    assert pick_copy_line(input_menu) is not None
    assert not is_message_menu(input_menu)


def test_candidate_points_cover_chat_area_bottom_up() -> None:
    rect = (100, 200, 1100, 1000)
    region = chat_message_region(rect)
    points = candidate_points(rect)
    assert points
    assert len({x for x, _ in points}) == 2  # 左右两列，兼容收发两侧
    ys = [y for _, y in points]
    assert ys == sorted(ys, reverse=True)
    assert all(region[1] < y < region[3] for _, y in points)
    assert all(region[0] < x < region[2] for x, _ in points)
    # 不会把右键落在底部输入框或标题栏
    assert all(y < rect[3] - 150 for _, y in points)
    assert all(y > rect[1] + 54 for _, y in points)


def test_chat_regions_stay_inside_window() -> None:
    rect = (558, 170, 2322, 1452)
    for region in (
        conversation_list_region(rect),
        chat_header_region(rect),
        chat_message_region(rect),
    ):
        assert rect[0] <= region[0] < region[2] <= rect[2]
        assert rect[1] <= region[1] < region[3] <= rect[3]


def test_wechat_process_and_window_recovery_selection() -> None:
    assert is_wechat_process("Weixin.exe")
    assert is_wechat_process(r"D:\Program Files\Tencent\Weixin\Weixin.exe")
    assert not is_wechat_process("electron.exe")

    visible = window(1, focused=True)
    minimized = window(2, on_screen=False, minimized=True)
    assert select_wechat_window([minimized]) is None
    assert select_wechat_app_window([minimized]).window_id == 2
    # 可见窗口优先于最小化窗口
    assert select_wechat_app_window([minimized, visible]).window_id == 1

    helper = window(3, title="文件传输助手")
    assert select_file_helper_window([visible, helper]).window_id == 3
    hidden_helper = window(
        4, title="文件传输助手", on_screen=False, minimized=True
    )
    assert select_file_helper_window([hidden_helper]) is None


def test_pick_helper_chat_line_and_last_message_line() -> None:
    helper_lines = [
        line("张三", y=10),
        line("文件传输助手", y=80),
        line("文件传输助手", y=160),
        line("文件传输助手", x=960, y=5),  # 右侧聊天标题，不是会话项
    ]
    picked = pick_helper_chat_line(helper_lines, image_width=1000)
    assert picked is not None
    assert picked.y == 80

    chat_lines = [
        line("12:30", y=20),
        line("以下为新消息", y=60),
        line("今天的作业：口算一页", y=120),
        line("明天带水彩笔", y=200),
    ]
    last = pick_last_message_line(chat_lines)
    assert last is not None
    assert last.text == "明天带水彩笔"
    assert pick_last_message_line([line("12:30", y=20)]) is None
    # 接管特效即使被 OCR 读到，也不能当成最后一条消息。
    assert pick_last_message_line(
        [
            line("今天的作业：口算一页", y=120),
            line("AGENT TAKEOVER · 请勿操作鼠标键盘", y=300),
        ]
    ).text == "今天的作业：口算一页"


def test_copy_menu_requires_message_items_and_no_input_markers() -> None:
    message_menu = [line("复制"), line("转发..."), line("收藏")]
    assert is_copyable_message_menu(message_menu)
    input_menu = [line("复制"), line("粘贴"), line("全选")]
    assert not is_copyable_message_menu(input_menu)
    bare_copy = [line("复制")]
    assert not is_copyable_message_menu(bare_copy)


def test_translate_exception_group_recovers_user_message() -> None:
    inner = ExceptionGroup("inner", [WechatTextError("最后一条不是纯文字。")])
    outer = ExceptionGroup("outer", [inner])
    translated = translate_exception_group(outer)
    assert isinstance(translated, WechatTextError)
    assert "不是纯文字" in str(translated)

    timeout_group = ExceptionGroup("cleanup", [TimeoutError()])
    timeout = translate_exception_group(timeout_group)
    assert isinstance(timeout, WechatTextError)
    assert "超时" in str(timeout)

    assert translate_exception_group(ExceptionGroup("x", [ValueError()])) is None


def test_normalize_label_removes_spaces() -> None:
    assert normalize_label(" 复 制(C) ") == "复制(C)"


def test_point_near_rect_rejects_stale_menu() -> None:
    assert point_near_rect(500, 500, (450, 450, 700, 700))
    assert point_near_rect(430, 430, (450, 450, 700, 700))
    assert not point_near_rect(100, 100, (450, 450, 700, 700))


def test_filter_menu_lines_drops_chat_bleed_through_shadow() -> None:
    chat_bleed = line("复制", x=0, y=60)  # 菜单阴影后透出的聊天文字
    menu_copy = line("复制", x=122, y=77)
    kept = filter_menu_lines([chat_bleed, menu_copy], 420, 800)
    assert kept == [menu_copy]


def test_parse_windows_selects_weixin_main_window() -> None:
    payload = json.dumps(
        {
            "windows": [
                {
                    "windowId": 1,
                    "pid": 10,
                    "title": "微信",
                    "bundleId": "Weixin.exe",
                    "bounds": {"x": 0, "y": 0, "width": 1000, "height": 800},
                    "isFocused": False,
                    "minimized": False,
                    "isOnScreen": True,
                    "kind": "main",
                },
                {
                    "windowId": 2,
                    "pid": 20,
                    "title": "滴滴打印",
                    "bundleId": "electron.exe",
                    "bounds": {"x": 0, "y": 0, "width": 1440, "height": 900},
                    "isFocused": True,
                    "minimized": False,
                    "isOnScreen": True,
                    "kind": "main",
                },
            ]
        }
    )
    windows = parse_windows(payload)
    assert len(windows) == 2
    main = select_wechat_window(windows)
    assert main is not None
    assert main.window_id == 1
    assert main.area == 800_000


def test_select_wechat_requires_visible_window() -> None:
    hidden = window(1, on_screen=False)
    minimized = window(2, minimized=True)
    assert select_wechat_window([hidden, minimized]) is None


def test_windows_filters_capture_overlay() -> None:
    payload = json.dumps(
        {
            "windows": [
                {
                    "windowId": 9,
                    "pid": 20,
                    "title": "__didi_capture_overlay__",
                    "bundleId": "electron.exe",
                    "bounds": {"x": 0, "y": 0, "width": 1920, "height": 1080},
                    "isFocused": True,
                    "minimized": False,
                    "isOnScreen": True,
                    "kind": "main",
                },
                {
                    "windowId": 1,
                    "pid": 10,
                    "title": "微信",
                    "bundleId": "Weixin.exe",
                    "bounds": {"x": 0, "y": 0, "width": 1000, "height": 800},
                    "isFocused": False,
                    "minimized": False,
                    "isOnScreen": True,
                    "kind": "main",
                },
            ]
        }
    )
    windows = wechat_module._windows(payload)
    assert [item.window_id for item in windows] == [1]
    assert wechat_module.is_overlay_window(
        window(9, title="__didi_capture_overlay__", bundle="electron.exe")
    )


def test_select_popup_near_click() -> None:
    main = window(1, focused=True)
    popup = window(
        3,
        title="",
        bounds=(200, 200, 500, 700),
        kind="other",
    )
    selected = select_popup_window(
        [main, popup], main, before_ids={1}, click=(300, 300)
    )
    assert selected is not None
    assert selected.window_id == 3
    far = window(4, title="", bounds=(2000, 2000, 2200, 2400), kind="other")
    assert select_popup_window([main, far], main, {1}, (300, 300)) is None


def test_parse_cursor_and_display_size() -> None:
    assert parse_cursor("(1819, 1070)") == (1819, 1070)
    assert parse_cursor("no cursor") is None
    assert parse_display_size('{"width": 2880, "height": 1620}') == (2880, 1620)
    assert parse_display_size("bad") is None


def test_parse_ocr_lines_accepts_single_object_and_list() -> None:
    # PowerShell ConvertTo-Json 可能把只有一行的数组写成单个对象。
    single = parse_ocr_lines(
        {"lines": {"text": "文件传输助手", "x": 10, "y": 20, "w": 80, "h": 36}}
    )
    assert len(single) == 1
    assert single[0].text == "文件传输助手"
    assert single[0].height == 16

    multiple = parse_ocr_lines(
        {
            "lines": [
                {"text": "复制", "x": 0, "y": 0, "w": 40, "h": 20},
                {"text": "转发", "x": 0, "y": 30, "w": 40, "h": 50},
            ]
        }
    )
    assert [line.text for line in multiple] == ["复制", "转发"]
    assert multiple[1].height == 20
    assert parse_ocr_lines({"lines": []}) == []
    assert parse_ocr_lines({"lines": "bad"}) == []


def test_menu_region_and_ocr_mapping() -> None:
    region = menu_region((2000, 1000), (2880, 1620))
    # 菜单可能向左弹出，左侧要留足宽度
    assert region == (1480, 200, 2620, 1500)
    point = map_ocr_point(
        (2206, 780, 2626, 1576),
        (420, 796),
        OcrLine(text="复制", x=122, y=77, width=54, height=28),
    )
    assert point == (2355, 871)


def _test_png() -> bytes:
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (400, 300), "white").save(buffer, format="PNG")
    return buffer.getvalue()


_PNG = _test_png()


class _FakeSkill:
    """不启动桌面 skill，只记录编排调用。"""

    def __init__(self, windows: list[dict[str, Any]]) -> None:
        self.windows = windows
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def visible_wechat(self) -> None:
        self.windows = [_window_payload(on_screen=True, minimized=False)]

    def windows_payload(self) -> str:
        return json.dumps({"windows": self.windows})

    async def text(self, name: str, arguments: dict[str, Any] | None = None, **_kw):
        self.calls.append((name, arguments or {}))
        if name == "list_windows":
            return self.windows_payload()
        if name == "cursor_position":
            return "(100, 100)"
        if name == "get_display_size":
            return '{"width": 2880, "height": 1620}'
        return ""

    async def json(self, name: str, arguments: dict[str, Any] | None = None, **_kw):
        return {}

    async def call(self, name: str, arguments: dict[str, Any] | None = None, **_kw):
        self.calls.append((name, arguments or {}))
        if name == "open_application":
            self.visible_wechat()
        return "", []

    async def image(self, name: str, arguments: dict[str, Any]):
        self.calls.append((name, arguments))
        return base64.b64encode(_PNG).decode(), "image/png"


def _window_payload(
    *,
    on_screen: bool,
    minimized: bool,
    kind: str = "main",
    title: str = "微信",
) -> dict[str, Any]:
    return {
        "windowId": 1,
        "pid": 10,
        "title": title,
        "bundleId": "Weixin.exe",
        "bounds": {"x": 100, "y": 100, "width": 1000, "height": 800},
        "isFocused": False,
        "minimized": minimized,
        "isOnScreen": on_screen,
        "kind": kind,
    }


async def test_ensure_window_restores_minimized_wechat(
    settings, monkeypatch
) -> None:
    reader = WechatDesktopReader(settings)
    monkeypatch.setattr(wechat_module, "_wechat_pids", lambda: set())
    monkeypatch.setattr(wechat_module, "_running_wechat_exe", lambda: "")
    monkeypatch.setattr(wechat_module, "launch_wechat_cold", lambda exe: False)

    async def no_exe(_skill):
        return ""

    monkeypatch.setattr(wechat_module, "find_wechat_executable", no_exe)
    fake = _FakeSkill([_window_payload(on_screen=False, minimized=True)])
    windows = parse_windows(fake.windows_payload())

    main, restored = await reader._ensure_wechat_window(fake, windows)

    assert restored is True
    assert main.window_id == 1
    assert main.on_screen
    assert any(name == "open_application" for name, _ in fake.calls)


async def test_ensure_window_launches_when_wechat_missing(
    settings, monkeypatch
) -> None:
    reader = WechatDesktopReader(settings)
    monkeypatch.setattr(wechat_module, "_wechat_pids", lambda: set())
    monkeypatch.setattr(wechat_module, "_running_wechat_exe", lambda: "")
    monkeypatch.setattr(wechat_module, "launch_wechat_cold", lambda exe: False)

    async def no_exe(_skill):
        return ""

    monkeypatch.setattr(wechat_module, "find_wechat_executable", no_exe)
    fake = _FakeSkill([])

    main, restored = await reader._ensure_wechat_window(fake, [])

    assert restored is True
    assert main.window_id == 1
    opened = [args for name, args in fake.calls if name == "open_application"]
    assert opened and opened[0]["bundle_id"] == "Weixin.exe"


async def test_ensure_window_starts_wechat_when_process_has_no_window(
    settings, monkeypatch, tmp_path
) -> None:
    # 回归：退出微信后残留无窗口的 Weixin.exe，不能误判为“在托盘”而拒绝启动。
    exe = tmp_path / "Weixin.exe"
    exe.write_bytes(b"")
    reader = WechatDesktopReader(settings)
    fake = _FakeSkill([])
    monkeypatch.setattr(wechat_module, "_wechat_pids", lambda: {123})
    monkeypatch.setattr(wechat_module, "wechat_window_state", lambda: (None, False))
    monkeypatch.setattr(wechat_module, "_running_wechat_exe", lambda: str(exe))
    launched: list[tuple[str, bool]] = []

    def fake_launch(path: str, *, allow_existing_process: bool = False) -> bool:
        launched.append((path, allow_existing_process))
        fake.visible_wechat()
        return True

    monkeypatch.setattr(wechat_module, "launch_wechat_cold", fake_launch)

    main, restored = await reader._ensure_wechat_window(fake, [])

    assert restored is True
    assert main.window_id == 1
    assert launched == [(str(exe), True)]


async def test_ensure_window_only_wakes_existing_tray_window(
    settings, monkeypatch, tmp_path
) -> None:
    exe = tmp_path / "Weixin.exe"
    exe.write_bytes(b"")
    reader = WechatDesktopReader(settings)
    fake = _FakeSkill([])
    monkeypatch.setattr(wechat_module, "_wechat_pids", lambda: {123})
    monkeypatch.setattr(wechat_module, "wechat_window_state", lambda: (999, False))
    monkeypatch.setattr(wechat_module, "restore_wechat_window", lambda: None)
    launched: list[str] = []
    monkeypatch.setattr(
        wechat_module,
        "launch_wechat_cold",
        lambda path, **_kwargs: launched.append(path) or False,
    )

    async def key_restores(name, arguments=None, **_kwargs):
        fake.calls.append((name, arguments or {}))
        if name == "key":
            fake.visible_wechat()
        return "", []

    fake.call = key_restores

    main, restored = await reader._ensure_wechat_window(fake, [])

    assert restored is True
    assert main.window_id == 1
    assert launched == []
    assert any(name == "key" for name, _ in fake.calls)


async def test_reach_file_helper_clicks_conversation_without_enter(
    settings, monkeypatch, tmp_path
) -> None:
    reader = WechatDesktopReader(settings)
    fake = _FakeSkill([_window_payload(on_screen=True, minimized=False)])
    main = select_wechat_window(parse_windows(fake.windows_payload()))
    assert main is not None
    state = {"opened": False}

    def fake_ocr(path):
        if state["opened"]:
            # 聊天标题在窗口右上：映射后 cx>=left+300 且 cy<=top+145
            return [line("文件传输助手", x=220, y=20)]
        if path.name in {"window.png", "search-results.png"}:
            # 左侧会话列表项；映射后落在左栏
            return [line("张三", x=30, y=40), line("文件传输助手", x=30, y=100)]
        return []

    async def fake_click(name, arguments=None, **_kw):
        fake.calls.append((name, arguments or {}))
        if name == "click":
            state["opened"] = True
        return "", []

    monkeypatch.setattr(wechat_module, "_ocr_png", fake_ocr)
    fake.call = fake_click

    result = await reader._reach_file_helper(
        fake, main, tmp_path, (2880, 1620)
    )

    assert result.window_id == main.window_id
    key_calls = [args.get("text") for name, args in fake.calls if name == "key"]
    assert "return" not in key_calls
    assert any(name == "click" for name, _ in fake.calls)


async def test_reach_file_helper_search_never_presses_enter(
    settings, monkeypatch, tmp_path
) -> None:
    reader = WechatDesktopReader(settings)
    fake = _FakeSkill([_window_payload(on_screen=True, minimized=False)])
    main = select_wechat_window(parse_windows(fake.windows_payload()))
    assert main is not None

    monkeypatch.setattr(wechat_module, "_ocr_png", lambda path: [line("张三")])

    with pytest.raises(WechatTextError, match="没能自动打开"):
        await reader._reach_file_helper(fake, main, tmp_path, (2880, 1620))

    key_calls = [args.get("text") for name, args in fake.calls if name == "key"]
    assert "ctrl+f" in key_calls
    assert "return" not in key_calls


async def test_find_wechat_executable_uses_discovery(
    settings, monkeypatch, tmp_path
) -> None:
    exe = tmp_path / "Weixin.exe"
    exe.write_bytes(b"")
    fake = _FakeSkill([])

    async def fake_json(name, arguments=None, **_kw):
        if name == "discover_applications":
            return {"applications": [{"id": str(exe)}]}
        return {}

    fake.json = fake_json
    assert await find_wechat_executable(fake) == str(exe)


def test_launch_wechat_cold_never_launches_when_process_exists(
    monkeypatch, tmp_path
) -> None:
    exe = tmp_path / "Weixin.exe"
    exe.write_bytes(b"")
    launched = []
    monkeypatch.setattr(
        wechat_module, "_wechat_pids", lambda: {123}
    )
    monkeypatch.setattr(wechat_module.os, "startfile", lambda path: launched.append(path))

    assert launch_wechat_cold(str(exe)) is False
    assert launched == []


def test_launch_wechat_cold_can_restart_windowless_process(
    monkeypatch, tmp_path
) -> None:
    # 退出微信后可能残留无窗口的 Weixin.exe；微信是单实例程序，
    # 重新执行 exe 只会唤醒已有实例，不会打开第二个登录窗口。
    exe = tmp_path / "Weixin.exe"
    exe.write_bytes(b"")
    launched = []
    monkeypatch.setattr(wechat_module, "_wechat_pids", lambda: {123})
    monkeypatch.setattr(
        wechat_module.os, "startfile", lambda path: launched.append(path)
    )

    assert launch_wechat_cold(str(exe), allow_existing_process=True) is True
    assert launched == [str(exe)]


def test_launch_wechat_cold_starts_when_no_process(
    monkeypatch, tmp_path
) -> None:
    exe = tmp_path / "Weixin.exe"
    exe.write_bytes(b"")
    launched = []
    monkeypatch.setattr(wechat_module, "_wechat_pids", lambda: set())
    monkeypatch.setattr(wechat_module.os, "startfile", lambda path: launched.append(path))

    assert launch_wechat_cold(str(exe)) is True
    assert launched == [str(exe)]
