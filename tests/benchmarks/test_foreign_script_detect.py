"""Tests for the foreign-script detector of the benchmark (benchmarks/foreign_script/detect.py)."""

from benchmarks.foreign_script.detect import foreign


def scripts(text):
    return [h.script for h in foreign(text)]


def test_finds_foreign_scripts_inside_german_text():
    assert scripts("Da Verwaltungsmوظitende nicht") == ["ARABIC", "ARABIC"]
    assert scripts("kontinuier적인 Updates") == ["HANGUL", "HANGUL"]
    assert scripts("die Massnahmen 机 bis Ende") == ["CJK"]
    assert scripts("ein Тест") == ["CYRILLIC"] * 4
    assert scripts("Verwaltυng") == ["GREEK"]


def test_leaves_german_french_symbols_and_formulas_alone():
    assert foreign("Grüsse, Ça va, naïve – „Zitat“ … → ✅ 😀 | ± ≤ € §") == []
    assert foreign("Formel α + β = Σ, 5 µm") == []


def test_context_shows_where():
    (hit,) = foreign("x" * 50 + "机" + "y" * 50, window=5)
    assert hit.context == "xxxxx机yyyyy"
