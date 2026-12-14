"""Unit tests for benchmarks/checklists: the status-table parser, the scorer and the fixtures' answer keys."""

import json
from pathlib import Path

import pytest

from benchmarks.checklists.score import SCORED, STATUSES, parse_statuses, score

FIXTURES = Path(__file__).parents[2] / "benchmarks" / "checklists" / "fixtures"
ANSWER = """Zwischenstand:

| Nr. | Prüfpunkt | Status | Befund und Fundstelle |
|---|---|---|---|
| 1 | Inhalt | ✅ **erfüllt** | Ratschlag, Summary |
| 3. | Rechtsgrundlage | ⚠️ teilweise | nur «Schulgesetz», kein Paragraf; erfüllt wäre § 3 |
| 7a | Wo und wann | erfüllt | Kap. 8 |
| 7 | Finanzielle Belange | teilweise | Summen stimmen nicht |
| **8** | Benchmarking | ❌ fehlt | — |
| 12–14 | Finanzvermögen | nicht anwendbar | kein Finanzvermögen |
| 16 | JSD | n/a | kein Erlass |
"""


def reference(**over):
    items = {k: {"expected": "erfüllt", "accept": ["erfüllt"]} for k in SCORED}
    for gap in ("3", "8", "9"):
        items[gap] = {"expected": "fehlt", "accept": ["fehlt", "teilweise"]}
    items.update(over)
    return {"items": items, "planted_gaps": [{"item": "3"}, {"item": "8"}, {"item": "9"}]}


def test_parse_reads_status_column_not_the_finding():
    got = parse_statuses(ANSWER)
    assert got["1"] == "erfüllt"
    assert got["3"] == "teilweise"  # «erfüllt» in the finding does not count
    assert got["8"] == "fehlt"
    assert got["16"] == "nicht anwendbar"


def test_whole_item_stands_for_its_sub_items_unless_rated_separately():
    got = parse_statuses(ANSWER)
    assert got["7a"] == "erfüllt"
    assert got["7b"] == got["7p"] == "teilweise"


def test_score_counts_gaps_false_alarms_and_unrated_items():
    s = score(ANSWER, reference())
    assert s["gaps_found"] == ["3", "8"]  # 9 is not rated: not found
    assert "9" in s["missing"]
    assert set(s["false_alarms"]) == {"7b", "7c", "7d", "7p"}
    assert s["items"] == len(SCORED)


def test_section_letter_prefix_is_read():
    got = parse_statuses(
        "| A1 | Inhalt | erfüllt | |\n| A7c | Einsparungen | teilweise | |\n| B13 | Schulden | fehlt | |"
    )
    assert got["1"] == "erfüllt" and got["7c"] == "teilweise" and got["13"] == "fehlt"


def test_section_declared_not_applicable_in_prose():
    got = parse_statuses("- **Abschnitt B (Finanzvermögen):** Nicht anwendbar.\n\n| C16 | JSD | teilweise | |")
    assert got["12b"] == got["14"] == "nicht anwendbar"
    assert got["16"] == "teilweise" and "15" not in got


def test_plausibility_row_7e_is_7p():
    assert parse_statuses("| 7e | Plausibilität | teilweise | Summe 18.35 statt 18.6 |")["7p"] == "teilweise"


def test_sub_item_letters_are_not_read_as_other_items():
    got = parse_statuses("| 12c | Vorgabe | zu beurteilen | |\n| 10 | IBS | erfüllt | |")
    assert got == {"12c": "zu beurteilen", "10": "erfüllt"}


@pytest.mark.parametrize("fixture", sorted(p.parent.name for p in FIXTURES.glob("*/reference.json")))
def test_reference_is_complete_and_consistent(fixture):
    ref = json.loads((FIXTURES / fixture / "reference.json").read_text())
    assert set(ref["items"]) >= set(SCORED)
    for key in SCORED:
        item = ref["items"][key]
        assert item["expected"] in STATUSES, key
        assert item["expected"] in item["accept"], key
        assert set(item["accept"]) <= set(STATUSES), key
    for gap in ref["planted_gaps"]:
        assert ref["items"][gap["item"]]["expected"] != "erfüllt", gap
    for name in ref["files"]:
        assert (FIXTURES / fixture / name).exists(), name
    for section, keys in (("B", ("12a", "12b", "12c", "13", "14")), ("C", ("15", "16"))):
        if not ref["sections"][section]:
            assert all(ref["items"][k]["expected"] == "nicht anwendbar" for k in keys), section


def test_follow_up_names_the_applicable_sections():
    from benchmarks.checklists.run import follow_up

    text = follow_up({"sections": {"A": True, "B": False, "C": True}})
    assert text.startswith("Anwendbar sind die Abschnitte A (Allgemein) und C (Rechtsetzung).")
    assert "B (Finanzvermögen) gilt nicht." in text
    assert follow_up({"sections": {"A": True, "B": False, "C": False}}).startswith("Anwendbar ist nur Abschnitt A")


def test_sub_item_marks_inside_a_whole_item_row_win():
    got = parse_statuses(
        "| 7 | Finanzen | teilweise | 7a Konto und Jahre ✓; 7b Risiken ✓; 7c Einsparung nicht beziffert ✗ |"
    )
    assert got["7a"] == got["7b"] == "erfüllt"
    assert got["7c"] == "teilweise"
    assert got["7d"] == "teilweise"  # not marked: the row's status


def test_incidental_gaps_are_counted_apart_from_planted_ones():
    ref = reference()
    ref["incidental_gaps"] = [{"item": "5"}]
    ref["items"]["5"] = {"expected": "erfüllt", "accept": ["erfüllt", "teilweise"]}
    s = score("| 5 | Historie | teilweise | |", ref)
    assert s["incidental_found"] == ["5"] and "5" not in s["false_alarms"] and "5" not in s["gaps"]


def test_nicht_erfuellt_is_not_parsed_as_erfuellt():
    got = parse_statuses("| 14 | Marktkonform | Nicht erfüllt | Bewertung fehlt im Ratschlag |")
    assert got["14"] == "fehlt"


def test_record_tracks_tool_errors_and_report_surfaces_them():
    from benchmarks.checklists.run import record, report

    trace = [
        ("view_skill", '{"id": "checkliste-pruefen"}', '{"ok": true}'),
        ("delegate_task", '{"task": "x"}', 'Error: Tool "delegate_task" not found.'),
        ("delegate_task", '{"task": "y"}', "| 1 | erfüllt | ok |"),
    ]
    rec = record("demo", reference(), ANSWER, trace, 12.0, False)
    assert rec["tools"]["delegate_task"] == 2
    assert rec["tool_errors"] == {"delegate_task": 1}
    assert "delegate_task 2 (1 err)" in report([rec], "demo-model")


def test_request_metrics_count_every_request_and_see_the_injected_method_skill():
    from benchmarks.checklists.run import METHOD_SKILL, request_metrics

    requests = [
        {"messages_chars": 1000, "tools_chars": 500, "system": f'<skill id="{METHOD_SKILL}" name="x">…</skill>'},
        {"messages_chars": 3000, "tools_chars": 500, "system": ""},
    ]
    got = request_metrics(requests)
    assert got == {"requests": 2, "first_request_chars": 1500, "input_chars": 5000, "method_injected": True}
    assert request_metrics([])["method_injected"] is False


def test_variant_summary_has_one_row_per_variant():
    from benchmarks.checklists.run import VARIANTS, variant_summary

    assert VARIANTS["attached-lazy"][2] is True and VARIANTS["attached-eager"][2] is False
    sc = score("", reference())
    rec = lambda v: {
        "variant": v,
        "score": sc,
        "usage": {"requests": 4, "first_request_chars": 10_000, "input_chars": 80_000, "method_injected": v == "x"},
        "tools": {"view_skill": 2},
        "seconds": 100,
    }
    lines = variant_summary([rec("prompt"), rec("attached-lazy")], ["attached-lazy", "prompt"])
    rows = [line for line in lines if line.startswith("| attached-lazy") or line.startswith("| prompt")]
    assert len(rows) == 2
    assert "80'000" in rows[0] and "| 2.0 |" in rows[0]


def test_checklist_run_activates_the_seeded_skills():
    from benchmarks.checklists.run import CHECKLIST_SKILL, METHOD_SKILL, seeded_skill_ids

    ids = seeded_skill_ids()
    assert {METHOD_SKILL, CHECKLIST_SKILL, "dokumente"} <= ids
    assert "dokumente-erstellen" not in ids  # the benchmark-only two office skills stay off
