"""pypinyin + 小规模多音字校正表。

单字默认读音来自 pypinyin；常见诗句用 ``polyphones.yaml`` 的整句规则校正。
未命中规则的多音字会标记 ``uncertain``，预览/排版中显式提示，不静默假装正确。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from app.content.models import AnnotatedChar, AnnotatedLine

logger = logging.getLogger(__name__)

_DATA_FILE = Path(__file__).resolve().parent / "data" / "polyphones.yaml"
_HAN = re.compile(r"[㐀-䶿一-鿿]")


class PinyinError(RuntimeError):
    pass


@dataclass(frozen=True)
class PhraseRule:
    phrase: str
    readings: dict[int, str] = field(default_factory=dict)
    note: str = ""


def _load_rules(path: Path) -> tuple[list[PhraseRule], set[str], dict[str, str]]:
    if not path.is_file():
        return [], set(), {}
    payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    rules: list[PhraseRule] = []
    for item in payload.get("phrases", []):
        readings = {
            int(entry["index"]): str(entry["pinyin"])
            for entry in item.get("readings", [])
            if "index" in entry and "pinyin" in entry
        }
        phrase = str(item.get("phrase", ""))
        if phrase:
            rules.append(PhraseRule(phrase=phrase, readings=readings, note=str(item.get("note", ""))))
    uncertain = {str(char) for char in payload.get("uncertain_characters", [])}
    characters = {str(k): str(v) for k, v in (payload.get("characters") or {}).items()}
    return rules, uncertain, characters


class PinyinEngine:
    def __init__(self, data_path: Path | None = None) -> None:
        self.rules, self.uncertain_characters, self.characters = _load_rules(
            data_path or _DATA_FILE
        )

    @staticmethod
    def _default_reading(char: str) -> str:
        try:
            from pypinyin import Style, pinyin
        except ImportError as exc:
            raise PinyinError("缺少 pypinyin，无法生成拼音。") from exc
        readings = pinyin(char, style=Style.TONE, heteronym=True, errors="ignore")
        options = list(dict.fromkeys(readings[0])) if readings and readings[0] else []
        return options[0] if options else ""

    def annotate_line(self, text: str) -> AnnotatedLine:
        chars: list[AnnotatedChar] = []
        for char in text:
            if not _HAN.match(char):
                chars.append(AnnotatedChar(char=char))
                continue
            reading = self.characters.get(char) or self._default_reading(char)
            uncertain = char in self.uncertain_characters and char not in self.characters
            chars.append(AnnotatedChar(char=char, pinyin=reading or None, uncertain=uncertain))

        for rule in self.rules:
            start = 0
            while (position := text.find(rule.phrase, start)) != -1:
                for index, reading in rule.readings.items():
                    absolute = position + index
                    if 0 <= absolute < len(chars) and chars[absolute].char == rule.phrase[index]:
                        chars[absolute].pinyin = reading
                        chars[absolute].uncertain = False
                start = position + 1

        return AnnotatedLine(text=text, chars=chars)

    def annotate_lines(self, lines: list[str]) -> tuple[list[AnnotatedLine], list[str]]:
        annotated = [self.annotate_line(line) for line in lines]
        uncertain_chars = sorted(
            {c.char for line in annotated for c in line.chars if c.uncertain}
        )
        warnings: list[str] = []
        if uncertain_chars:
            warnings.append(
                "以下字的读音需要确认：" + "、".join(uncertain_chars) + "（预览中有标记）"
            )
        return annotated, warnings
