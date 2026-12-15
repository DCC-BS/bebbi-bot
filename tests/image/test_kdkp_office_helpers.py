"""The helpers the office tools share (kdkp_office.chat_files, names, xlsx_formulas, the lazy package).

Open WebUI's Files, Storage, Chats and Users are in-memory fakes in sys.modules. How the edit tools use
these helpers together (one copy per upload and chat, lookups by name) is tested in
tests/seeder/content/test_edit_copies.py.
"""

import asyncio
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kdkp_office import chat_files, names, xlsx_formulas

SITE_PACKAGES = Path(__file__).resolve().parents[2] / "image" / "site-packages"


# --- chat_files.persist / upload ---------------------------------------------------------------


def test_persist_uploads_in_a_thread_and_stores_the_meta(owui):
    import threading

    file_id = asyncio.run(chat_files.persist(b"data", "a.docx", "ct", "u1", "preview", {"kdkp_edit": {"root": "r"}}))
    row = owui.files.rows[file_id]
    assert row.user_id == "u1" and row.data == {"content": "preview"}
    assert row.meta == {"name": "a.docx", "content_type": "ct", "size": 4, "kdkp_edit": {"root": "r"}}
    assert owui.storage.objects == {f"{file_id}_a.docx": b"data"}
    assert owui.storage.threads[0] is not threading.main_thread()  # S3 upload blocks; not on the event loop


def test_persist_refuses_a_missing_file_record(owui):
    owui.files.insert_result = None
    with pytest.raises(RuntimeError, match="could not be created"):
        asyncio.run(chat_files.persist(b"data", "a.pdf", "application/pdf", "u1"))


# --- chat_files.attach -------------------------------------------------------------------------


@pytest.mark.parametrize("verb", ["gespeichert", "erstellt"])
def test_attach_emits_the_chip_and_the_status_with_the_callers_verb(owui, verb):
    events = []

    async def emitter(event):
        events.append(event)

    kwargs = {} if verb == "gespeichert" else {"verb": verb}
    asyncio.run(chat_files.attach("f1", "Bericht.pdf", "application/pdf", 3, "chat-1", "m1", emitter, **kwargs))
    assert [f["id"] for f in owui.chats.messages["m1"]["files"]] == ["f1"]
    assert events[0]["type"] == "chat:message:files" and events[0]["data"]["files"][0]["id"] == "f1"
    assert events[1]["data"] == {"description": f"Bericht.pdf {verb}", "done": True}


@pytest.mark.parametrize("chat_id", ["temporary:abc:0b5d7c1e-6c0f-4f0e-9a51-0d3c3b1f2a77", "local:abc"])
def test_attach_in_a_temporary_chat_only_emits(owui, chat_id):
    events = []

    async def emitter(event):
        events.append(event)

    asyncio.run(chat_files.attach("f1", "a.xlsx", "ct", 3, chat_id, "m1", emitter))
    assert owui.chats.messages == {}
    assert [f["id"] for f in events[0]["data"]["files"]] == ["f1"]


# --- chat_files.load_file / check_archive ------------------------------------------------------


def _stored(owui, user_id, data):
    owui.storage.objects["f_a.docx"] = data
    owui.files.rows["f"] = SimpleNamespace(id="f", user_id=user_id, path="s3://bucket/f_a.docx")


def test_load_file_unchecked_reads_the_whole_file(owui, monkeypatch):
    monkeypatch.setattr(chat_files, "MAX_FILE_BYTES", 3)
    _stored(owui, "u1", b"12345")
    assert asyncio.run(chat_files.load_file("f", "u1")) == b"12345"


def test_load_file_checked_refuses_a_file_over_the_limit(owui, monkeypatch):
    monkeypatch.setattr(chat_files, "MAX_FILE_BYTES", 3)
    _stored(owui, "u1", b"12345")
    with pytest.raises(ValueError, match="cannot be edited"):
        asyncio.run(chat_files.load_file("f", "u1", checked=True))


def test_load_file_needs_read_access(owui):
    _stored(owui, "someone-else", b"x")
    with pytest.raises(PermissionError):
        asyncio.run(chat_files.load_file("f", "u1"))
    with pytest.raises(LookupError):
        asyncio.run(chat_files.load_file("gone", "u1"))


def test_user_id_of_reads_a_dict_or_an_object():
    assert chat_files.user_id_of({"id": "u1"}) == "u1"
    assert chat_files.user_id_of(SimpleNamespace(id="u2")) == "u2"
    assert chat_files.user_id_of(None) is None


def test_attached_like_lists_uploads_of_one_type():
    files = [
        {"type": "file", "name": "a.docx"},
        {"file": {"filename": "B.DOCX"}},
        {"type": "image", "name": "c.docx"},
        {"type": "file", "name": "d.pdf"},
    ]
    assert chat_files.attached_like(files, ".docx") == ["a.docx", "B.DOCX"]


def test_chat_files_treats_empty_like_none():
    assert asyncio.run(chat_files.chat_files([], None)) == asyncio.run(chat_files.chat_files(None, None)) == []


def test_pick_file_prefers_named_then_newest():
    candidates = [("3", "b.docx"), ("2", "notes.pdf"), ("1", "a.docx")]
    assert chat_files.pick_file(candidates, None, (".docx",)) == ("3", "b.docx")
    assert chat_files.pick_file(candidates, "a", (".docx",)) == ("1", "a.docx")
    assert chat_files.pick_file(candidates, "A.DOCX", (".docx",)) == ("1", "a.docx")
    assert chat_files.pick_file(candidates, "fehlt.docx", (".docx",)) is None


# --- names -------------------------------------------------------------------------------------


def test_a_pdf_name_is_cleaned_like_the_other_types():
    # The PDF tool used to keep "/" and control characters, which end up in the storage path.
    assert names.safe_name("Bericht 2026/Entwurf\n", "dokument", ".pdf") == "Bericht 2026-Entwurf.pdf"
    assert names.safe_name("  ", "dokument", ".pdf") == "dokument.pdf"


# --- xlsx_formulas -----------------------------------------------------------------------------


def test_sanitize_formula_translates_german_and_checks_sheets():
    assert xlsx_formulas.sanitize_formula("=SUMME(A1;A2)", ["Daten"]) == "=SUM(A1,A2)"
    with pytest.raises(ValueError, match="does not exist"):
        xlsx_formulas.sanitize_formula("=Fehlt!A1", ["Daten"])
    assert xlsx_formulas.clean_text("a\x00b", limit=1) == "a"


# --- the package -------------------------------------------------------------------------------


def test_the_helper_modules_do_not_load_the_renderers():
    code = (
        "import sys, kdkp_office.chat_files, kdkp_office.names, kdkp_office.libreoffice, kdkp_office.xlsx_formulas;"
        "print(sorted(m for m in ('docx', 'pptx', 'weasyprint') if m in sys.modules))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, env={"PYTHONPATH": str(SITE_PACKAGES)}
    )
    assert out.stdout.strip() == "[]"


def test_the_renderers_still_load_from_the_package():
    from kdkp_office import markdown_to_docx

    assert markdown_to_docx.__module__ == "kdkp_office.word"
    with pytest.raises(AttributeError):
        _ = __import__("kdkp_office").no_such_name
