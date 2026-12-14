"""The repetition benchmark sends byte-identical requests and its quality checks accept the right answer."""

import json

from benchmarks.repetition import prompts as p
from benchmarks.repetition.detect import find_loop


def test_documents_are_deterministic_long_and_not_loops():
    doc = p.long_document(110_000)
    assert doc == p.long_document(110_000)
    assert len(doc) >= 110_000 and doc.count(p.NEEDLE) == 1
    assert find_loop(doc) is None


def test_cases_have_unique_names_and_the_long_ones_exceed_30k_tokens():
    cases = p.loop_cases() + p.quality_cases()
    assert len({c.name for c in cases}) == len(cases)
    long = [c for c in cases if c.group == "context"]
    assert long and all(sum(len(m["content"]) for m in c.messages) > 100_000 for c in long)


def test_quality_checks_accept_the_correct_answer_and_reject_mangling():
    q = {c.name: c for c in p.quality_cases()}
    assert q["q-umlaut-copy"].check(p.UMLAUT_TEXT)
    assert not q["q-umlaut-copy"].check(p.UMLAUT_TEXT.replace("ü", "ue").replace("ä", "ae"))
    assert q["q-umlaut-upper"].check(p.SHOUT_WORDS)
    assert not q["q-umlaut-upper"].check("ZUERICH, BAECKEREI, SCHOENHEIT, UEBERGANG, GROESSE")
    assert q["q-json"].check('```json\n{"name": "Müller", "ort": "Zürich", "betrag": 1250.5}\n```')
    assert q["q-table-copy"].check(p.TABLE_MD)
    assert not q["q-table-copy"].check(p.TABLE_MD.replace("offen", "of fen") + "\n| 41 | x |")
    assert q["q-needle"].check(f"Das Aktenzeichen lautet {p.NEEDLE}.")


def test_wide_table_has_the_separator_run_that_could_trip_a_token_detector():
    q = {c.name: c for c in p.quality_cases()}
    assert p.WIDE_MD.count("---") == p.WIDE_COLS
    assert q["q-wide-table"].check(p.WIDE_MD)
    assert not q["q-wide-table"].check(p.WIDE_MD.replace("S3", "S4"))


def _md_empty_rows(n):
    return "| Name | Unterschrift | Datum |\n| --- | --- | --- |\n" + "| | | |\n" * n


def test_empty_rows_cases_count_the_rows_they_get_back():
    q = {c.name: c for c in p.quality_cases()}
    for name, n in (("q-empty-rows-70", 70), ("q-empty-rows-220", 220)):
        assert q[name].check(_md_empty_rows(n))
        assert not q[name].check(_md_empty_rows(n - 22))
    assert not q["q-empty-rows-70"].check(_md_empty_rows(48))
    assert q["q-zeros-120"].check("x = [" + ", ".join(["0"] * 120) + "]")
    assert not q["q-zeros-120"].check("x = [" + ", ".join(["0"] * 96) + "]")


def test_xlsx_empty_rows_case_offers_the_tool_and_checks_the_row_count():
    case = {c.name: c for c in p.quality_cases()}["q-xlsx-empty-rows"]
    assert any(t["function"]["name"] == "create_xlsx" for t in case.extra["tools"])
    args = json.dumps({"headers": ["Name", "Unterschrift", "Datum"], "rows": [["", "", ""]] * 80})
    assert case.check(f"Hier ist die Datei.\n{args}")
    assert not case.check(json.dumps({"rows": [["", "", ""]] * 48}))
    assert not case.check("keine Datei")


def test_large_xlsx_cases_need_nearly_all_rows():
    q = {c.name: c for c in p.quality_cases()}
    for n in (200, 400):
        case = q[f"q-xlsx-empty-rows-{n}"]
        assert case.check(json.dumps({"rows": [["", "", ""]] * n}))
        assert not case.check(json.dumps({"rows": [["", "", ""]] * (n // 2)}))
    assert any(c.name == "induced-repeat-token" for c in p.induced_cases())
