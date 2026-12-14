"""Deterministic inputs: realistic documents and adversarial ones.

Everything is built from fixed text, so two runs measure the same bytes.
"""

import io
import itertools
import zipfile

SENTENCES = [
    "Die Abteilung prüft die eingegangenen Gesuche und hält das Ergebnis in einem Bericht fest.",
    "Gemäss § 12 der Verordnung beträgt die Frist 30 Tage ab Eingang der vollständigen Unterlagen.",
    "Die Kosten von CHF 12'450.00 werden dem Konto 4310.01 belastet und im Quartalsbericht ausgewiesen.",
    "Der Regierungsrat hat am 14. Mai 2026 beschlossen, das Projekt in zwei Etappen umzusetzen.",
    "Offen bleibt, wie die Schnittstelle zum Fachsystem betrieben und finanziert werden soll.",
]


def _cycle(n: int) -> str:
    return " ".join(itertools.islice(itertools.cycle(SENTENCES), n))


def memo_markdown(chars: int) -> str:
    """A report as a model writes it: headings, paragraphs, bullets, a table, bold and links."""
    parts, size, i = ["# Bericht zur Umsetzung\n\n"], 0, 0
    while size < chars:
        i += 1
        block = (
            f"## Abschnitt {i}\n\n{_cycle(4)} **Wichtig:** {SENTENCES[i % 5]} Siehe [Quelle](https://example.org/{i}).\n\n"
            f"- {SENTENCES[(i + 1) % 5]}\n- {SENTENCES[(i + 2) % 5]}\n  - Unterpunkt {i}\n\n"
            f"| Posten | Betrag | Bemerkung |\n|---|--:|---|\n| A{i} | {i * 1000} | {SENTENCES[i % 5][:40]} |\n"
            f"| B{i} | {i * 250} | *offen* |\n\n"
        )
        parts.append(block)
        size += len(block)
    return "".join(parts)[:chars]


def repetition(chars: int) -> str:
    """A model stuck in a repetition loop until max_tokens: one sentence over and over."""
    unit = "Das ist ein wiederholter Satz, der nie endet. "
    return (unit * (chars // len(unit) + 1))[:chars]


def plain_text(chars: int) -> str:
    return _cycle(chars // 80 + 1)[:chars]


# Markdown that makes parsers work hard. Each takes a size in characters.
PATHOLOGICAL = {
    "brackets": lambda n: "[" * n,
    "open_links": lambda n: "[a](" * (n // 4),
    "images": lambda n: "![" * (n // 2),
    "emphasis": lambda n: "*a " * (n // 3),
    "table_rows": lambda n: "|a|b|\n|-|-|\n" + "|1|2|\n" * (n // 6),
    "nested_list": lambda n: "".join(" " * (i % 40) + "- a\n" for i in range(n // 6)),
}


def pathological_markdown(chars: int, kind: str = "brackets") -> str:
    return PATHOLOGICAL[kind](chars)


# ---------------------------------------------------------------------------
# Office files
# ---------------------------------------------------------------------------


def docx_bytes(paragraphs: int, table_rows: int = 0, words: int = 18) -> bytes:
    from docx import Document

    doc = Document()
    doc.add_heading("Testdokument", 1)
    for i in range(paragraphs):
        if i % 40 == 0:
            doc.add_heading(f"Kapitel {i // 40 + 1}", 2)
        doc.add_paragraph(f"Absatz {i}. " + " ".join(SENTENCES[i % 5].split()[:words]))
    if table_rows:
        table = doc.add_table(rows=table_rows, cols=4)
        for r, row in enumerate(table.rows):
            for c, cell in enumerate(row.cells):
                cell.text = f"Zelle {r}/{c} Wert {r * c}"
    return _save(doc)


def docx_one_paragraph(chars: int) -> bytes:
    from docx import Document

    doc = Document()
    doc.add_paragraph(_cycle(chars // 80 + 1)[:chars])
    return _save(doc)


def pptx_bytes(slides: int, bullets: int = 5) -> bytes:
    from pptx import Presentation

    prs = Presentation()
    layout = prs.slide_layouts[1]
    for i in range(slides):
        slide = prs.slides.add_slide(layout)
        slide.shapes.title.text = f"Folie {i + 1}"
        frame = slide.placeholders[1].text_frame
        frame.text = SENTENCES[i % 5][:60]
        for b in range(bullets - 1):
            frame.add_paragraph().text = f"{SENTENCES[(i + b) % 5][:70]} ({b})"
    return _save(prs)


def xlsx_bytes(rows: int, cols: int = 8) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Daten"
    ws.append([f"Spalte {c + 1}" for c in range(cols)])
    for r in range(rows):
        ws.append([r if c == 0 else (r * c * 1.5 if c % 2 else f"Text {r}/{c}") for c in range(cols)])
    ws.append(["Summe", f"=SUM(B2:B{rows + 1})"])
    return _save(wb)


def _save(obj) -> bytes:
    out = io.BytesIO()
    obj.save(out)
    return out.getvalue()


def zip_bomb(base: bytes, member: str, megabytes: int, prefix: bytes, unit: bytes, suffix: bytes) -> bytes:
    """`base` (a docx, pptx or xlsx) with `member` replaced by `megabytes` MB of valid, repetitive XML.

    A few hundred kB on disk; what a parser has to hold after unzipping is the point.
    """
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(base)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            if info.filename != member:
                dst.writestr(info.filename, src.read(info.filename))
        with dst.open(member, "w", force_zip64=True) as fh:
            fh.write(prefix)
            chunk = unit * (1_000_000 // len(unit))
            for _ in range(megabytes):
                fh.write(chunk)
            fh.write(suffix)
    return out.getvalue()


def docx_bomb(megabytes: int = 150) -> bytes:
    prefix = (
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w='
        b'"http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
    )
    unit = b"<w:p><w:r><w:t>aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa</w:t></w:r></w:p>"
    return zip_bomb(docx_bytes(1), "word/document.xml", megabytes, prefix, unit, b"</w:body></w:document>")


def xlsx_bomb(megabytes: int = 150) -> bytes:
    prefix = (
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns='
        b'"http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
    )
    unit = b'<row><c t="inlineStr"><is><t>aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa</t></is></c></row>'
    return zip_bomb(xlsx_bytes(1), "xl/worksheets/sheet1.xml", megabytes, prefix, unit, b"</sheetData></worksheet>")
