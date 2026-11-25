from __future__ import annotations

import pytest

from app.config import EXAMPLE_CONFIG, Settings, load_settings


@pytest.fixture()
def settings(tmp_path) -> Settings:
    loaded = load_settings(EXAMPLE_CONFIG)
    loaded.storage.data_dir = tmp_path / "data"
    loaded.print.backend = "mock"
    loaded.print.mock_dir = tmp_path / "mock_printer"
    loaded.wechat.enabled = False
    loaded.wechat.auto_detect = False
    loaded.wechat.watch_dirs = []
    loaded.wechat.inbox_dir = tmp_path / "inbox"
    loaded.agent.enabled = False
    # 测试保持纯本机：不允许调用外部视觉接口。
    loaded.image.vision_assist = False
    return loaded
