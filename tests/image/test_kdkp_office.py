"""Markdown to Word, PowerPoint and PDF in the Kanton Basel-Stadt templates (kdkp_office)."""

import datetime
import io

import pytest
from docx import Document
from docx.oxml.ns import qn
from openpyxl import load_workbook
from pptx import Presentation

from kdkp_office import markdown_to_docx, markdown_to_pptx, md, xlsx_table
from tests.conftest import needs_libreoffice
from tests.tool_loader import load_tool

FILES_TOOL = load_tool("files_tool")


def _docx(markdown: str, title=None):
    return Document(io.BytesIO(markdown_to_docx(markdown, title)))


def _pptx(markdown: str, title=None, subtitle=None):
    return Presentation(io.BytesIO(markdown_to_pptx(markdown, title, subtitle)))


def _with_text(doc):
    return [p for p in doc.paragraphs if p.text]


def _num(p):
    numpr = p._p.pPr.find(qn("w:numPr")) if p._p.pPr is not None else None
    if numpr is None:
        return None, None
    ilvl, num_id = numpr.find(qn("w:ilvl")), numpr.find(qn("w:numId"))
    return (
        None if ilvl is None else int(ilvl.get(qn("w:val"))),
        None if num_id is None else num_id.get(qn("w:val")),
    )


# ── markdown ────────────────────────────────────────────────────────────────


def test_normalize_unwraps_a_markdown_fence_and_escaped_line_breaks():
    assert md.normalize("```markdown\n# A\n\nText\n```") == "# A\n\nText"
    assert md.normalize("# A\\n\\n- b") == "# A\n\n- b"
    # Real line breaks win: a literal backslash-n in code stays.
    assert md.normalize('# A\n\nprint("\\n")') == '# A\n\nprint("\\n")'


def test_runs_carry_inline_formatting():
    inline = md.inline_of(md.parse("**fett** *kursiv* ~~weg~~ `x` [Link](https://bs.ch)").children[0])
    runs = [r for r in md.runs(inline) if r.text.strip()]
    assert [(r.text, r.bold, r.italic, r.strike, r.code, r.href) for r in runs] == [
        ("fett", True, False, False, False, None),
        ("kursiv", False, True, False, False, None),
        ("weg", False, False, True, False, None),
        ("x", False, False, False, True, None),
        ("Link", False, False, False, False, "https://bs.ch"),
    ]


def test_table_pads_short_rows_and_reads_alignment():
    table = md.table(md.parse("| a | b |\n|:--|--:|\n| 1 |\n").children[0])
    assert table.align == ["left", "right"]
    assert [[md_text(c) for c in row] for row in table.rows] == [["1", ""]]


def md_text(runs):
    return "".join(r.text for r in runs)


# ── Word ────────────────────────────────────────────────────────────────────


def test_word_uses_the_template_styles():
    doc = _docx("# Bericht\n\nText mit **fett**.\n\n## Ziele\n\n- eins\n  - tiefer\n\n1. erster\n2. zweiter\n")
    styles = [(p.style.name, p.text) for p in doc.paragraphs if p.text]
    assert styles == [
        ("Title", "Bericht"),
        ("Normal", "Text mit fett."),
        ("Heading 1", "Ziele"),
        ("ListWithBullets", "eins"),
        ("ListWithBullets", "tiefer"),
        ("ListWithNumbers", "erster"),
        ("ListWithNumbers", "zweiter"),
    ]
    assert any(r.bold for r in _with_text(doc)[1].runs if r.text == "fett")
    assert doc.core_properties.title == "Bericht"


def test_word_keeps_the_logo_header_and_drops_the_oneoffixx_placeholders():
    doc = _docx("Text")
    xml = "".join(
        part.blob.decode("utf-8", "ignore") for part in doc.part.package.iter_parts() if "header" in str(part.partname)
    )
    assert "Contactperson" not in xml and "Department1" not in xml and "DOCPROPERTY" not in xml
    assert "<w:drawing>" in xml or "<w:drawing " in xml


def test_word_shifts_headings_so_the_highest_level_is_heading_1():
    doc = _docx("## Eins\n\n### Eins.Eins\n\n## Zwei", title="Titel")
    assert [(p.style.name, p.text) for p in doc.paragraphs if p.text] == [
        ("Title", "Titel"),
        ("Heading 1", "Eins"),
        ("Heading 2", "Eins.Eins"),
        ("Heading 1", "Zwei"),
    ]


def test_word_keeps_several_top_level_headings_as_headings():
    doc = _docx("# Eins\n\n# Zwei")
    assert [p.style.name for p in doc.paragraphs if p.text] == ["Heading 1", "Heading 1"]


def test_word_nested_list_levels_and_restarted_numbering():
    doc = _docx("1. a\n2. b\n\nZwischentext\n\n1. c\n   - d\n")
    items = {p.text: _num(p) for p in doc.paragraphs if p.text}
    assert items["a"][0] == 0 and items["d"][0] == 1
    # Each numbered list counts from 1 on its own numbering instance.
    assert items["a"][1] == items["b"][1] != items["c"][1]


def test_word_table_header_is_bold_and_columns_aligned():
    doc = _docx("| Bereich | Betrag |\n|---|--:|\n| Personal | 1'000 |\n")
    table = doc.tables[-1]  # The template starts with a spacer table.
    assert table.style.name == "Table Grid"
    assert [c.text for c in table.rows[0].cells] == ["Bereich", "Betrag"]
    assert all(r.bold for r in table.rows[0].cells[0].paragraphs[0].runs)
    assert table.rows[1].cells[1].paragraphs[0].alignment == 2  # right


def test_word_file_does_not_carry_the_template_authors_name():
    props = _docx("Text", "Titel").core_properties
    assert (props.author, props.last_modified_by) == ("", "")


def test_word_links_are_real_hyperlinks():
    doc = _docx("Siehe [bs.ch](https://www.bs.ch).")
    assert _with_text(doc)[0]._p.find(qn("w:hyperlink")) is not None
    assert [r.target_ref for r in doc.part.rels.values() if r.is_external] == ["https://www.bs.ch"]


# ── PowerPoint ──────────────────────────────────────────────────────────────


def _texts(slide):
    return [s.text_frame.text for s in slide.shapes if s.has_text_frame and s.text_frame.text]


def test_pptx_title_slide_then_one_slide_per_heading():
    prs = _pptx("# Deck\n\nUntertitel\n\n## Eins\n\n- a\n- b\n\n## Zwei\n\nText")
    slides = list(prs.slides)
    assert len(slides) == 3
    assert "Deck\nUntertitel" in _texts(slides[0])
    assert slides[1].shapes.title.text == "Eins"
    assert slides[2].shapes.title.text == "Zwei"
    # The template's example slides are gone.
    assert not any("Outline Level" in t or "Layout «" in t for s in slides for t in _texts(s))


def test_pptx_levels_follow_the_master_bullets():
    prs = _pptx("## Folie\n\nText\n\n- Punkt\n  - Unterpunkt\n\n1. Nummer\n", title="Deck")
    body = next(s for s in prs.slides[1].placeholders if s.placeholder_format.idx not in (0,))
    levels = [(p.text, p.level) for p in body.text_frame.paragraphs]
    assert levels == [("Text", 0), ("Punkt", 1), ("Unterpunkt", 3), ("Nummer", 1)]
    numbered = body.text_frame.paragraphs[3]._p.pPr
    assert numbered.find(qn("a:buAutoNum")) is not None


def test_pptx_table_slide_keeps_its_text_above_the_table():
    prs = _pptx("## Zahlen\n\nVergleich:\n\n| a | b |\n|---|--:|\n| 1 | 2 |\n")
    slide = prs.slides[0]
    tables = [s for s in slide.shapes if s.has_table]
    assert len(tables) == 1 and tables[0].table.cell(1, 1).text == "2"
    body = next(s for s in slide.placeholders if s.has_text_frame and s.text_frame.text == "Vergleich:")
    assert body.top + body.height <= tables[0].top
    assert body.left > 0


def test_pptx_heading_without_content_is_a_section_slide_and_hr_splits():
    prs = _pptx("## Teil 1\n\n## Inhalt\n\nText\n\n---\n\nMehr Text")
    slides = list(prs.slides)
    assert len(slides) == 3
    assert slides[0].slide_layout.name.startswith("Abschnitts")
    assert "Teil 1" in _texts(slides[0])
    assert "Mehr Text" in _texts(slides[2])


def test_pptx_content_slides_have_date_footer_and_number():
    prs = _pptx("## Eins\n\nText", title="Mein Deck")
    texts = _texts(prs.slides[1])
    assert datetime.date.today().strftime("%d.%m.%Y") in texts
    assert "Mein Deck" in texts
    assert any(t.endswith("2") for t in texts)


def test_pptx_shrinks_text_that_does_not_fit():
    bullets = "\n".join(f"- Punkt {i} mit einem recht langen Satz, der mehr als eine Zeile braucht" for i in range(14))
    prs = _pptx(f"## Viel\n\n{bullets}")
    body = next(s for s in prs.slides[0].placeholders if s.placeholder_format.idx != 0 and s.text_frame.text)
    autofit = body.text_frame._txBody.bodyPr.find(qn("a:normAutofit"))
    assert autofit is not None and int(autofit.get("fontScale")) < 100000


# ── Excel ───────────────────────────────────────────────────────────────────

xlsx_tool = xlsx_table


@pytest.mark.parametrize(
    ("given", "value", "fmt"),
    [
        ("1'250", 1250, "#,##0"),
        ("12.5", 12.5, "#,##0.00"),
        ("12,5", 12.5, "#,##0.00"),
        ("15 %", 0.15, "0%"),
        ("2026-10-15", datetime.date(2026, 10, 15), "DD.MM.YYYY"),
        ("15.10.2026", datetime.date(2026, 10, 15), "DD.MM.YYYY"),
        ("0041", "0041", None),
        ("1,250", "1,250", None),
        ("31.02.2026", "31.02.2026", None),
        ("=SUM(A1:A2)", "=SUM(A1:A2)", None),
        (7, 7, "#,##0"),
        (True, True, None),
        ("1200", 1200, "#,##0"),
        ("0.35", 0.35, "#,##0.00"),
        ("-5", -5, "#,##0"),
        ("+3", 3, "#,##0"),
        ("1e3", 1000, "#,##0"),
        ("2.5E-1", 0.25, "#,##0.00"),
        ("1'200", 1200, "#,##0"),
        ("1\u2019200", 1200, "#,##0"),
        ("1 200", 1200, "#,##0"),
        ("12\u00a0345\u00a0678", 12345678, "#,##0"),
        ("1\u202f200,50", 1200.5, "#,##0.00"),
        ("1.234,56", 1234.56, "#,##0.00"),
        ("  12 ", 12, "#,##0"),
        ("1 20", "1 20", None),
        ("12 3456", "12 3456", None),
        ("007", "007", None),
        ("-0041", "-0041", None),
        ("01e3", "01e3", None),
        ("NaN", "NaN", None),
        ("inf", "inf", None),
        ("1_000", "1_000", None),
        ("\u0661\u0662", "\u0661\u0662", None),  # Arabic-Indic digits
        ("=1200", "=1200", None),
        ("= 5", "= 5", None),
        ("12 Franken", "12 Franken", None),
    ],
)
def test_cell_value(given, value, fmt):
    assert xlsx_tool.cell_value(given) == (value, fmt)


def test_identifier_columns_keep_text():
    assert xlsx_tool.cell_value("4051", identifier_column=True) == ("4051", None)
    assert xlsx_tool.cell_value("4051") == (4051, "#,##0")


def test_workbook_coerces_strings_and_keeps_identifier_columns_text():
    rows = [
        ["Basel", "4051", "1200", "0.35", "0041 61 267 00 00", "=SUM(C2:C2)"],
        ["Bern", "3003", "1'300", "-5", "x", "1e3"],
    ]
    headers = ["Ort", "PLZ", "Betrag", "Quote", "Tel", "Formel"]
    ws = load_workbook(io.BytesIO(xlsx_tool.build_workbook(rows, headers, "T"))).active

    assert [c.value for c in ws[2]] == ["Basel", "4051", 1200, 0.35, "0041 61 267 00 00", "=SUM(C2:C2)"]
    assert [c.value for c in ws[3]] == ["Bern", "3003", 1300, -5, "x", 1000]
    assert ws["C2"].data_type == "n" and ws["B2"].data_type == "s"


def test_rows_sent_as_a_json_string_are_read():
    ws = load_workbook(io.BytesIO(xlsx_tool.build_workbook('[["a", "1200"], ["b", "3"]]', ["K", "W"], "T"))).active

    assert [c.value for c in ws[2]] == ["a", 1200]


def test_workbook_is_an_excel_table_with_frozen_header():
    data = xlsx_tool.build_workbook([["Personal", "1'000", "2026-01-01"]], ["Bereich", "bereich", None], "Budget/2027")
    ws = load_workbook(io.BytesIO(data)).active
    assert ws.title == "Budget-2027"
    assert [c.value for c in ws[1]] == ["Bereich", "bereich (2)", "Spalte 3"]
    assert ws["B2"].value == 1000 and ws["B2"].number_format == "#,##0"
    assert ws["C2"].number_format == "DD.MM.YYYY"
    assert ws.freeze_panes == "A2"
    assert list(ws.tables) == ["Daten"] and ws.tables["Daten"].ref == "A1:C2"


def test_workbook_without_headers_has_no_table():
    ws = load_workbook(io.BytesIO(xlsx_tool.build_workbook([[1, 2]]))).active
    assert not ws.tables and ws["A1"].value == 1


# ── LaTeX math and loose bold (DCC-BS/Feedback#345) ─────────────────────────


def _inline_runs(markdown: str) -> list[md.Run]:
    return md.runs(md.inline_of(md.parse(markdown).children[0]))


def _text(markdown: str) -> str:
    return "".join(r.text for r in _inline_runs(markdown))


@pytest.mark.parametrize(
    "src, out",
    [
        ("A $ \\rightarrow $ B", "A → B"),
        ("A $\\Rightarrow$ B", "A ⇒ B"),
        ("3 $\\times$ 4 $\\geq$ 12", "3 × 4 ≥ 12"),
        ("x \\( \\leq \\) y", "x ≤ y"),
        ("$\\alpha$ und $\\beta$", "α und β"),
        ("Kosten $5 oder $6", "Kosten $5 oder $6"),
        ("Preis 5$ und 6$", "Preis 5$ und 6$"),
        ("kostet 5'600 $ und 2'250 $.", "kostet 5'600 $ und 2'250 $."),
        ("US$ 100 bis US$ 200", "US$ 100 bis US$ 200"),
        ("$ 5 bis $ 10", "$ 5 bis $ 10"),
        ("Preise $5 oder $6 und $7.50", "Preise $5 oder $6 und $7.50"),
        ("`$\\rightarrow$` bleibt", "$\\rightarrow$ bleibt"),
        ("Rabatt 50\\% auf alles", "Rabatt 50% auf alles"),
    ],
)
def test_symbol_only_math_becomes_plain_text(src, out):
    runs = _inline_runs(src)
    assert "".join(r.text for r in runs) == out
    assert not any(r.math for r in runs)


@pytest.mark.parametrize(
    "tex, text",
    [
        ("m^2", "m²"),
        ("M_{neu} \\times 100", "M_neu × 100"),
        ("\\frac{a}{b}", "a/b"),
        ("x^{10}", "x¹⁰"),
        ("90^\\circ", "90°"),
        ("\\text{CO}_2", "CO₂"),
    ],
)
def test_formulas_keep_their_latex_and_a_readable_text(tex, text):
    (run,) = [r for r in _inline_runs(f"${tex}$") if r.math]
    assert run.math == tex and run.text == text


def test_formula_starting_with_a_digit_is_math_but_prices_are_not():
    runs = _inline_runs("Anteil $200 / 1'000 = 20\\%$ und $15\\%$, Preis $5 oder $6, `$x^2$`")
    assert [r.math for r in runs if r.math] == ["200 / 1'000 = 20\\%", "15\\%"]
    assert runs[-1].text == "$x^2$" and "Preis $5 oder $6, " in "".join(r.text for r in runs)


def test_block_math_is_a_node():
    node = md.parse("Text\n\n$$\n\\frac{a}{b}\n$$\n\n\\[ x^2 \\]\n").children
    assert [n.type for n in node] == ["paragraph", "math_block", "paragraph"]
    assert node[1].content.strip() == "\\frac{a}{b}"
    assert [r.math for r in md.runs(md.inline_of(node[2]))] == ["x^2"]


@pytest.mark.parametrize(
    "src, expected",
    [
        ("** Text **", [("Text", True)]),
        ("**Text **", [("Text", True)]),
        ("a ** b ** c", [("a ", False), ("b", True), (" c", False)]),
        ("** a ** und **b**", [("a", True), (" und ", False), ("b", True)]),
        (
            "**Achtung *wichtig* hier** und **b**",
            [("Achtung ", True), ("wichtig", True), (" hier", True), (" und ", False), ("b", True)],
        ),
        (
            "**Nutze `make` jetzt** und **Schritt 2**",
            [("Nutze ", True), ("make", True), (" jetzt", True), (" und ", False), ("Schritt 2", True)],
        ),
        (
            "**Zeile eins\nZeile zwei** und **b**",
            [("Zeile eins", True), (" ", True), ("Zeile zwei", True), (" und ", False), ("b", True)],
        ),
        ("2 ** 3 und `** x **` und 4 ** 5", [("2 ** 3 und ", False), ("** x **", False), (" und 4 ** 5", False)]),
    ],
)
def test_bold_with_loose_markers(src, expected):
    assert [(r.text, r.bold) for r in _inline_runs(src) if r.text] == expected


def test_word_renders_formulas_as_native_equations():
    doc = _docx(
        "## Formel\n\nDie Veränderung ist $\\Delta M = \\frac{M_{neu} - M_{alt}}{M_{alt}} \\times 100$ Prozent, "
        "Fläche $m^2$ und A $\\to$ B.\n\n$$\n\\sum_{i=1}^{n} x_i^2\n$$\n\n| Wert |\n|---|\n| $x^2$ |\n",
        title="Titel $\\to$ Ziel",
    )
    xml = doc.element.xml
    assert xml.count("<m:oMath>") + xml.count("<m:oMath ") == 4
    assert "<m:oMathPara" in xml and "<m:f>" in xml and "<m:sSub>" in xml and "<m:nary>" in xml
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "Titel → Ziel" in text and "A → B" in text
    assert "\\frac" not in xml and "$" not in "".join(t.text or "" for t in doc.element.iter(qn("w:t")))


def test_word_falls_back_to_the_latex_source_when_conversion_fails(monkeypatch):
    from kdkp_office import word

    def boom(_tex):
        raise ValueError("no")

    monkeypatch.setattr(word, "_omml", boom)
    doc = _docx("Vor $\\frac{a}{b}$ nach\n\n$$\nx^2\n$$\n")
    assert "oMath" not in doc.element.xml
    texts = [p.text for p in doc.paragraphs if p.text]
    assert texts == ["Vor a/b nach", "x²"]


def test_word_keeps_bold_and_currency_and_code():
    doc = _docx("** Wichtig ** kostet $5 oder $6, `$x^2$`, 50\\% sicher\n")
    (p,) = _with_text(doc)
    assert p.text == "Wichtig kostet $5 oder $6, $x^2$, 50% sicher"
    assert [r.text for r in p.runs if r.bold] == ["Wichtig"]
    assert "oMath" not in doc.element.xml


def test_pptx_and_title_use_the_unicode_text():
    prs = _pptx(
        "## Folie\n\n- A $\\to$ B\n- $m^2$ und $\\frac{a}{b}$\n- ** fett **", title="X $\\to$ Y", subtitle="** Sub **"
    )
    text = "\n".join(sh.text_frame.text for s in prs.slides for sh in s.shapes if sh.has_text_frame)
    assert "X → Y" in text and "A → B" in text and "m² und a/b" in text
    assert "**" not in text and "$" not in text


@needs_libreoffice
def test_libreoffice_opens_a_document_with_equations():
    from kdkp_office import libreoffice

    data = markdown_to_docx("Formel $\\frac{a}{b}$ und\n\n$$\n\\sum_{i=1}^{n} x_i^2\n$$\n")
    assert libreoffice.convert_with_libreoffice(data, ".docx", "pdf", 120).startswith(b"%PDF")


def _seconds(fn, arg) -> float:
    import gc
    import time

    gc.collect()
    gc.disable()  # the collector's cost grows with the number of live tokens and would blur the scaling
    try:
        start = time.perf_counter()
        fn(arg)
        return time.perf_counter() - start
    finally:
        gc.enable()


ADVERSARIAL = ["\\(a ", "$a ", "$$a ", "** x", "*", "\\[a ", "`a ", "```a ", "$\\x{", "\\(" + "{" * 50, "_{" * 5]


def _scaling(fn, unit: str, small: int, large: int, ratio: float = 15) -> tuple[float, float]:
    t_small = _seconds(fn, unit * (small // len(unit)))
    t_large = _seconds(fn, unit * (large // len(unit)))
    assert t_large < ratio * max(t_small, 0.05)
    return t_small, t_large


@pytest.mark.slow
@pytest.mark.parametrize("unit", ADVERSARIAL)
def test_adversarial_input_parses_in_linear_time(unit):
    """20 kB against 200 kB of an unclosed opener; a quadratic scan would be 100 times slower, not 10."""
    _scaling(md.parse, unit, 20_000, 200_000)


@pytest.mark.slow
@pytest.mark.parametrize("unit", ADVERSARIAL)
def test_adversarial_input_parses_one_megabyte_in_bounded_time(unit):
    """Past MAX_CHARS the renderers refuse, so this only guards md.parse itself (markdown-it's pending text
    grew quadratically on `$a ` until md._flush_pending)."""
    assert _seconds(md.parse, unit * (1_000_000 // len(unit))) < 40


@pytest.mark.slow
@pytest.mark.parametrize("unit", ["\\(a ", "$a ", "** x", "\\[a "])
def test_adversarial_input_at_the_size_limit_renders_in_seconds(unit):
    """One paragraph of 50k runs is the worst case python-docx can be given within MAX_CHARS."""
    assert _seconds(markdown_to_docx, unit * (md.MAX_CHARS // len(unit))) < 10


@pytest.mark.slow
def test_many_formulas_render_in_reasonable_time():
    doc = "\n\n".join(f"Zeile {i}: $\\frac{{a_{i}}}{{b}} + x^2$ und **fett**" for i in range(500))
    assert _seconds(markdown_to_docx, doc) < 20


# ── limits, linear building, currency, display math, schema, HTML ───────────


def test_too_long_text_is_refused_with_a_message_the_model_can_act_on():
    assert md.MAX_CHARS == 150_000
    long = "Wort " * (md.MAX_CHARS // 5 + 1)
    for render in (markdown_to_docx, markdown_to_pptx):
        with pytest.raises(md.LimitError, match=r"150,000.*shorter|shorter.*150,000"):
            render(long)
    markdown_to_docx("Wort " * 1000)


def test_a_busy_renderer_says_so_instead_of_queueing_forever(monkeypatch):
    monkeypatch.setattr(md, "SLOT_TIMEOUT", 0.05)
    held = [md._SLOTS.acquire() for _ in range(2)]
    try:
        for render in (markdown_to_docx, markdown_to_pptx):
            with pytest.raises(md.LimitError, match="busy"):
                render("Text")
    finally:
        for _ in held:
            md._SLOTS.release()
    markdown_to_docx("Text")


def _realistic(n_sections: int) -> str:
    section = (
        "## Abschnitt {i}\n\nEin Absatz mit **fettem** Text, einem [Link](https://bs.ch) und Pfeil $\\to$ im Fluss.\n\n"
        "1. Erster Punkt\n2. Zweiter Punkt\n   - verschachtelt\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n"
        "```\ncode {i}\n```\n\n"
    )
    return "".join(section.format(i=i) for i in range(n_sections))


@pytest.mark.slow
def test_building_a_document_scales_linearly():
    small, large = _realistic(30), _realistic(300)
    t_small, t_large = _seconds(markdown_to_docx, small), _seconds(markdown_to_docx, large)
    assert t_large < 15 * max(t_small, 0.05)


@pytest.mark.slow
def test_building_a_large_document_scales_linearly(monkeypatch):
    monkeypatch.setattr(md, "MAX_CHARS", 10**7)
    assert _seconds(markdown_to_docx, _realistic(3000)) < 15 * max(_seconds(markdown_to_docx, _realistic(300)), 0.05)


def test_double_dollar_inside_a_paragraph_is_display_math_without_stray_dollars():
    doc = _docx("Berechnung:\n$$\n\\frac{a}{b}\n$$\nDanach weiter.")
    xml = doc.element.xml
    assert xml.count("<m:oMathPara") == 1
    texts = [p.text for p in doc.paragraphs if p.text]
    assert texts == ["Berechnung:", "Danach weiter."]
    assert "$" not in "".join(t.text or "" for t in doc.element.iter(qn("w:t")))


def test_square_root_has_the_required_degree_element():
    from kdkp_office import word

    xml = etree_string(word._omml("\\sqrt{2}"))
    assert "<m:degHide" in xml and "<m:deg/>" in xml


def etree_string(element) -> str:
    from lxml import etree

    return etree.tostring(element, encoding="unicode")


def test_html_rendering_gets_readable_math():
    html = md._PARSER.render(
        "Satz $\\frac{a}{b}$ und \\(m^2\\) und $$x^2$$ im Text\n\n$$\n\\sum_{i=1}^{n} x_i\n$$\n\nPreis $5 <b>"
    )
    assert "a/b" in html and "m²" in html and "x²" in html and "∑" in html
    assert "\\frac" not in html and "math inline" not in html and "<b>" not in html
