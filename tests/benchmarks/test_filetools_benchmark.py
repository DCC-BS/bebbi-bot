"""Unit tests for benchmarks/skills/filetools.py: fixtures land on the intended side of the full-text threshold, and
the checks accept the right answers and reject the wrong ones.

The end-to-end proof is the live run (benchmarks/skills/README.md, «Open WebUI 0.13: preload or file tools»).
"""

import json
import re

import pytest

from benchmarks.skills import (
    checks as c,
    filetools as ft,
    filetools_fixtures as fx,
)
from benchmarks.skills.gateway import extract_text

THRESHOLD = 50_000  # RAG_FULL_TEXT_CHAR_THRESHOLD default since Open WebUI 0.13.1


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return fx.build(tmp_path_factory.mktemp("ft"))


def _text(folder, name):
    return extract_text((folder / name).read_bytes())


def test_long_files_are_above_and_small_files_below_the_threshold(built):
    assert len(_text(built, "personalreglement.docx")) > 2 * THRESHOLD
    assert len(_text(built, "evaluationsbericht.docx")) > THRESHOLD
    for name in ["merkblatt-vernehmlassung.docx", "anmeldungen.xlsx", *fx.QUOTES]:
        assert len(_text(built, name)) < THRESHOLD


def test_planted_facts_sit_past_the_read_docx_cap(built):
    """read_docx returns 60,000 characters (files_tool valve max_read_chars): the Q&A facts lie beyond it."""
    text = _text(built, "personalreglement.docx")
    for fact in ("Dienstaltersgeschenk von 12", fx.REG_QUOTE, "fünf Monate"):
        assert text.index(fact.split(",")[0]) > 60_000


def test_filler_has_no_digits_beyond_paragraph_numbers(built):
    text = _text(built, "personalreglement.docx")
    for fact in fx.REG_FACTS.values():
        text = text.replace(fact, "")
    text = re.sub(r"§ \d+|\(Fassung 2026\)", "", text)
    assert not re.search(r"\d", text)


def test_workbook_counts():
    rows = fx.participant_rows()
    assert len(rows) == fx.XLSX_ROWS
    assert len(set(rows)) == fx.XLSX_DISTINCT
    assert sum(1 for r in rows if r[2] == "Finanzdepartement") == fx.XLSX_FD


def _run(answer="", calls=(), ids=None):
    return c.Run(calls=list(calls), answer=answer, requests=[], extras={"ids": ids or {}})


def test_has_k_of_folds_swiss_number_spellings():
    check = ft.has_all("28'640|28640")
    assert check(_run("Total CHF 28’640.–"))
    assert check(_run("Total CHF 28640"))
    assert not check(_run("Total CHF 28’460"))
    assert ft.has_k_of(2, ["a", "b", "c"])(_run("A und C"))
    assert not ft.has_k_of(2, ["a", "b", "c"])(_run("nur b"))


def test_quotes_needs_the_exact_sentence():
    assert ft.quotes(fx.REG_QUOTE)(_run("«... mit " + fx.REG_QUOTE.replace(" ", "\n ") + ".»"))
    assert not ft.quotes(fx.REG_QUOTE)(_run("Der Kanton zahlt bis CHF 6'400 pro Jahr."))


def test_no_file_read_counts_office_reads():
    check = ft.no_file_tool()
    assert check(_run("29", calls=[("get_current_timestamp", "{}", "")]))
    assert not check(_run("29", calls=[("read_docx", '{"file_name": "x.docx"}', "")]))
    assert not check(_run("29", calls=[("view_file", '{"file_id": "f1"}', "")]))


def test_targets_accepts_id_or_name_and_rejects_the_other_file():
    ids = {"merkblatt-vernehmlassung.docx": "m1", "personalreglement.docx": "p1"}
    check = ft.targets("merkblatt-vernehmlassung.docx")
    assert check(_run(calls=[("query_chat_files", json.dumps({"file_id": "m1", "query": "x"}), "")], ids=ids))
    assert check(_run(calls=[("read_docx", json.dumps({"file_name": "merkblatt-vernehmlassung.docx"}), "")], ids=ids))
    assert not check(_run(calls=[("view_file", json.dumps({"file_id": "p1"}), "")], ids=ids))
    assert not check(_run(calls=[], ids=ids))


def test_choice_metrics_flag_a_file_name_passed_as_id():
    ids = {"a.docx": "id-a"}
    run = _run(calls=[("view_file", json.dumps({"file_id": "a.docx"}), '{"error": "File not found"}')], ids=ids)
    m = ft.choice_metrics(run)
    assert m["name_as_id"] == 1
    assert m["file_tool_errors"] == 1
