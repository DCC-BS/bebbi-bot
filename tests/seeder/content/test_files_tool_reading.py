"""Reading and searching chat files: pages with a note where to read on, a linear-time grep over every attached
file, and read_* functions that no longer cut a long file silently (they stopped at 60,000 characters)."""

import asyncio
import io
import sys
import time

import pytest
from docx import Document

from kdkp_office import file_text
from tests.tool_loader import load_tool

FILES_TOOL = load_tool("files_tool")

USER = {"id": "u1"}


# --- file_text --------------------------------------------------------------------------------------------------


def test_a_short_text_comes_whole_without_a_note():
    assert file_text.page("eins\nzwei", 1, 1000, "read_file(file_name='a'") == "eins\nzwei"


def test_a_long_text_comes_in_pages_and_says_where_to_read_on():
    text = "\n".join(f"Zeile {i}" for i in range(1, 101))
    first = file_text.page(text, 1, 100, "read_docx(file_name='a.docx'")
    assert first.startswith("Zeile 1\n") and "Zeile 50" not in first
    assert "This is not the whole file: read_docx(file_name='a.docx', start_line=" in first
    nxt = int(first.rsplit("start_line=", 1)[1].split(")")[0])
    second = file_text.page(text, nxt, 100, "read_docx(file_name='a.docx'")
    assert second.startswith(f"Zeile {nxt}\n")
    last = file_text.page(text, 95, 10_000, "x(")
    assert last.endswith("[Lines 95-100 of 100: the end of the file.]")


def test_page_numbers_lines_and_survives_odd_start_lines():
    assert file_text.page("a\nb\nc", 2, 100, "x(", numbered=True).startswith("2: b\n3: c")
    assert file_text.page("a\nb", 99, 100, "x(").startswith("b")  # past the end: the last line
    assert file_text.page("a\nb", "zwei", 100, "x(") == "a\nb"  # not a number: the start
    assert "[... line cut]" in file_text.page("x" * 500 + "\ny", 1, 100, "x(")


def test_reader_for():
    assert file_text.reader_for("Bericht.DOCX") == "read_docx"
    assert file_text.reader_for("deck.pptx") == "read_pptx"
    assert file_text.reader_for("b.xlsx") == "read_xlsx"
    assert file_text.reader_for("scan.pdf") == file_text.reader_for("notiz") == "read_file"


def test_matcher_uses_re2_and_ignores_case():
    match = file_text.matcher(r"art\.? ?31")
    assert match.regex is not None and match.note == ""
    assert match("Gemäss ART. 31 gilt") == (7, 14)
    assert file_text.matcher("Art", ignore_case=False)("art") is None


def test_the_pattern_keeps_its_spaces_and_the_text_fallback_respects_case():
    assert file_text.matcher(" 3 ")("Art 31") is None
    assert file_text.matcher(" 3 ")("Art 3 Abs. 1") == (3, 6)
    assert file_text.matcher("a(", ignore_case=False)("A(b") is None
    assert file_text.matcher("a(")("A(b") == (0, 2)


def test_a_backtracking_pattern_runs_in_linear_time():
    match = file_text.matcher("(a+)+$")
    start = time.perf_counter()
    assert match("a" * 50_000 + "b") is None
    assert time.perf_counter() - start < 0.5


def test_an_invalid_or_unsupported_pattern_is_searched_as_text(monkeypatch):
    lookbehind = file_text.matcher("(?<=CHF )\\d+")  # RE2 has no lookbehind
    assert lookbehind.regex is None and "plain text" in lookbehind.note
    monkeypatch.setitem(sys.modules, "re2", None)
    plain = file_text.matcher("a.b")
    assert plain.regex is None and "RE2 is not installed" in plain.note
    assert plain("XA.BX") == (1, 4) and plain("axb") is None


def test_grep_shows_context_and_counts_every_hit():
    text = "\n".join(["Titel", "Treffer eins", "x", "y", "z", "Treffer zwei", "Ende"])
    lines, count = file_text.grep(text, file_text.matcher("treffer"), context=1, max_hits=10)
    assert count == 2
    assert lines == ["L1- Titel", "L2: Treffer eins", "L3- x", "--", "L5- z", "L6: Treffer zwei", "L7- Ende"]
    lines, count = file_text.grep(text, file_text.matcher("treffer"), context=0, max_hits=1)
    assert count == 2 and lines == ["L2: Treffer eins"]


def test_a_match_inside_the_context_of_another_is_marked_as_a_match():
    lines, count = file_text.grep("a\nhit1\nhit2\nb", file_text.matcher("hit"), context=1)
    assert count == 2 and lines == ["L1- a", "L2: hit1", "L3: hit2", "L4- b"]


def test_grep_and_pages_name_the_slide_or_sheet():
    deck = "## Folie 1 (Titel)\n[1] Willkommen\n## Folie 2 (Inhalt)\n[1] Einleitung\n[2] x\n[3] Budget 2025"
    lines, _ = file_text.grep(deck, file_text.matcher("budget"), context=0)
    assert lines == ["L3= ## Folie 2 (Inhalt)", "L6: [3] Budget 2025"]
    page = file_text.page(deck, 5, 1000, "read_pptx(file_name='d.pptx'")
    assert page.startswith("(continued) ## Folie 2 (Inhalt)\n[2] x")


def test_grep_shortens_a_long_line_around_the_match():
    text = "a" * 2000 + " Ziel " + "b" * 2000
    (line,), _ = file_text.grep(text, file_text.matcher("Ziel"), 0)
    assert "Ziel" in line and len(line) < file_text.MAX_LINE_CHARS + 20


# --- the files tool ----------------------------------------------------------------------------------------------


def _docx(paragraphs: list[str]) -> bytes:
    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


REGLEMENT = _docx([f"§ {i} Allgemeine Bestimmung Nummer {i}. " + "Text " * 60 for i in range(1, 400)])
REGLEMENT_FACT = "Der Kanton zahlt höchstens CHF 6'400 an eine Weiterbildung."
REGLEMENT_WITH_FACT = _docx([
    *(f"§ {i} Allgemeine Bestimmung. " + "Text " * 60 for i in range(1, 300)),
    REGLEMENT_FACT,
])
PDF_TEXT = "Gebührenverzeichnis\nSeite 1\nTarife\nDer Stundenansatz beträgt CHF 165."
FILES = [
    {"type": "file", "id": "doc-1", "name": "reglement.docx"},
    {"type": "file", "id": "pdf-1", "name": "gebuehren.pdf"},
]


@pytest.fixture
def tools(monkeypatch):
    tools = FILES_TOOL.Tools()
    documents = {"reglement.docx": REGLEMENT_WITH_FACT}

    async def fetch(file_name, *_a):
        name = file_name or "reglement.docx"
        return documents[name], name, "doc-1", None, False

    async def extracted(file_id, _uid):
        return {
            "pdf-1": PDF_TEXT,
            "doc-1": "\n".join([*(f"§ {i} Allgemeine Bestimmung." for i in range(1, 300)), REGLEMENT_FACT]),
        }[file_id]

    async def facts(file_ids, uid):
        assert uid == USER["id"]
        known = {"doc-1": {"bytes": 40_000, "chars": 120_000}, "pdf-1": {"bytes": 9000, "chars": len(PDF_TEXT)}}
        return {i: known[i] for i in file_ids if i in known}

    tools._docx_fetch = fetch
    tools.documents = documents
    monkeypatch.setattr(file_text, "extracted_text", extracted)
    monkeypatch.setattr(file_text, "file_facts", facts)
    return tools


def _run(coro):
    return asyncio.run(coro)


def test_read_docx_pages_a_long_document_instead_of_cutting_it(tools):
    tools.documents["reglement.docx"] = REGLEMENT
    first = _run(tools.read_docx(file_name="reglement.docx", __user__=USER, __files__=FILES))
    assert first.startswith("Text of 'reglement.docx' (id ")
    assert "This is not the whole file: read_docx(file_name='reglement.docx', start_line=" in first
    assert len(first) < tools.valves.read_page_chars + 2000
    nxt = int(first.rsplit("start_line=", 1)[1].split(")")[0])
    second = _run(tools.read_docx(file_name="reglement.docx", start_line=nxt, __user__=USER, __files__=FILES))
    assert second.split("\n\n", 2)[1].startswith(f"[{nxt}]")  # docx lines are the numbered paragraphs


def test_grep_files_searches_extracted_markdown_for_word_and_pdf(tools):
    result = _run(tools.grep_files("weiterbildung", __user__=USER, __files__=FILES))
    assert "1 matching line(s)" in result
    assert "'reglement.docx' (id doc-1): 1 matching line(s)" in result
    assert f"L300: {REGLEMENT_FACT}" in result
    assert "read_file(file_name='reglement.docx', start_line=<line>)" in result
    assert "'gebuehren.pdf' (id pdf-1): no match" in result


def test_grep_files_falls_back_to_docx_when_extracted_text_is_empty(tools, monkeypatch):
    async def empty(_file_id, _uid):
        return ""

    monkeypatch.setattr(file_text, "extracted_text", empty)
    result = _run(tools.grep_files("weiterbildung", file_name="reglement.docx", __user__=USER, __files__=FILES))
    assert f"L300: [300] {REGLEMENT_FACT}" in result
    assert "read_docx(file_name='reglement.docx', start_line=<line>)" in result


def test_grep_files_searches_the_extracted_text_of_other_files(tools):
    result = _run(tools.grep_files(r"CHF \d+", file_name="gebuehren.pdf", __user__=USER, __files__=FILES))
    assert "L4: Der Stundenansatz beträgt CHF 165." in result and "reglement" not in result
    nothing = _run(tools.grep_files("Parkkarte", __user__=USER, __files__=FILES))
    assert nothing.startswith("0 matching line(s)") and "synonyms" in nothing


def test_read_file_returns_extracted_markdown_for_pdf_and_word(tools):
    pdf = _run(tools.read_file(file_name="gebuehren.pdf", start_line=3, __user__=USER, __files__=FILES))
    assert "3: Tarife\n4: Der Stundenansatz" in pdf and "1: Gebühren" not in pdf
    word = _run(tools.read_file(file_name="reglement.docx", start_line=299, __user__=USER, __files__=FILES))
    assert word.startswith("Text of 'reglement.docx' (id doc-1), as Open WebUI extracted it:")
    assert f"300: {REGLEMENT_FACT}" in word


def test_list_files_gives_ids_and_promotes_read_file(tools):
    result = _run(tools.list_files(__user__=USER, __files__=FILES))
    assert (
        "'reglement.docx' (id doc-1, 40 KB, about 120'000 characters of text): read with read_file (for editing: read_docx)"
        in result
    )
    assert "'gebuehren.pdf' (id pdf-1" in result and "read with read_file" in result
    assert "display_file with its id" in result


def test_unknown_file_and_missing_user_are_answers_not_exceptions(tools):
    assert "No file named 'x.pdf'" in _run(tools.read_file(file_name="x.pdf", __user__=USER, __files__=FILES))
    assert "No user context" in _run(tools.grep_files("a", __user__=None, __files__=FILES))
    assert _run(tools.list_files(__user__=USER, __files__=[])) == "No files are attached to this chat."


def test_grep_files_count_only_gives_the_number_of_matching_lines_per_file(tools):
    result = _run(tools.grep_files("bestimmung", count_only=True, __user__=USER, __files__=FILES))
    assert result.startswith("299 matching line(s)")
    assert "## 'reglement.docx' (id doc-1): 299 matching line(s)" in result
    assert "## 'gebuehren.pdf' (id pdf-1): 0 matching line(s)" in result
    assert "L1" not in result  # no lines, only counts


def test_count_only_counts_every_row_of_a_large_sheet(monkeypatch):
    from openpyxl import Workbook

    wb = Workbook()
    wb.active.append(["Name", "Departement"])
    for i in range(1200):
        wb.active.append([f"Person {i}", "Finanzdepartement" if i % 3 == 0 else "Präsidialdepartement"])
    buf = io.BytesIO()
    wb.save(buf)
    tools = FILES_TOOL.Tools()
    tools.valves.excel_recalculate = False

    async def fake_open(*_a):
        return buf.getvalue(), "liste.xlsx", "x1", None, False

    tools._xlsx_open = fake_open
    files = [{"type": "file", "id": "x1", "name": "liste.xlsx"}]
    result = _run(tools.grep_files("finanzdepartement", count_only=True, __user__=USER, __files__=files))
    assert "## 'liste.xlsx' (id x1): 400 matching line(s)" in result


def test_grep_files_searches_each_file_itself_not_the_chats_edited_copy(tools, monkeypatch):
    copy = _docx(["Neue Fassung: CHF 7'000 für Weiterbildung."])
    tools.documents["reglement (bearbeitet).docx"] = copy
    files = [*FILES, {"type": "file", "id": "doc-2", "name": "reglement (bearbeitet).docx"}]
    opened = []

    async def empty(_file_id, _uid):
        return ""

    monkeypatch.setattr(file_text, "extracted_text", empty)

    async def fetch(file_name, *_a):
        exact = _a[-1] if _a else None
        opened.append(exact)
        name = exact[1] if exact else file_name
        return tools.documents[name], name, exact[0] if exact else "doc-1", None, False

    tools._docx_fetch = fetch
    result = _run(tools.grep_files("weiterbildung", __user__=USER, __files__=files))
    assert "'reglement.docx' (id doc-1): 1 matching line(s)" in result and REGLEMENT_FACT in result
    assert "'reglement (bearbeitet).docx' (id doc-2): 1 matching line(s)" in result and "7'000" in result
    assert ("doc-1", "reglement.docx") in opened and ("doc-2", "reglement (bearbeitet).docx") in opened


def test_list_files_leaves_out_facts_of_files_the_user_cannot_read(tools, monkeypatch):
    async def only_pdf(file_ids, uid):
        return {"pdf-1": {"bytes": 9000, "chars": 10}}

    monkeypatch.setattr(file_text, "file_facts", only_pdf)
    result = _run(tools.list_files(__user__=USER, __files__=FILES))
    assert "'reglement.docx' (id doc-1): read with read_file (for editing: read_docx)" in result


def test_read_file_on_an_office_file_follows_the_chats_edited_copy(tools, monkeypatch):
    copy = _docx(["Bearbeitete Fassung."])
    tools.documents["reglement (bearbeitet).docx"] = copy

    async def latest(uid, picked, chat_id):
        return "doc-9", "reglement (bearbeitet).docx", True

    from kdkp_office import office_service

    monkeypatch.setattr(office_service, "latest", latest)

    async def fetch(file_name, *_a):
        exact = _a[-1] if _a else None
        name = exact[1] if exact else file_name
        return tools.documents[name], name, exact[0] if exact else "doc-1", None, False

    tools._docx_fetch = fetch
    result = _run(tools.read_file(file_name="reglement.docx", __user__=USER, __files__=FILES))
    assert "this is the copy, 'reglement (bearbeitet).docx'" in result
    assert "Text of 'reglement (bearbeitet).docx' (id doc-9)" in result and "Bearbeitete Fassung." in result


def test_paging_a_workbook_parses_it_once(monkeypatch):
    from openpyxl import Workbook

    wb = Workbook()
    for i in range(3000):
        wb.active.append([f"Zeile {i}", i])
    buf = io.BytesIO()
    wb.save(buf)
    tools = FILES_TOOL.Tools()
    tools.valves.read_page_chars = 2000
    jobs = []
    from kdkp_office import xlsx_edit

    real = xlsx_edit._run_job

    async def counting(*args, **kwargs):
        jobs.append(1)
        return await real(*args, **kwargs)

    monkeypatch.setattr(xlsx_edit, "_run_job", counting)

    async def fake_open(*_a):
        return buf.getvalue(), "gross.xlsx", "x-cache", None, False

    tools._xlsx_open = fake_open
    first = _run(tools.read_xlsx(file_name="gross.xlsx", __user__=USER))
    nxt = int(first.rsplit("start_line=", 1)[1].split(")")[0])
    second = _run(tools.read_xlsx(file_name="gross.xlsx", start_line=nxt, __user__=USER))
    assert len(jobs) == 1 and second != first
    assert "pandas.read_excel('/mnt/uploads/gross.xlsx'" in first


def test_an_edited_copy_is_read_and_searched_as_the_document_not_its_change_summary(owui):
    from kdkp_office.chat_files import COPY_MARK

    owui.files.add("copy-1", USER["id"], "reglement (bearbeitet).docx", {COPY_MARK: {"root": "doc-1", "version": "1"}})
    owui.files.rows["copy-1"].data = {"content": "Zusammenfassung: 1 Änderung, Weiterbildung angepasst."}
    tools = FILES_TOOL.Tools()
    copy = _docx(["Neue Fassung: CHF 7'000 für Weiterbildung."])

    async def fetch(file_name, *_a):
        exact = _a[-1] if _a else ("copy-1", file_name)
        return copy, exact[1], exact[0], None, False

    tools._docx_fetch = fetch
    files = [{"type": "file", "id": "copy-1", "name": "reglement (bearbeitet).docx"}]
    read = _run(tools.read_file(file_name="reglement (bearbeitet).docx", __user__=USER, __files__=files))
    assert "Neue Fassung: CHF 7'000" in read and "Zusammenfassung" not in read
    found = _run(tools.grep_files("weiterbildung", __user__=USER, __files__=files))
    assert "1 matching line(s)" in found and "7'000" in found and "Zusammenfassung" not in found
