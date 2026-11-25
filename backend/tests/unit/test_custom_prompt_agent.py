from __future__ import annotations

from app.content.custom import CustomContentAgent


def test_custom_prompt_is_appended_to_system_instructions(settings) -> None:
    agent = CustomContentAgent(settings)

    instructions = agent._system_instructions("使用人教版二年级上册教材，古诗注音用楷体。")

    assert "使用人教版二年级上册教材，古诗注音用楷体。" in instructions
    assert "用户自定义要求" in instructions
    assert "不得违反" in instructions


def test_empty_custom_prompt_keeps_default_instructions(settings) -> None:
    agent = CustomContentAgent(settings)

    instructions = agent._system_instructions("   ")

    assert "用户自定义要求" not in instructions
