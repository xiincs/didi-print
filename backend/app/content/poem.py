"""古诗缓存与检索编排。

本地缓存只用于“再打一份”，不是语料库；未命中缓存的新诗必须联网检索。
"""

from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path

from app.config import Settings
from app.content.models import (
    AnnotatedLine,
    Poem,
    PoemOptions,
    PoemSearchResult,
)
from app.content.pinyin import PinyinEngine
from app.content.search import PoemSearchService

logger = logging.getLogger(__name__)

_ID_PATTERN = re.compile(r"^[0-9a-f]{20}$")


class PoemCache:
    def __init__(self, root: Path, *, cache_days: int) -> None:
        self.root = root
        self.cache_days = cache_days
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, poem_id: str) -> Path:
        if not _ID_PATTERN.match(poem_id):
            raise ValueError("非法古诗缓存 ID")
        return self.root / f"{poem_id}.json"

    def get(self, poem_id: str) -> Poem | None:
        path = self._path(poem_id)
        if not path.is_file():
            return None
        if self.cache_days > 0:
            age_days = (time.time() - path.stat().st_mtime) / 86400
            if age_days > self.cache_days:
                return None
        try:
            return Poem.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.warning("古诗缓存损坏: %s", path)
            return None

    def put(self, poem: Poem) -> None:
        path = self._path(poem.id)
        temp = path.with_suffix(".tmp")
        temp.write_text(poem.model_dump_json(indent=2), encoding="utf-8")
        os.replace(temp, path)

    def purge_expired(self) -> int:
        if self.cache_days <= 0:
            return 0
        removed = 0
        cutoff = time.time() - self.cache_days * 86400
        for path in self.root.glob("*.json"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except OSError:
                logger.debug("清理缓存失败: %s", path, exc_info=True)
        return removed


class PoemService:
    def __init__(
        self,
        settings: Settings,
        search: PoemSearchService,
        *,
        pinyin: PinyinEngine | None = None,
    ) -> None:
        self.settings = settings
        self.search_service = search
        self.pinyin = pinyin or PinyinEngine()
        self.cache = PoemCache(
            settings.cache_path / "content" / "poems",
            cache_days=settings.content.cache_days,
        )

    async def search(self, query: str) -> PoemSearchResult:
        return await self.search_service.search(query)

    def select_hit(self, result: PoemSearchResult, index: int) -> Poem:
        if not result.hits:
            raise ValueError("没有可选的古诗候选。")
        if not 0 <= index < len(result.hits):
            raise ValueError("古诗候选编号超出范围。")
        poem = result.hits[index].to_poem()
        self.cache.put(poem)
        return poem

    def get_cached(self, poem_id: str) -> Poem | None:
        return self.cache.get(poem_id)

    def annotate(self, poem: Poem) -> tuple[list[AnnotatedLine], list[str]]:
        return self.pinyin.annotate_lines(poem.lines)

    @staticmethod
    def options_key(poem: Poem, options: PoemOptions) -> str:
        return f"{poem.id}-{options.pinyin_position.value}-{options.font_size_pt}-{options.pinyin_size_pt}"
