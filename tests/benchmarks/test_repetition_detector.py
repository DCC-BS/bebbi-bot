"""Unit tests for the repetition-loop detector of benchmarks/repetition (Feedback #357)."""

from benchmarks.repetition.detect import analyze, find_loop

PROSE = (
    "Die Dienststelle prüft jeden Antrag einzeln und hält das Ergebnis in einer Verfügung fest. "
    "Gegen den Entscheid kann innert 30 Tagen Rekurs erhoben werden; die Frist beginnt mit der Eröffnung. "
    "Für Rückfragen steht das Sekretariat von Montag bis Freitag zur Verfügung."
)


def test_normal_german_prose_is_no_loop():
    assert find_loop(PROSE * 1) is None


def test_character_run_is_a_loop():
    loop = find_loop("Das Ergebnis lautet " + "ä" * 80)
    assert loop and loop.kind == "char" and loop.unit == "ä"


def test_markdown_rules_and_dot_leaders_are_no_loop():
    assert find_loop("Kapitel 1 " + "." * 70 + " 5\n" + "-" * 120 + "\n| --- | --- |") is None


def test_repeated_sentence_is_a_loop():
    text = PROSE + " Der Kanton Basel-Stadt ist zuständig." * 12
    loop = find_loop(text)
    assert loop and loop.kind == "words" and loop.repeats >= 12
    assert "zuständig" in loop.unit


def test_repeated_line_block_is_a_loop():
    block = "- Punkt A wird geprüft\n- Punkt B wird geprüft\n"
    loop = find_loop("Einleitung\n" + block * 8)
    assert loop and loop.repeats >= 8


def test_loop_without_spaces_is_found_by_the_char_scan():
    loop = find_loop("Start: " + "abcdefgh" * 40)
    assert loop and loop.kind == "char"


def test_numbered_list_and_table_rows_are_no_loop():
    items = "\n".join(
        f"{i}. Massnahme Nummer {i} verbessert die Zusammenarbeit zwischen Amt {i % 7}." for i in range(1, 151)
    )
    rows = "\n".join(f"| Gemeinde {i} | {i * 13 % 97} | offen |" for i in range(60))
    assert find_loop(items) is None
    assert find_loop(rows) is None


def test_few_repeats_are_tolerated():
    assert find_loop(PROSE + " " + PROSE) is None


def test_analyze_reports_length_finish_separately():
    ok = analyze(PROSE, "stop")
    assert (ok.degenerate, ok.truncated) == (False, False)
    cut = analyze(PROSE, "length")
    assert (cut.degenerate, cut.truncated) == (False, True)
    bad = analyze(PROSE + " Und noch einmal das Gleiche." * 15, "length")
    assert bad.degenerate and bad.truncated


def test_degenerate_means_loop_found():
    assert not analyze(PROSE, "length").degenerate
    assert analyze("x" * 300, "stop").degenerate


def test_sparse_wide_table_is_no_loop():
    from benchmarks.repetition.prompts import WIDE_MD

    assert find_loop(WIDE_MD) is None


def test_a_literal_list_of_zeros_is_no_loop():
    assert find_loop("x = [" + ", ".join(["0"] * 120) + "]") is None
    assert find_loop("Wert " + "0 " * 150) is None
