from __future__ import annotations

import json

import pytest

from app.content.wechat_text import WechatTextBuildError, build_wechat_text_document
from app.desktop.wechat_text import (
    OcrLine,
    WindowInfo,
    candidate_points,
    filter_menu_lines,
    is_input_menu,
    is_message_menu,
    looks_non_text,
    map_ocr_point,
    menu_region,
    normalize_label,
    parse_cursor,
    parse_display_size,
    parse_windows,
    pick_copy_line,
    point_near_rect,
    select_popup_window,
    select_wechat_window,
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
    assert document.title == "微信文字"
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


def test_candidate_points_go_up_and_stay_inside() -> None:
    rect = (100, 200, 1100, 1000)
    points = candidate_points(rect)
    assert points
    assert {x for x, _ in points} == {1100 - 80}
    ys = [y for _, y in points]
    assert ys == sorted(ys, reverse=True)
    assert all(200 < y < 1000 for y in ys)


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


def test_menu_region_and_ocr_mapping() -> None:
    region = menu_region((2000, 1000), (2880, 1620))
    assert region == (1840, 200, 2620, 1500)
    point = map_ocr_point(
        (2206, 780, 2626, 1576),
        (420, 796),
        OcrLine(text="复制", x=122, y=77, width=54, height=28),
    )
    assert point == (2355, 871)
