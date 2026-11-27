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
    # 测试默认不联网：图片按原图处理；需要 AI 计划的测试直接写入 meta。
    loaded.image.ai_review = False
    loaded.image.vision_assist = False
    return loaded
