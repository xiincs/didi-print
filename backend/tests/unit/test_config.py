from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import EXAMPLE_CONFIG, Settings, load_settings


def test_load_example_config() -> None:
    settings = load_settings(EXAMPLE_CONFIG)
    assert settings.app.port == 8080
    assert settings.print.defaults.paper == "A4"
    assert settings.print.defaults.color == "mono"
    assert settings.agent.model == "deepseek-flash"
    assert settings.data_path.name == "data"


def test_unknown_section_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({"not_a_section": {}})


def test_env_overrides(monkeypatch) -> None:
    monkeypatch.setenv("DIDI_PRINT_PORT", "9090")
    monkeypatch.setenv("DIDI_PRINT_DATA_DIR", "C:/temp/didi-data")
    settings = load_settings(EXAMPLE_CONFIG)
    assert settings.app.port == 9090
    assert settings.data_path.as_posix().endswith("didi-data")
