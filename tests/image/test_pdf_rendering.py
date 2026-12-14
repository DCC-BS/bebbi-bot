"""PDF output quality: what a reader sees in the file (Feedback #324).

Every test renders markdown through `render` and inspects the PDF with pdfplumber, so the
same checks apply whichever engine makes the file.
"""

import io
import socket
import threading

import pdfplumber
import pypdfium2 as pdfium
import pytest

from kdkp_office import markdown_to_pdf, md


def render(markdown: str, title: str | None = None) -> bytes:
    return markdown_to_pdf(markdown, title)


def _open(data: bytes):
    return pdfplumber.open(io.BytesIO(data))


def _text(data: bytes) -> str:
    with _open(data) as pdf:
        return "\n".join(p.extract_text() or "" for p in pdf.pages)


ROWS = "\n".join(f"| Zeile {i} | Käse & Müßiggang {i} | {i * 13} CHF |" for i in range(1, 91))
LONG_TABLE = f"## Lange Tabelle\n\n| Nr | Bezeichnung | Betrag |\n|:--|:--|--:|\n{ROWS}\n"
WIDE_TABLE = (
    "| A | B | C | D | E | F | G | H |\n|---|---|---|---|---|---|---|---|\n"
    "| Sehr langer Zellentext der umbrechen muss weil er breit ist | zwei | c | d | e | f | g | h |\n"
)


# ── Defects of the Word-to-LibreOffice path (each failed before the WeasyPrint renderer) ──


def test_pdf_does_not_carry_the_template_authors_name():
    with _open(render("# Titel\n\nText")) as pdf:
        assert "Schraner" not in str(pdf.metadata)
        assert pdf.metadata.get("Title") == "Titel"


def test_table_columns_follow_their_content():
    with _open(render(LONG_TABLE)) as pdf:
        table = pdf.pages[0].find_tables()[0]
        widths = [round(c[2] - c[0]) for c in table.rows[1].cells]
    assert widths[0] < widths[1] / 2, f"the 'Zeile n' column is as wide as the text column: {widths}"


def test_table_text_does_not_touch_the_cell_border():
    with _open(render(LONG_TABLE)) as pdf:
        page = pdf.pages[0]
        cell = page.find_tables()[0].rows[1].cells[0]
        word = next(w for w in page.extract_words() if w["text"] == "Zeile" and abs(w["top"] - cell[1]) < 8)
    assert word["x0"] - cell[0] >= 3, "no padding between the cell border and its text"


def test_long_words_in_wide_table_are_not_cut_mid_word():
    text = _text(render(WIDE_TABLE))
    assert "umbrechen" in text.replace("\n", " ")


def test_code_block_is_shaded():
    with _open(render("Text\n\n```python\nprint('hallo')\n```\n")) as pdf:
        page = pdf.pages[0]
        word = next(w for w in page.extract_words() if w["text"].startswith("print"))
        shaded = [
            r
            for r in page.rects
            if r["fill"] and r["x0"] <= word["x0"] and r["x1"] >= word["x1"] and r["top"] <= word["top"] <= r["bottom"]
        ]
    assert shaded, "code is not set off from the text"


def test_quote_has_a_marker_bar():
    data = render("Text\n\n> Ein Zitat über zwei Zeilen.\n")
    with _open(data) as pdf:
        word = next(w for w in pdf.pages[0].extract_words() if w["text"] == "Ein")
    image = pdfium.PdfDocument(data)[0].render(scale=2).to_pil().convert("L")
    y = round((word["top"] + word["bottom"]) / 2 * 2)
    left = [image.getpixel((x, y)) for x in range(round((word["x0"] - 40) * 2), round((word["x0"] - 2) * 2))]
    assert min(left) < 200, "a quote is only indented, no bar beside it"


# ── Behaviour that already works and has to keep working ──


def test_fonts_are_embedded_and_german_text_survives():
    data = render("# Größe\n\nÄpfel, Öl, Übung, Straße, «Grüezi» \u2013 5 €.\n")
    with _open(data) as pdf:
        fonts = {c["fontname"] for p in pdf.pages for c in p.chars}
        assert fonts
        assert all("+" in f for f in fonts), f"not subset-embedded: {fonts}"
    text = _text(data)
    for word in ("Größe", "Äpfel", "Öl", "Übung", "Straße", "«Grüezi»", "€"):
        assert word in text


def test_headings_are_numbered_and_nested_lists_indent():
    data = render("# Titel\n\n## Eins\n\n### Eins-eins\n\n- a\n  - b\n    - c\n")
    text = _text(data)
    assert "1." in text and "1.1" in text
    with _open(data) as pdf:
        x = {w["text"]: w["x0"] for w in pdf.pages[0].extract_words() if w["text"] in ("a", "b", "c")}
    assert x["a"] < x["b"] < x["c"]


def test_document_ending_in_a_table_has_no_blank_last_page():
    with _open(render(LONG_TABLE)) as pdf:
        last = (pdf.pages[-1].extract_text() or "").splitlines()
    assert any(line.startswith("Zeile ") for line in last), f"the last page only holds: {last}"


def test_long_table_breaks_over_pages_with_header_and_whole_rows():
    with _open(render(LONG_TABLE)) as pdf:
        assert len(pdf.pages) >= 2
        seen = []
        for page in pdf.pages:
            lines = (page.extract_text() or "").splitlines()
            rows = [line for line in lines if line.startswith("Zeile ")]
            if rows:
                assert any(line.startswith("Nr Bezeichnung") for line in lines), "header row not repeated"
            seen += rows
    assert [int(line.split()[1]) for line in seen] == list(range(1, 91))
    assert all(line.endswith("CHF") and "Käse & Müßiggang" in line for line in seen), "a row was split"


def test_links_are_clickable():
    with _open(render("Siehe [bs.ch](https://www.bs.ch/portal).")) as pdf:
        assert [h["uri"] for h in pdf.pages[0].hyperlinks] == ["https://www.bs.ch/portal"]


def test_page_numbers_and_language():
    with _open(render(LONG_TABLE)) as pdf:
        assert "Seite 1/" in (pdf.pages[0].extract_text() or "")
        assert str(pdf.doc.catalog.get("Lang")).lower().startswith("b'de") or "de" in str(pdf.doc.catalog.get("Lang"))


# ── Security: model-written markdown must not make the server fetch anything ──


def test_images_become_their_description_and_nothing_is_fetched(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network access while rendering")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    text = _text(render("![Logo](https://example.com/logo.png)\n\n![Passwd](file:///etc/passwd)\n"))
    assert "Logo" in text and "Passwd" in text


def test_raw_html_is_text_not_markup(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network access while rendering")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    text = _text(render('<img src="file:///etc/passwd"> <link rel="stylesheet" href="http://example.com/x.css">'))
    assert "<img" in text


@pytest.mark.parametrize(
    "url", ["http://example.com/x.png", "https://example.com/", "file:///etc/passwd", "ftp://example.com/"]
)
def test_url_fetcher_refuses_everything_but_the_logo(url):
    from kdkp_office.pdf import _LogoOnly

    with pytest.raises(ValueError, match="blocked"):
        _LogoOnly().fetch(url)


def test_parallel_renders_all_succeed():
    results = []

    def work():
        results.append(render("# T\n\n" + LONG_TABLE)[:4])

    threads = [threading.Thread(target=work) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results == [b"%PDF"] * 6


# ── Review follow-ups ──


def test_pdf_enforces_the_shared_character_cap():
    with pytest.raises(md.LimitError, match="too long"):
        render("x" * (md.MAX_CHARS + 1))


def test_pdf_title_is_plain_text():
    text = _text(render("Text", "Pfeil $\\rightarrow$ und **fett**"))
    assert "Pfeil → und fett" in text and "$" not in text and "**" not in text


def test_relative_links_do_not_leak_the_install_path():
    with _open(render("[doc](docs/a.html)")) as pdf:
        uris = [h["uri"] for h in pdf.pages[0].hyperlinks]
    assert not any("file:" in u or "site-packages" in u for u in uris), uris


def test_dockerfile_pins_match_the_dev_dependencies():
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    line = next(
        line
        for line in (root / "image" / "Dockerfile").read_text().splitlines()
        if line.startswith("RUN pip install") and "weasyprint" in line
    )
    pins = dict(re.findall(r"([\w.-]+)==([\w.]+)", line))
    pyproject = (root / "pyproject.toml").read_text()
    assert {"weasyprint", "python-docx", "openpyxl", "python-pptx"} <= pins.keys()
    for name, version in pins.items():
        assert f'"{name}=={version}"' in pyproject, f"{name} pin differs between Dockerfile and pyproject.toml"


def test_create_pdf_tool_attaches_a_pdf(monkeypatch):
    import asyncio

    from tests.tool_loader import load_tool

    module = load_tool("files_tool")
    stored = {}

    async def persist(data, filename, content_type, user_id, preview=""):
        stored.update(data=data, filename=filename)
        return "file-1"

    async def attach(*args, **kwargs):
        stored["attached"] = args[0]

    from kdkp_office import office_service

    monkeypatch.setattr(office_service, "persist", persist)
    monkeypatch.setattr(office_service, "attach", attach)
    result = asyncio.run(module.Tools().create_pdf("# Bericht\n\nText", title="Bericht", __user__={"id": "u"}))
    assert stored["data"].startswith(b"%PDF") and stored["filename"] == "Bericht.pdf" and stored["attached"] == "file-1"
    assert "Created the PDF" in result
