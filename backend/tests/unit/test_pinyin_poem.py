from __future__ import annotations

from pathlib import Path

from app.content.models import Poem
from app.content.pinyin import PinyinEngine
from app.content.poem import PoemCache


def test_polyphone_phrase_override() -> None:
    engine = PinyinEngine()
    line = engine.annotate_line("远上寒山石径斜")
    assert line.chars[-1].char == "斜"
    assert line.chars[-1].pinyin == "xiá"
    assert not line.chars[-1].uncertain


def test_uncertain_marker() -> None:
    engine = PinyinEngine()
    line = engine.annotate_line("斜")
    assert line.chars[0].uncertain


def test_poem_cache_roundtrip(tmp_path: Path) -> None:
    cache = PoemCache(tmp_path / "poems", cache_days=30)
    poem = Poem(
        id=Poem.make_id("静夜思", "李白", ["床前明月光", "疑是地上霜"]),
        title="静夜思",
        author="李白",
        dynasty="唐",
        lines=["床前明月光", "疑是地上霜"],
        source_url="https://example.com/poem",
        source_name="示例来源",
    )
    cache.put(poem)
    loaded = cache.get(poem.id)
    assert loaded is not None
    assert loaded.title == "静夜思"
    assert loaded.source_url == "https://example.com/poem"
