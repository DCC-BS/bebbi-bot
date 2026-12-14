"""Find characters of foreign scripts (Chinese, Cyrillic, Arabic, ...) inside German or English output.

Benchmark-only. A character counts when its Unicode name starts with one of SCRIPTS, or when it is a Greek letter
right next to a Latin letter (``Verwalt\u03c5ng``); Greek on its own (alpha, sigma in formulas) is fine.
"""

import unicodedata
from dataclasses import dataclass

SCRIPTS = (
    "CJK",
    "HIRAGANA",
    "KATAKANA",
    "HANGUL",
    "BOPOMOFO",
    "CYRILLIC",
    "ARABIC",
    "HEBREW",
    "THAI",
    "LAO",
    "KHMER",
    "MYANMAR",
    "TIBETAN",
    "DEVANAGARI",
    "BENGALI",
    "GURMUKHI",
    "GUJARATI",
    "ORIYA",
    "TAMIL",
    "TELUGU",
    "KANNADA",
    "MALAYALAM",
    "SINHALA",
    "GEORGIAN",
    "ARMENIAN",
    "ETHIOPIC",
    "FULLWIDTH",
    "HALFWIDTH",
    "IDEOGRAPHIC",
)


@dataclass
class Hit:
    char: str
    script: str
    context: str


def _script(ch: str) -> str:
    name = unicodedata.name(ch, "")
    return name.split(" ")[0] if name else ""


def _latin(ch: str) -> bool:
    return ch.isalpha() and _script(ch) == "LATIN"


def foreign(text: str, window: int = 30) -> list[Hit]:
    hits = []
    for i, ch in enumerate(text):
        if ch.isascii():
            continue
        script = _script(ch)
        greek_in_word = script == "GREEK" and (
            (i > 0 and _latin(text[i - 1])) or (i + 1 < len(text) and _latin(text[i + 1]))
        )
        if script in SCRIPTS or greek_in_word:
            hits.append(Hit(ch, script, text[max(0, i - window) : i + window + 1].replace("\n", " ")))
    return hits
