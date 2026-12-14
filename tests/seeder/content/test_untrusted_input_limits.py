"""Adversarial input to the code that runs inside the Open WebUI process: bounded time, bounded memory.

Rule: no super-linear work on untrusted input (model output, uploaded files, scraped pages), and every call
has caps. Pathological 1 MB inputs finish in about a second; 10x the input takes about 10x the time.
The measured budgets of every component are in benchmarks/resources (pytest -m resources).
"""

import asyncio
import io
import time

import pytest

from benchmarks.resources import fixtures
from kdkp_office import chat_files, docx_edit, libreoffice, pptx_edit
from tests.tool_loader import load_tool

FILES_TOOL = load_tool("files_tool")


docx_tool = docx_edit
pptx_tool = pptx_edit


def _seconds(fn, *args) -> float:
    start = time.perf_counter()
    fn(*args)
    return time.perf_counter() - start


# --- web_search_rewrite: scraped pages --------------------------------------------------------


@pytest.fixture(scope="module")
def web_tool():
    return load_tool("web_search_rewrite_tool", stubs={"open_webui.tools.builtin": {"search_web": None}})


@pytest.mark.slow
@pytest.mark.parametrize("pattern", ["![", "[a](", "[", "\n \n "])
def test_compact_one_megabyte_of_hostile_markdown_takes_about_a_second(web_tool, pattern):
    text = pattern * (1_000_000 // len(pattern))
    assert _seconds(web_tool.Tools._compact, text) < 2.0


@pytest.mark.slow
@pytest.mark.parametrize("pattern", ["![", "[a]("])
def test_compact_time_grows_linearly(web_tool, pattern):
    small = _seconds(web_tool.Tools._compact, pattern * (100_000 // len(pattern)))
    large = _seconds(web_tool.Tools._compact, pattern * (1_000_000 // len(pattern)))
    assert large < max(small, 0.005) * 25


def test_compact_still_strips_images_and_links(web_tool):
    text = "a ![x](u) b [text](http://u) c [no link] d [open](unclosed ![also"
    assert web_tool.Tools._compact(text) == "a  b text c [no link] d [open](unclosed ![also"
    assert web_tool.Tools._compact("[![img](a)](b)") == ""


# --- edit_docx / edit_pptx: the attached file and the edits ------------------------------------


@pytest.mark.parametrize("tool", [docx_tool, pptx_tool], ids=["docx", "pptx"])
def test_a_file_with_more_than_ten_megabytes_of_xml_is_refused(tool):
    bomb = fixtures.docx_bomb(12) if tool is docx_tool else _pptx_bomb(12)
    with pytest.raises(ValueError, match="unpacks to"):
        chat_files.check_archive(bomb)


def _pptx_bomb(mb: int) -> bytes:
    from benchmarks.resources.components import _pptx_bomb as make_bomb

    return make_bomb(mb)


def test_an_oversized_upload_is_refused():
    with pytest.raises(ValueError, match="cannot be edited"):
        chat_files.check_archive(b"0" * (chat_files.MAX_FILE_BYTES + 1))


@pytest.mark.parametrize("tool", [docx_tool, pptx_tool], ids=["docx", "pptx"])
def test_a_normal_file_and_a_non_archive_pass_the_check(tool):
    data = fixtures.docx_bytes(50) if tool is docx_tool else fixtures.pptx_bytes(5)
    chat_files.check_archive(data)
    chat_files.check_archive(b"not a zip file")  # the library reports that one


@pytest.mark.parametrize("tool", [docx_tool, pptx_tool], ids=["docx", "pptx"])
def test_too_many_edits_and_edit_texts_that_are_too_long_are_refused(tool):
    with pytest.raises(tool.EditError, match=r"at most.*read_(docx|pptx) again"):
        tool.coerce_edits([{"action": "delete_paragraph", "paragraph": 1}] * (tool.MAX_EDITS + 1))
    with pytest.raises(tool.EditError, match="longer than"):
        tool.coerce_edits([{"action": "rewrite", "paragraph": 1, "text": "x" * (tool.MAX_EDITS_CHARS + 1)}])
    with pytest.raises(tool.EditError, match="longer than"):
        tool.coerce_edits([{"action": "insert", "paragraph": 1, "text": ["x" * (tool.MAX_EDITS_CHARS + 1)]}])
    assert len(tool.coerce_edits([{"action": "delete_paragraph", "paragraph": 1}] * tool.MAX_EDITS)) == tool.MAX_EDITS


@pytest.mark.slow
@pytest.mark.parametrize("tool", [docx_tool, pptx_tool], ids=["docx", "pptx"])
def test_the_word_diff_of_a_huge_paragraph_is_bounded(tool):
    old = fixtures.plain_text(200_000)
    elapsed = _seconds(tool._diff_spans, old, old[::-1])
    assert elapsed < 2.0
    assert tool._diff_spans(old, old) == []


@pytest.mark.parametrize("tool", [docx_tool, pptx_tool], ids=["docx", "pptx"])
def test_the_word_diff_still_finds_small_changes(tool):
    assert tool._diff_spans("der grosse Hund", "der kleine Hund") == [[4, 10, "kleine"]]


@pytest.mark.slow
def test_two_hundred_replacements_in_a_big_document_do_not_rescan_it_each_time():
    doc = Document_from(fixtures.docx_bytes(3000))
    edits = [{"action": "replace", "find": f"Absatz {n}.", "replace": f"Absatz {n} (geprüft)."} for n in range(5, 205)]
    start = time.perf_counter()
    _summary, errors, _report, data, problem, _changes = docx_tool.edit_document(doc, edits, "Bot", True)
    assert not errors and not problem and data
    assert time.perf_counter() - start < 5.0


def Document_from(data: bytes):
    from docx import Document

    return Document(io.BytesIO(data))


def test_the_file_is_checked_when_it_is_loaded(owui):
    owui.files.add("f", "u", "bomb.docx")
    owui.storage.objects["f_bomb.docx"] = fixtures.docx_bomb(12)
    with pytest.raises(ValueError, match="unpacks to"):
        asyncio.run(chat_files.load_file("f", "u", checked=True))


# --- review round: the page list, the render parse, the diff budget, the edit size ----------------


def test_a_huge_page_range_is_clamped_before_it_is_expanded():
    start = time.perf_counter()
    assert libreoffice.parse_pages("1-20000000", total=8, limit=5) == [1, 2, 3, 4, 5]
    assert libreoffice.parse_pages("0-3,7-99999999999", total=8, limit=10) == [1, 2, 3, 7, 8]
    assert time.perf_counter() - start < 0.1


def test_render_pptx_parses_the_deck_in_a_worker_thread_under_the_parse_slot(monkeypatch):
    import threading

    import pptx

    seen = {}
    real = pptx.Presentation

    def spy(*args):
        seen["thread"] = threading.current_thread()
        seen["slots_free"] = pptx_tool._PARSE_SLOTS._value
        return real(*args)

    monkeypatch.setattr(pptx, "Presentation", spy)
    tools = FILES_TOOL.Tools()
    data = fixtures.pptx_bytes(2)

    async def fetch(*_a, **_kw):
        return data, "a.pptx", "f1", None, False

    from kdkp_office import office_service

    tools._pptx_fetch = fetch
    monkeypatch.setattr(
        office_service,
        "convert_with_libreoffice",
        lambda *_a: (_ for _ in ()).throw(office_service.RenderError("stop")),
    )
    asyncio.run(tools.render_pptx(slides="1"))
    assert seen["thread"] is not threading.main_thread()
    assert seen["slots_free"] < 2


def _repetitive_doc(paragraphs: int, words: int) -> bytes:
    from docx import Document

    doc = Document()
    for i in range(paragraphs):
        doc.add_paragraph(" ".join(f"Wort{(i + j) % 3}" for j in range(words)))
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


@pytest.mark.slow
def test_ten_big_rewrites_in_one_call_share_one_diff_budget():
    doc = Document_from(_repetitive_doc(10, 450))
    edits = [
        {"action": "rewrite", "paragraph": n, "text": " ".join(f"Neu{(n + j) % 3}" for j in range(450))}
        for n in range(1, 11)
    ]
    start = time.perf_counter()
    _summary, errors, _report, data, problem, _changes = docx_tool.edit_document(doc, edits, "Bot", True)
    assert not errors and not problem and data
    assert time.perf_counter() - start < 3.0


def test_the_diff_budget_falls_back_to_a_whole_paragraph_replacement():
    token = docx_tool._DIFF_BUDGET.set([10])
    try:
        assert docx_tool._diff_spans("alt eins zwei", "neu eins zwei drei") == [[0, 13, "neu eins zwei drei"]]
    finally:
        docx_tool._DIFF_BUDGET.reset(token)


def test_web_pages_are_compacted_in_a_worker_thread(web_tool, monkeypatch):
    import threading

    threads = []
    real = web_tool.Tools._compact

    def spy(text):
        threads.append(threading.current_thread())
        return real(text)

    monkeypatch.setattr(web_tool.Tools, "_compact", staticmethod(spy))

    async def search(**_kw):
        return '[{"title": "t", "link": "https://x", "snippet": "s"}]'

    async def fetch(_request, _url):
        return "Seite [a](u) " * 100, []

    async def event_call(_event):
        return {"value": "frage"}

    async def emit(_event):
        return None

    monkeypatch.setattr(web_tool, "builtin_search_web", search)
    monkeypatch.setattr(web_tool, "get_content_from_url", fetch)
    tools = web_tool.Tools()
    tools.valves.enforce_web_search_permission = False
    asyncio.run(
        tools.search_web(
            "frage", 3, __request__=object(), __user__={"id": "u"}, __event_emitter__=emit, __event_call__=event_call
        )
    )
    assert threads and all(t is not threading.main_thread() for t in threads)


@pytest.mark.slow
@pytest.mark.parametrize("pattern", ["[[[[]", "![![", "[[]("])
def test_compact_is_linear_on_nested_unclosed_brackets(web_tool, pattern):
    small = _seconds(web_tool.Tools._compact, pattern * (100_000 // len(pattern)))
    large = _seconds(web_tool.Tools._compact, pattern * (1_000_000 // len(pattern)))
    assert large < max(small, 0.005) * 25
    assert large < 2.0


def test_a_very_long_page_list_is_refused_before_it_is_parsed():
    start = time.perf_counter()
    with pytest.raises(libreoffice.RenderError, match="too long"):
        libreoffice.parse_pages("1-1000," * 14000, total=1000, limit=5)
    assert time.perf_counter() - start < 0.05
    assert libreoffice.parse_pages("1-3,5", total=8, limit=10) == [1, 2, 3, 5]
