"""Tests for the PowerPoint edit tool. No Open WebUI needed."""

import io

import pytest
from pptx import Presentation
from pptx.util import Inches

from kdkp_office import pptx_edit
from tests.tool_loader import load_tool

FILES_TOOL = load_tool("files_tool")


tool = pptx_edit


def _deck() -> Presentation:
    prs = Presentation()
    title = prs.slides.add_slide(prs.slide_layouts[0])
    title.shapes.title.text = "Jahresbericht 2025"
    title.placeholders[1].text = "Amt für Statistik"

    content = prs.slides.add_slide(prs.slide_layouts[1])
    content.shapes.title.text = "Kennzahlen"
    body = content.placeholders[1].text_frame
    body.text = "Umsatz: "
    run = body.paragraphs[0].add_run()
    run.text = "CHF 1.2 Mio."
    run.font.bold = True
    second = body.add_paragraph()
    second.text = "Mitarbeitende: 42"
    third = body.add_paragraph()
    third.text = "Detail"
    third.level = 1

    table_slide = prs.slides.add_slide(prs.slide_layouts[5])
    table_slide.shapes.title.text = "Tabelle"
    table = table_slide.shapes.add_table(1, 2, Inches(1), Inches(2), Inches(6), Inches(1)).table
    table.cell(0, 0).text = "Budget"
    table.cell(0, 1).text = "CHF 500"
    return prs


def _apply(prs, *edits):
    _summary, errors, report = tool.apply_edits(prs, list(edits))
    assert errors == []
    return report


def _slide_texts(prs, n):
    return [tool._paragraph_text(p) for p in tool._slide_paragraphs(list(prs.slides)[n - 1])]


def test_replace_across_runs_keeps_the_first_runs_formatting():
    prs = _deck()
    _apply(prs, {"action": "replace", "find": "Umsatz: CHF 1.2 Mio.", "replace": "Umsatz: CHF 1.5 Mio."})
    assert "Umsatz: CHF 1.5 Mio." in _slide_texts(prs, 2)
    para = list(prs.slides)[1].placeholders[1].text_frame.paragraphs[0]
    assert len(para.runs) == 1


def test_replace_in_table_cell_writes_no_notes():
    prs = _deck()
    _apply(prs, {"action": "replace", "find": "CHF 500", "replace": "CHF 650"})
    assert "CHF 650" in _slide_texts(prs, 3)
    assert not list(prs.slides)[2].has_notes_slide


def test_change_report_shows_before_and_after_with_new_numbers():
    prs = _deck()
    report = _apply(
        prs,
        {"action": "replace", "find": "42", "replace": "45"},
        {"action": "insert", "slide": 2, "paragraph": 4, "text": "Neu"},
        {"action": "delete_paragraph", "slide": 2, "paragraph": 2},
        {"action": "delete_paragraph", "find": "Amt für Statistik"},
    )
    lines, warnings = tool.change_report(list(prs.slides), report)
    assert lines.split("\n") == [
        "Folie 2 [2] vorher: «Mitarbeitende: 42»",
        "            nachher: «Mitarbeitende: 45»",
        "Folie 2 [-] gelöscht: «Umsatz: CHF 1.2 Mio.»",
        "Folie 1 [2] jetzt leer, vorher: «Amt für Statistik»",
        "Folie 2 [4] neu: «Neu»",
    ]
    assert warnings == []


def test_rewrite_changes_only_differing_words():
    prs = _deck()
    _apply(prs, {"action": "rewrite", "slide": 2, "paragraph": 2, "text": "Umsatz: CHF 1.5 Mio. netto"})
    para = list(prs.slides)[1].placeholders[1].text_frame.paragraphs[0]
    assert para.text == "Umsatz: CHF 1.5 Mio. netto"
    # "Umsatz: " keeps its own run; the bold run keeps its formatting
    assert para.runs[0].text == "Umsatz: " and para.runs[0].font.bold is not True
    assert all(r.font.bold for r in para.runs[1:])


LONG = "Mitarbeitende: 42 Vollzeitstellen, verteilt auf drei Standorte in Basel und Riehen"


def test_no_overflow_warning_when_the_master_shrinks_text():
    # The default template's master body placeholder has normAutofit; the slide inherits it.
    prs = _deck()
    report = _apply(prs, {"action": "rewrite", "slide": 2, "paragraph": 3, "text": LONG})
    assert tool.change_report(list(prs.slides), report)[1] == []


def test_overflow_warning_when_autofit_is_switched_off():
    prs = _deck()
    body_pr = list(prs.slides)[1].placeholders[1].text_frame._txBody.bodyPr
    body_pr.append(tool._new("a:noAutofit"))
    report = _apply(prs, {"action": "rewrite", "slide": 2, "paragraph": 3, "text": LONG})
    warnings = tool.change_report(list(prs.slides), report)[1]
    assert len(warnings) == 1 and "may overflow" in warnings[0]


def test_overflow_warning_for_a_plain_text_box():
    from pptx.util import Inches

    prs = _deck()
    box = list(prs.slides)[2].shapes.add_textbox(Inches(1), Inches(4), Inches(3), Inches(1))
    box.text_frame.text = "Kurz"
    body_pr = box.text_frame._txBody.bodyPr
    for fit in list(body_pr):  # python-pptx text boxes grow with their text (spAutoFit); make it fixed
        body_pr.remove(fit)
    report = _apply(prs, {"action": "replace", "find": "Kurz", "replace": "Ein deutlich längerer Text"})
    assert len(tool.change_report(list(prs.slides), report)[1]) == 1


def test_numbers_need_a_slide_and_overlaps_are_rejected():
    _summary, errors, _report = tool.apply_edits(
        _deck(),
        [
            {"action": "rewrite", "paragraph": 2, "text": "x"},
            {"action": "replace", "find": "Mitarbeitende", "replace": "Personal"},
            {"action": "rewrite", "slide": 2, "paragraph": 3, "text": "Personal: 45"},
        ],
    )
    assert errors[0] == "edit 1: this edit needs a 'slide' number"
    assert errors[1] == "edits 2 and 3 change the same text; merge them into one edit"


def test_slide_number_disambiguates_and_all_replaces_everywhere():
    prs = _deck()
    list(prs.slides)[2].shapes.title.text = "Kennzahlen"
    _summary, errors, _report = tool.apply_edits(prs, [{"action": "replace", "find": "Kennzahlen", "replace": "X"}])
    assert errors and "occurs 2 times" in errors[0]

    prs = _deck()
    list(prs.slides)[2].shapes.title.text = "Kennzahlen"
    _apply(prs, {"action": "replace", "find": "Kennzahlen", "replace": "Zahlen", "slide": 3})
    assert _slide_texts(prs, 2)[0] == "Kennzahlen"
    assert _slide_texts(prs, 3)[0] == "Zahlen"

    prs = _deck()
    list(prs.slides)[2].shapes.title.text = "Kennzahlen"
    _apply(prs, {"action": "replace", "find": "Kennzahlen", "replace": "Kennzahlen 2025", "all": True})
    assert _slide_texts(prs, 2)[0] == _slide_texts(prs, 3)[0] == "Kennzahlen 2025"


def test_insert_bullet_keeps_level_and_strips_markdown_marker():
    prs = _deck()
    _apply(prs, {"action": "insert", "anchor": "Detail", "text": "- Noch ein **Detail**"})
    paras = list(prs.slides)[1].placeholders[1].text_frame.paragraphs
    assert [p.text for p in paras] == ["Umsatz: CHF 1.2 Mio.", "Mitarbeitende: 42", "Detail", "Noch ein Detail"]
    assert paras[3].level == 1
    assert paras[3].runs[1].font.bold is True


def test_delete_paragraph_and_keep_one_paragraph_in_a_body():
    prs = _deck()
    _apply(prs, {"action": "delete_paragraph", "find": "Mitarbeitende"})
    _apply(prs, {"action": "delete_paragraph", "find": "Amt für Statistik"})
    assert "Mitarbeitende: 42" not in _slide_texts(prs, 2)
    subtitle = next(iter(prs.slides)).placeholders[1].text_frame
    assert len(subtitle.paragraphs) == 1 and subtitle.text == ""


def test_failing_edits_are_reported_by_number():
    summary, errors, _report = tool.apply_edits(
        _deck(),
        [
            {"action": "replace", "find": "Kennzahlen", "replace": "Y"},
            {"action": "replace", "find": "fehlt", "replace": "x"},
        ],
    )
    assert summary == ["ersetzt: «Kennzahlen» → «Y»"]
    assert errors == ["edit 2: text not found: 'fehlt'. Copy it exactly from read_pptx, from one paragraph."]


@pytest.mark.parametrize("slide", [0, 9, "x"])
def test_bad_slide_numbers(slide):
    _summary, errors, _report = tool.apply_edits(
        _deck(), [{"action": "replace", "find": "a", "replace": "b", "slide": slide}]
    )
    assert errors


def test_round_trip_and_presentation_text():
    prs = _deck()
    _apply(prs, {"action": "replace", "find": "42", "replace": "45"})
    buf = io.BytesIO()
    prs.save(buf)
    text = tool.presentation_text(Presentation(io.BytesIO(buf.getvalue())), 10000)
    assert "## Folie 2" in text and "Mitarbeitende: 45" in text and "| CHF 500" in text
    assert "Notizen" not in text


@pytest.mark.parametrize("position", ["after", "before"])
def test_delete_and_insert_at_the_same_paragraph_keeps_the_insert(position):
    prs = _deck()
    _apply(
        prs,
        {"action": "delete_paragraph", "slide": 2, "paragraph": 3},
        {"action": "insert", "slide": 2, "paragraph": 3, "text": "Neu", "position": position},
    )
    assert _slide_texts(prs, 2) == ["Kennzahlen", "Umsatz: CHF 1.2 Mio.", "Neu", "Detail"]


def test_edit_pptx_result_survives_a_rendering_failure(monkeypatch):
    prs = _deck()
    body_pr = list(prs.slides)[1].placeholders[1].text_frame._txBody.bodyPr
    body_pr.append(tool._new("a:noAutofit"))
    buf = io.BytesIO()
    prs.save(buf)
    data = buf.getvalue()
    tools = FILES_TOOL.Tools()

    async def fake_open(*_args):
        return Presentation(io.BytesIO(data)), "deck.pptx", "v1", "file-id", None, False

    async def fake_store(*_args):
        return "copy-id", "deck (bearbeitet).pptx", False

    async def fake_attach(*_args):
        return None

    def broken(*_args):
        raise OSError("LibreOffice crashed")

    from kdkp_office import office_service

    tools._pptx_open = fake_open
    monkeypatch.setattr(office_service, "store_copy", fake_store)
    monkeypatch.setattr(office_service, "attach", fake_attach)
    monkeypatch.setattr(office_service, "convert_with_libreoffice", broken)
    import asyncio

    result = asyncio.run(
        tools.edit_pptx(
            [{"action": "rewrite", "slide": 2, "paragraph": 3, "text": LONG}], version="v1", file_name="deck.pptx"
        )
    )
    assert (
        isinstance(result, str) and result.startswith('Created "deck (bearbeitet).pptx"') and "may overflow" in result
    )
