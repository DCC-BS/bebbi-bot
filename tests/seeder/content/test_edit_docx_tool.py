"""Tests for the Word edit tool's tracked-change engine. No Open WebUI needed.

Each edit is checked both ways: accepting all changes must give the intended text,
rejecting all must give the original back.
"""

import io
from copy import deepcopy

import pytest
from docx import Document

from kdkp_office import docx_edit

tool = docx_edit

W = tool.W_NS


def _q(tag):
    return f"{{{W}}}{tag}"


def _drop_paragraph_mark(p) -> None:
    """Rejected insertion / accepted deletion of a paragraph mark: merge into the next paragraph."""
    nxt = p.getnext()
    if nxt is not None and nxt.tag == _q("p"):
        anchor = nxt.find(_q("pPr"))
        for i, child in enumerate([c for c in p if c.tag != _q("pPr")]):
            if anchor is not None:
                anchor.addnext(child)
                anchor = child
            else:
                nxt.insert(i, child)
    p.getparent().remove(p)


def _resolved(doc, accept: bool) -> list:
    """Paragraph texts after accepting or rejecting every tracked change."""
    body = deepcopy(doc.element.body)
    keep, drop = ("ins", "del") if accept else ("del", "ins")
    for el in list(body.iter(_q(drop))):
        parent = el.getparent()
        if parent.tag == _q("rPr"):
            _drop_paragraph_mark(parent.getparent().getparent())
        else:
            parent.remove(el)
    for el in list(body.iter(_q(keep))):
        parent = el.getparent()
        if parent.tag != _q("rPr"):
            for child in list(el):
                el.addprevious(child)
        parent.remove(el)
    for t in body.iter(_q("delText")):
        t.tag = _q("t")
    return ["".join(t.text or "" for t in p.iter(_q("t"))) for p in body.iter(_q("p"))]


def _doc(*paragraphs) -> Document:
    """paragraphs: str, or list of (text, bold) runs."""
    doc = Document()
    for para in paragraphs:
        if isinstance(para, str):
            doc.add_paragraph(para)
        else:
            p = doc.add_paragraph()
            for text, bold in para:
                p.add_run(text).bold = bold
    return doc


def _texts(doc) -> list:
    return [p.text for p in doc.paragraphs]


def _apply(doc, *edits, tracked=True):
    summary, errors, _report = tool.apply_edits(doc, list(edits), "Bebbi Bot", tracked)
    assert errors == []
    return summary


def test_replace_across_runs_is_tracked_and_keeps_formatting():
    doc = _doc([("Die ", False), ("Frist", True), (" beträgt 30 Tage.", False)])
    original = _texts(doc)
    _apply(doc, {"action": "replace", "find": "Frist beträgt 30 Tage", "replace": "Frist beträgt 60 Tage"})

    assert _resolved(doc, accept=True) == ["Die Frist beträgt 60 Tage."]
    assert _resolved(doc, accept=False) == original
    ins = doc.element.body.find(f".//{_q('ins')}")
    assert ins.get(_q("author")) == "Bebbi Bot"
    # inserted text takes the formatting of the first replaced run ("Frist", bold)
    assert ins.find(f".//{_q('b')}") is not None
    assert doc.element.body.find(f".//{_q('delText')}") is not None


def test_round_trip_through_save_and_reload():
    doc = _doc("Erster Absatz.", "Zweiter Absatz mit Text.")
    _apply(doc, {"action": "replace", "find": "mit Text", "replace": "ohne Text", "comment": "Präzisiert"})
    buf = io.BytesIO()
    doc.save(buf)
    reloaded = Document(io.BytesIO(buf.getvalue()))
    assert _resolved(reloaded, accept=True) == ["Erster Absatz.", "Zweiter Absatz ohne Text."]
    assert [c.text for c in reloaded.comments] == ["Präzisiert"]


@pytest.mark.parametrize(
    "find",
    [
        "\u00abGesetz\u00bb \u2013 gültig ab 1.\u00a0Januar",  # exact
        '"Gesetz" - gültig ab 1. Januar',  # straight quotes, hyphen, normal space
        "**\u00abGesetz\u00bb** \u2013 gültig  ab 1. Januar",  # markdown bold, double space
    ],
)
def test_find_tolerates_quotes_dashes_spaces_and_markdown(find):
    doc = _doc("Das \u00abGesetz\u00bb \u2013 gültig ab 1.\u00a0Januar \u2013 gilt.")
    _apply(doc, {"action": "replace", "find": find, "replace": "Das neue Gesetz"})
    assert _resolved(doc, accept=True) == ["Das Das neue Gesetz \u2013 gilt."]


def test_not_found_and_ambiguous_edits_report_errors():
    doc = _doc("Text A.", "Text A.")
    summary, errors, _report = tool.apply_edits(
        doc,
        [
            {"action": "replace", "find": "fehlt", "replace": "x"},
            {"action": "replace", "find": "Text A", "replace": "B"},
        ],
        "Bebbi Bot",
        True,
    )
    assert summary == []
    assert errors[0].startswith("edit 1: text not found")
    assert errors[1].startswith("edit 2: text occurs 2 times")


def test_empty_replace_deletes_text():
    doc = _doc("Bitte sofort und unverzüglich antworten.")
    _apply(doc, {"action": "replace", "find": "sofort und ", "replace": ""})
    assert _resolved(doc, accept=True) == ["Bitte unverzüglich antworten."]
    assert doc.element.body.find(f".//{_q('ins')}") is None


def test_insert_after_and_before_copy_the_anchor_style_except_after_a_heading():
    doc = Document()
    doc.add_paragraph("Titel", style="Heading 1")
    doc.add_paragraph("Inhalt.")
    _apply(
        doc,
        {"action": "insert", "anchor": "Titel", "text": "Untertitel A\nUntertitel B"},
        {"action": "insert", "anchor": "Inhalt", "text": "Vorher.", "position": "before"},
    )
    assert _resolved(doc, accept=True) == ["Titel", "Untertitel A", "Untertitel B", "Vorher.", "Inhalt."]
    assert _resolved(doc, accept=False) == ["Titel", "Inhalt."]
    # After a heading comes body text, styled like the paragraph that follows the heading.
    assert [p.style.name for p in doc.paragraphs[:3]] == ["Heading 1", "Normal", "Normal"]


def test_insert_into_a_list_strips_markdown_list_markers():
    doc = Document()
    doc.add_paragraph("Punkt eins", style="List Bullet")
    _apply(doc, {"action": "insert", "anchor": "Punkt eins", "text": "- Punkt zwei\n- Punkt **drei**"})
    assert _resolved(doc, accept=True) == ["Punkt eins", "Punkt zwei", "Punkt drei"]
    third = doc.element.body.findall(_q("p"))[2]
    assert third.find(f".//{_q('b')}") is not None


def test_delete_paragraph_is_tracked():
    doc = _doc("Behalten.", "Weg damit.", "Auch behalten.")
    _apply(doc, {"action": "delete_paragraph", "find": "Weg damit"})
    assert _resolved(doc, accept=True) == ["Behalten.", "Auch behalten."]
    assert _resolved(doc, accept=False) == ["Behalten.", "Weg damit.", "Auch behalten."]


def test_untracked_mode_edits_directly():
    doc = _doc("Alt bleibt alt.", "Löschen.", "Ende.")
    _apply(
        doc,
        {"action": "replace", "find": "Alt bleibt alt", "replace": "Neu"},
        {"action": "delete_paragraph", "find": "Löschen"},
        tracked=False,
    )
    assert _texts(doc) == ["Neu.", "Ende."]
    assert doc.element.body.find(f".//{_q('ins')}") is None
    assert doc.element.body.find(f".//{_q('del')}") is None


def test_comment_only_edit():
    doc = _doc("Diese Zahl ist unklar: 42.")
    _apply(doc, {"action": "comment", "find": "42", "comment": "Quelle angeben"})
    assert _texts(doc) == ["Diese Zahl ist unklar: 42."]
    assert [c.text for c in doc.comments] == ["Quelle angeben"]
    assert doc.element.body.find(f".//{_q('commentRangeStart')}") is not None


def test_second_round_can_edit_text_inserted_in_the_first():
    doc = _doc("Die Frist beträgt 30 Tage.")
    _apply(doc, {"action": "replace", "find": "30 Tage", "replace": "60 Tage"})
    _apply(doc, {"action": "replace", "find": "60 Tage", "replace": "90 Tage"})
    assert _resolved(doc, accept=True) == ["Die Frist beträgt 90 Tage."]
    assert _resolved(doc, accept=False) == ["Die Frist beträgt 30 Tage."]
    assert all(i.find(f".//{_q('del')}") is None for i in doc.element.body.iter(_q("ins")))


def test_revision_ids_are_unique():
    doc = _doc("a b c d.")
    _apply(
        doc,
        {"action": "replace", "find": "a", "replace": "A"},
        {"action": "replace", "find": "c", "replace": "C"},
        {"action": "insert", "anchor": "d.", "text": "neu"},
    )
    ids = [el.get(_q("id")) for tag in ("ins", "del") for el in doc.element.body.iter(_q(tag))]
    assert len(ids) == len(set(ids)) >= 5


def test_document_text_numbers_paragraphs_and_marks_tables():
    doc = Document()
    doc.add_paragraph("Titel", style="Heading 1")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Zelle"
    text = tool.document_text(doc, 10000)
    assert "(Heading1) Titel" in text
    assert "| Zelle" in text


def test_an_empty_table_cell_is_shown_and_a_rewrite_fills_it():
    # A form: question left, empty answer cell right (the § 8 checklist's shape).
    doc = Document()
    doc.add_paragraph("Checkliste")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "1. Was ist der Inhalt der Vorlage?"
    table.cell(1, 0).text = "2. Was ist die Rechtsgrundlage?"
    table.cell(1, 1).text = "schon beantwortet"
    doc.add_paragraph("")  # an empty paragraph outside a table stays hidden
    text = tool.document_text(doc, 10000)
    assert text.splitlines() == [
        "[1] Checkliste",
        "[2] | 1. Was ist der Inhalt der Vorlage?",
        "[3] | (leeres Feld)",
        "[4] | 2. Was ist die Rechtsgrundlage?",
        "[5] | schon beantwortet",
    ]

    _summary, errors, _report = tool.apply_edits(
        doc, [{"action": "rewrite", "paragraph": 3, "text": "Erfüllt. Ratschlag, Abschnitt 2."}], "Bebbi", True
    )
    assert errors == []
    assert "[3] | Erfüllt. Ratschlag, Abschnitt 2." in tool.document_text(doc, 10000)
    assert doc.tables[0].cell(0, 1)._tc.find(f".//{_q('ins')}") is not None  # a tracked change


def test_change_report_shows_before_and_after_with_new_numbers():
    doc = _doc("Einleitung.", "Die Frist beträgt 30 Tage.", "Streichen.", "Schluss.")
    _summary, errors, report = tool.apply_edits(
        doc,
        [
            {"action": "replace", "find": "30 Tage", "replace": "60 Tage"},
            {"action": "delete_paragraph", "paragraph": 3},
            {"action": "insert", "paragraph": 4, "text": "Nachtrag."},
            {"action": "comment", "find": "Einleitung", "comment": "Quelle?"},
        ],
        "Bebbi Bot",
        True,
    )
    assert errors == []
    assert tool.change_report(doc, report).split("\n") == [
        "[2] vorher: «Die Frist beträgt 30 Tage.»",
        "    nachher: «Die Frist beträgt 60 Tage.»",
        "[1] kommentiert, Text unverändert: «Einleitung.»",
        "[3] gelöscht: «Streichen.»",
        "[5] neu: «Nachtrag.»",
    ]


def test_change_report_after_untracked_delete():
    doc = _doc("Weg.", "Bleibt.")
    _summary, _errors, report = tool.apply_edits(doc, [{"action": "delete_paragraph", "paragraph": 1}], "B", False)
    assert tool.change_report(doc, report) == "[-] gelöscht: «Weg.»"


def test_rewrite_tracks_only_the_changed_words_and_keeps_formatting():
    doc = _doc([("Der Antrag ", False), ("muss", True), (" bis Ende März schriftlich eingereicht werden.", False)])
    original = _texts(doc)
    _apply(
        doc,
        {
            "action": "rewrite",
            "paragraph": 1,
            "text": "Der Antrag muss bis Ende April elektronisch eingereicht werden.",
        },
    )
    assert _resolved(doc, accept=True) == ["Der Antrag muss bis Ende April elektronisch eingereicht werden."]
    assert _resolved(doc, accept=False) == original
    body = doc.element.body
    deleted = ["".join(t.text for t in d.iter(_q("delText"))) for d in body.iter(_q("del"))]
    inserted = ["".join(t.text for t in i.iter(_q("t"))) for i in body.iter(_q("ins"))]
    # "März schriftlich" -> "April elektronisch" is one change: only a space separated the two words
    assert deleted == ["März schriftlich"] and inserted == ["April elektronisch"]
    bold = [
        r
        for r in body.iter(_q("r"))
        if r.find(f"{_q('rPr')}/{_q('b')}") is not None and r.find(f"{_q('rPr')}/{_q('b')}").get(_q("val")) != "0"
    ]
    assert ["".join(t.text for t in r.iter(_q("t"))) for r in bold] == ["muss"]


@pytest.mark.parametrize(
    "new",
    [
        "Neu: Die Sitzung beginnt um 9 Uhr.",
        "Die Sitzung beginnt pünktlich um 9 Uhr.",
        "Die Sitzung beginnt um 9 Uhr. Bitte.",
    ],
)
def test_rewrite_inserts_at_start_middle_and_end(new):
    doc = _doc("Die Sitzung beginnt um 9 Uhr.")
    _apply(doc, {"action": "rewrite", "paragraph": 1, "text": new})
    assert _resolved(doc, accept=True) == [new]
    assert _resolved(doc, accept=False) == ["Die Sitzung beginnt um 9 Uhr."]
    assert doc.element.body.find(f".//{_q('del')}") is None


def test_rewrite_keeps_typographic_quotes_and_reports_no_change():
    doc = _doc("Das \u00abGesetz\u00bb gilt.")
    summary, errors, report = tool.apply_edits(
        doc, [{"action": "rewrite", "paragraph": 1, "text": 'Das "Gesetz" gilt.'}], "B", True
    )
    assert errors == [] and report == []
    assert summary[0].startswith("unverändert")


def test_rewrite_rejects_several_paragraphs_and_bad_numbers():
    doc = _doc("Eins.")
    _summary, errors, _report = tool.apply_edits(
        doc,
        [
            {"action": "rewrite", "paragraph": 1, "text": "Eins.\nZwei."},
            {"action": "rewrite", "paragraph": 7, "text": "x"},
            {"action": "rewrite", "paragraph": "zwölf", "text": "x"},
        ],
        "B",
        True,
    )
    assert "one paragraph" in errors[0] and "does not exist" in errors[1] and "paragraph number" in errors[2]


def test_edits_are_matched_against_the_original_not_each_other():
    doc = _doc("Die Frist beträgt 30 Tage.")
    # Edit 2 still finds "30 Tage" in the original, so the order of edits does not matter
    # and an edit cannot target the result of another.
    _summary, errors, _report = tool.apply_edits(
        doc,
        [
            {"action": "replace", "find": "Frist", "replace": "Zahlungsfrist"},
            {"action": "replace", "find": "30 Tage", "replace": "60 Tage"},
        ],
        "B",
        True,
    )
    assert errors == []
    assert _resolved(doc, accept=True) == ["Die Zahlungsfrist beträgt 60 Tage."]


def test_overlapping_edits_are_rejected():
    doc = _doc("Die Frist beträgt 30 Tage.", "Zweiter Absatz.")
    _summary, errors, _report = tool.apply_edits(
        doc,
        [
            {"action": "replace", "find": "beträgt 30", "replace": "beträgt 60"},
            {"action": "replace", "find": "30 Tage", "replace": "60 Tage"},
            {"action": "rewrite", "paragraph": 2, "text": "Neuer zweiter Absatz."},
            {"action": "delete_paragraph", "paragraph": 2},
        ],
        "B",
        True,
    )
    assert errors == [
        "edits 1 and 2 change the same text; merge them into one edit",
        "edits 3 and 4 change the same text; merge them into one edit",
    ]


@pytest.mark.parametrize(
    "raw",
    [
        '[{"oldText": "alt", "newText": "neu"}]',
        {"old_string": "alt", "new_string": "neu"},
        {"edits": [{"type": "replace", "search": "alt", "replacement": "neu"}]},
        ['{"find": "alt", "replace": "neu"}'],
    ],
)
def test_coerce_edits_accepts_what_models_send(raw):
    assert tool.coerce_edits(raw) == [{"action": "replace", "find": "alt", "replace": "neu"}] or tool.coerce_edits(
        raw
    ) == [{"find": "alt", "replace": "neu"}]


def test_coerce_edits_infers_rewrite_and_insert():
    assert tool.coerce_edits([{"paragraph": "[3]", "text": "x"}])[0]["action"] == "rewrite"
    assert tool.coerce_edits([{"anchor": "a", "text": "x"}])[0]["action"] == "insert"
    with pytest.raises(tool.EditError):
        tool.coerce_edits("kein json")


def test_self_check_catches_an_untracked_change():
    doc = _doc("Die Frist beträgt 30 Tage.")
    original = deepcopy(doc.element.body)
    _apply(doc, {"action": "replace", "find": "30", "replace": "60"})
    buf = io.BytesIO()
    doc.save(buf)
    assert tool._self_check(doc, original, buf.getvalue(), True) == ""
    # a change that bypasses the tracked-change marks
    next(doc.element.body.iter(_q("t"))).text = "Der"
    buf = io.BytesIO()
    doc.save(buf)
    assert "does not restore the original" in tool._self_check(doc, original, buf.getvalue(), True)


def test_replace_all_occurrences_even_when_the_replacement_contains_the_search_text():
    doc = _doc("Projekt X startet. Projekt X endet.", "Kein Treffer.", "Über Projekt X.")
    summary = _apply(doc, {"action": "replace", "find": "Projekt X", "replace": "Projekt X AG", "all": True})
    assert _resolved(doc, accept=True) == [
        "Projekt X AG startet. Projekt X AG endet.",
        "Kein Treffer.",
        "Über Projekt X AG.",
    ]
    assert _resolved(doc, accept=False) == ["Projekt X startet. Projekt X endet.", "Kein Treffer.", "Über Projekt X."]
    assert "3" in summary[0]


def test_text_box_fallback_copy_is_not_searched():
    from docx.oxml import parse_xml

    doc = _doc("Vor dem Kasten.")
    box = parse_xml(
        f'<w:r xmlns:w="{W}" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
        '<mc:AlternateContent><mc:Choice Requires="wps"><w:drawing><w:txbxContent>'
        "<w:p><w:r><w:t>Text im Kasten</w:t></w:r></w:p></w:txbxContent></w:drawing></mc:Choice>"
        "<mc:Fallback><w:pict><w:txbxContent><w:p><w:r><w:t>Text im Kasten</w:t></w:r></w:p>"
        "</w:txbxContent></w:pict></mc:Fallback></mc:AlternateContent></w:r>"
    )
    doc.paragraphs[0]._p.append(box)
    _apply(doc, {"action": "replace", "find": "Text im Kasten", "replace": "Neuer Text"})
    assert "Neuer Text" in tool.document_text(doc, 10000)


@pytest.mark.parametrize(
    "second",
    [
        {"action": "replace", "find": "60", "replace": "30"},
        {"action": "rewrite", "paragraph": 1, "text": "Die Frist beträgt 30 Tage."},
    ],
)
def test_undoing_an_own_change_removes_both_marks(second):
    doc = _doc("Die Frist beträgt 30 Tage.")
    _apply(doc, {"action": "replace", "find": "30", "replace": "60", "comment": "Frist verlängert"})
    _apply(doc, second)
    body = doc.element.body
    assert body.find(f".//{_q('ins')}") is None and body.find(f".//{_q('del')}") is None
    assert _texts(doc) == ["Die Frist beträgt 30 Tage."]


def _raw_doc(inner_xml: str, *more: str) -> Document:
    """A document whose first paragraph is the given paragraph content XML."""
    from docx.oxml import parse_xml

    doc = _doc(*more) if more else Document()
    doc.element.body.insert(0, parse_xml(f'<w:p xmlns:w="{W}">{inner_xml}</w:p>'))
    return doc


def _reopen(doc) -> Document:
    buf = io.BytesIO()
    doc.save(buf)
    return Document(io.BytesIO(buf.getvalue()))


def _checked(doc, edits, tracked=True):
    """Apply edits, then run the tool's own self-check on the result."""
    original = deepcopy(doc.element.body)
    _summary, errors, _report = tool.apply_edits(doc, edits, "Bebbi Bot", tracked)
    assert errors == []
    buf = io.BytesIO()
    doc.save(buf)
    assert tool._self_check(doc, original, buf.getvalue(), tracked) == ""


@pytest.mark.parametrize("tracked", [True, False])
@pytest.mark.parametrize(
    "second",
    [
        {
            "action": "rewrite",
            "paragraph": 1,
            "text": "Wir bitten Sie höflich, das vollständige Antragsformular bis Ende Monat einzureichen.",
        },
        {"action": "replace", "find": "ausgefüllte", "replace": "vollständige"},
    ],
)
def test_editing_a_word_in_the_middle_of_a_pending_insertion_keeps_word_order(tracked, second):
    doc = _doc("Wir bitten Sie, das Formular bis Ende Monat einzureichen.")
    _apply(
        doc,
        {
            "action": "rewrite",
            "paragraph": 1,
            "text": "Wir bitten Sie höflich, das ausgefüllte Antragsformular bis Ende Monat einzureichen.",
        },
    )
    doc = _reopen(doc)
    _checked(doc, [second], tracked)
    expected = "Wir bitten Sie höflich, das vollständige Antragsformular bis Ende Monat einzureichen."
    assert tool._paragraph_text(tool._paragraphs(doc)[0]) == expected
    assert _resolved(doc, accept=True) == [expected]
    if tracked:
        assert tool.rejected_text(doc.element.body) == ["Wir bitten Sie, das Formular bis Ende Monat einzureichen."]


def test_replacing_inside_an_own_insertion_splits_it_with_fresh_ids():
    doc = _doc("Die Frist ist 30 Tage.")
    _apply(doc, {"action": "replace", "find": "30 Tage", "replace": "sechzig volle Tage"})
    _checked(doc, [{"action": "replace", "find": "volle", "replace": "ganze"}])
    assert _resolved(doc, accept=True) == ["Die Frist ist sechzig ganze Tage."]
    ids = [el.get(_q("id")) for tag in ("ins", "del") for el in doc.element.body.iter(_q(tag))]
    assert len(ids) == len(set(ids))


SDT = (
    '<w:r><w:t xml:space="preserve">Sehr geehrte </w:t></w:r><w:sdt><w:sdtPr><w:alias w:val="Name"/></w:sdtPr>'
    "<w:sdtContent><w:r><w:t>Frau Muster</w:t></w:r></w:sdtContent></w:sdt><w:r><w:t>, vielen Dank.</w:t></w:r>"
)
FIELD = (
    '<w:r><w:t xml:space="preserve">Stand vom </w:t></w:r><w:fldSimple w:instr=" DATE "><w:r><w:t>01.03.2026</w:t>'
    "</w:r></w:fldSimple><w:r><w:t>, gültig bis Ende Jahr.</w:t></w:r>"
)
SMART = (
    '<w:r><w:t xml:space="preserve">Treffpunkt in </w:t></w:r><w:smartTag w:uri="urn:x" w:element="place">'
    "<w:r><w:t>Basel</w:t></w:r></w:smartTag><w:r><w:t> am Rhein.</w:t></w:r>"
)


@pytest.mark.parametrize("tracked", [True, False])
@pytest.mark.parametrize(
    "xml,before,after",
    [
        (SDT, "Sehr geehrte Frau Muster, vielen Dank.", "Sehr geehrte Frau Muster, herzlichen Dank."),
        (FIELD, "Stand vom 01.03.2026, gültig bis Ende Jahr.", "Stand vom 01.03.2026, gültig bis Ende Juni."),
        (SMART, "Treffpunkt in Basel am Rhein.", "Treffpunkt in Basel an der Rheinpromenade."),
    ],
)
def test_text_in_content_controls_fields_and_smart_tags_is_read_and_kept_once(tracked, xml, before, after):
    doc = _raw_doc(xml)
    assert tool.document_text(doc, 1000).splitlines()[0] == f"[1] {before}"
    _checked(doc, [{"action": "rewrite", "paragraph": 1, "text": after}], tracked)
    assert tool._paragraph_text(tool._paragraphs(doc)[0]) == after
    assert _resolved(doc, accept=True)[0] == after
    assert _resolved(doc, accept=False)[0] == (before if tracked else after)


def test_editing_a_content_control_text_works():
    doc = _raw_doc(SDT)
    _checked(doc, [{"action": "replace", "find": "Frau Muster", "replace": "Herr Beispiel"}])
    assert _resolved(doc, accept=True)[0] == "Sehr geehrte Herr Beispiel, vielen Dank."
    # The change stays inside the content control.
    content = doc.element.body.find(f".//{_q('sdtContent')}")
    assert content.find(_q("ins")) is not None and content.find(_q("del")) is not None


@pytest.mark.parametrize(
    "edit",
    [
        {"action": "replace", "find": "01.03.2026", "replace": "02.03.2026"},
        {"action": "rewrite", "paragraph": 1, "text": "Stand vom 02.03.2026, gültig bis Ende Jahr."},
    ],
)
def test_text_of_a_simple_field_cannot_be_edited(edit):
    doc = _raw_doc(FIELD)
    _summary, errors, _report = tool.apply_edits(doc, [edit], "B", True)
    assert errors and "Word field" in errors[0]


def test_insert_after_a_heading_takes_the_body_text_style():
    doc = Document()
    doc.add_paragraph("Kapitel", style="Heading 2")
    doc.add_paragraph("Text des Kapitels.", style="Body Text")
    doc.add_paragraph("Punkt", style="List Bullet")
    _apply(
        doc,
        {"action": "insert", "paragraph": 1, "text": "Einleitender Satz."},
        {"action": "insert", "paragraph": 3, "text": "Noch ein Punkt"},
    )
    styles = [(tool._paragraph_text(p._p), p.style.name) for p in doc.paragraphs]
    assert styles == [
        ("Kapitel", "Heading 2"),
        ("Einleitender Satz.", "Body Text"),
        ("Text des Kapitels.", "Body Text"),
        ("Punkt", "List Bullet"),
        ("Noch ein Punkt", "List Bullet"),
    ]


def test_insert_after_a_heading_without_body_text_uses_normal():
    doc = Document()
    doc.add_paragraph("Kapitel", style="Heading 1")
    doc.add_paragraph("Nächstes Kapitel", style="Heading 1")
    _apply(doc, {"action": "insert", "paragraph": 1, "text": "Neu."})
    assert [p.style.name for p in doc.paragraphs] == ["Heading 1", "Normal", "Heading 1"]


@pytest.mark.parametrize("tracked", [True, False])
@pytest.mark.parametrize("position", ["after", "before"])
def test_delete_and_insert_at_the_same_paragraph_keeps_the_insert(tracked, position):
    doc = _doc("Eins.", "Zwei.", "Drei.")
    _apply(
        doc,
        {"action": "delete_paragraph", "paragraph": 2},
        {"action": "insert", "paragraph": 2, "text": "Neu.", "position": position},
        tracked=tracked,
    )
    assert _resolved(doc, accept=True) == ["Eins.", "Neu.", "Drei."]


def test_delete_and_insert_after_the_last_paragraph_keeps_the_insert():
    doc = _doc("Eins.", "Zwei.")
    _apply(
        doc,
        {"action": "delete_paragraph", "paragraph": 2},
        {"action": "insert", "paragraph": 2, "text": "Neu."},
        tracked=False,
    )
    assert _texts(doc) == ["Eins.", "Neu."]


FOOTNOTE = (
    '<w:r><w:t xml:space="preserve">Der Bericht wurde 2024 publiziert</w:t></w:r><w:r><w:rPr>'
    '<w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteReference w:id="1"/></w:r>'
    '<w:r><w:t xml:space="preserve"> und breit diskutiert.</w:t></w:r>'
)


@pytest.mark.parametrize(
    "text",
    [
        "Der Bericht wurde 2025 publiziert[Fussnote] und breit diskutiert.",
        "Der Bericht wurde 2025 publiziert [Fussnote] und breit diskutiert.",
        "Der Bericht wurde 2025 publiziert[Bild/Objekt] und breit diskutiert.",
    ],
)
def test_rewrite_of_a_paragraph_with_a_footnote_keeps_the_reference(text):
    doc = _raw_doc(FOOTNOTE)
    assert tool.document_text(doc, 1000).splitlines()[0] == (
        "[1] Der Bericht wurde 2024 publiziert[Fussnote] und breit diskutiert."
    )
    _checked(doc, [{"action": "rewrite", "paragraph": 1, "text": text}])
    assert tool.document_text(doc, 1000).splitlines()[0] == (
        "[1] Der Bericht wurde 2025 publiziert[Fussnote] und breit diskutiert."
    )
    assert len(list(doc.element.body.iter(_q("footnoteReference")))) == 1


def test_rewrite_that_drops_a_footnote_is_refused():
    doc = _raw_doc(FOOTNOTE)
    _summary, errors, _report = tool.apply_edits(
        doc,
        [{"action": "rewrite", "paragraph": 1, "text": "Der Bericht wurde 2025 publiziert und breit diskutiert."}],
        "B",
        True,
    )
    assert errors and "[Fussnote]" in errors[0]


FOREIGN = (
    '<w:r><w:t xml:space="preserve">Die Frist ist </w:t></w:r><w:ins w:id="1" w:author="Anna Muster" '
    'w:date="2026-01-01T00:00:00Z"><w:r><w:t>neu 30 Tage</w:t></w:r></w:ins><w:r><w:t>.</w:t></w:r>'
)


def test_text_in_a_colleagues_insertion_is_deleted_as_a_tracked_change():
    doc = _raw_doc(FOREIGN)
    _checked(doc, [{"action": "rewrite", "paragraph": 1, "text": "Die Frist ist neu 60 Tage."}])
    assert _resolved(doc, accept=True) == ["Die Frist ist neu 60 Tage."]
    assert tool.rejected_text(doc.element.body) == ["Die Frist ist ."]
    foreign = [i for i in doc.element.body.iter(_q("ins")) if i.get(_q("author")) == "Anna Muster"]
    nested = [d for i in foreign for d in i.iter(_q("del"))]
    assert ["".join(t.text for t in d.iter(_q("delText"))) for d in nested] == ["30"]
    assert all(d.get(_q("author")) == "Bebbi Bot" for d in nested)
    assert "neu 60 Tage" in tool.document_text(doc, 1000)


def test_undo_does_not_remove_a_colleagues_changes():
    xml = (
        '<w:r><w:t xml:space="preserve">Die Frist ist </w:t></w:r><w:del w:id="1" w:author="Anna Muster" '
        'w:date="2026-01-01T00:00:00Z"><w:r><w:delText>30</w:delText></w:r></w:del><w:ins w:id="2" '
        'w:author="Anna Muster" w:date="2026-01-01T00:00:00Z"><w:r><w:t>60</w:t></w:r></w:ins>'
        '<w:r><w:t xml:space="preserve"> Tage.</w:t></w:r>'
    )
    doc = _raw_doc(xml)
    _checked(doc, [{"action": "replace", "find": "60", "replace": "30"}])
    authors = {el.get(_q("author")) for tag in ("ins", "del") for el in doc.element.body.iter(_q(tag))}
    assert authors == {"Anna Muster", "Bebbi Bot"}
    assert _resolved(doc, accept=True) == ["Die Frist ist 30 Tage."]
