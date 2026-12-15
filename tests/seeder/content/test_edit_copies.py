"""One edited copy per uploaded file and chat: later edits overwrite it instead of
adding files to S3. Open WebUI's Files table, Storage and Chats are in-memory fakes."""

import asyncio
import sys
from types import SimpleNamespace

import pytest

from kdkp_office import chat_files
from tests.tool_loader import load_tool

FILES_TOOL = load_tool("files_tool")


@pytest.fixture
def owui(owui):
    owui.files.add("upload", "u1", "Bericht.docx")
    return owui


def _store(data, source, version, chat="chat-1"):
    return asyncio.run(
        chat_files.store_copy(data, "Bericht (bearbeitet).docx", "ct", "u1", "preview", chat, source, version)
    )


def test_first_edit_creates_the_copy_and_later_edits_overwrite_it(owui):
    copy_id, name, overwritten = _store(b"v1", "upload", "irrelevant")
    assert not overwritten and name == "Bericht (bearbeitet).docx"
    assert owui.files.rows[copy_id].meta[chat_files.COPY_MARK]["root"] == "upload"

    same_id, same_name, overwritten = _store(b"v2", copy_id, chat_files.file_version(b"v1"))
    assert (same_id, same_name, overwritten) == (copy_id, name, True)
    assert list(owui.storage.objects.values()) == [b"v2"]  # one object, overwritten
    assert owui.files.rows[copy_id].meta[chat_files.COPY_MARK]["version"] == chat_files.file_version(b"v2")
    assert owui.files.rows[copy_id].meta["size"] == 2


def test_editing_the_original_or_an_old_version_while_a_copy_exists_is_refused(owui):
    copy_id, _, _ = _store(b"v1", "upload", "x")
    with pytest.raises(chat_files.CopyConflict, match="already has an edited copy"):
        _store(b"other", "upload", "x")
    with pytest.raises(chat_files.CopyConflict):
        _store(b"v2", copy_id, "stale")
    assert list(owui.storage.objects.values()) == [b"v1"]


def test_another_chat_gets_its_own_copy(owui):
    first, _, _ = _store(b"a", "upload", "x", chat="chat-1")
    second, _, _ = _store(b"b", "upload", "x", chat="chat-2")
    assert first != second and len(owui.storage.objects) == 2


def test_parallel_edits_of_the_same_copy_one_wins(owui):
    copy_id, _, _ = _store(b"v1", "upload", "x")
    version = chat_files.file_version(b"v1")

    async def both():
        return await asyncio.gather(
            chat_files.store_copy(b"A", "n", "ct", "u1", "p", "chat-1", copy_id, version),
            chat_files.store_copy(b"B", "n", "ct", "u1", "p", "chat-1", copy_id, version),
            return_exceptions=True,
        )

    results = asyncio.run(both())
    assert sum(isinstance(r, chat_files.CopyConflict) for r in results) == 1
    assert len(owui.storage.objects) == 1


@pytest.mark.parametrize("chat_id", ["temporary:abc:0b5d7c1e-6c0f-4f0e-9a51-0d3c3b1f2a77", "local:abc"])
def test_temporary_chats_do_not_track_copies(owui, chat_id):
    _store(b"a", "upload", "x", chat=chat_id)
    _store(b"b", "upload", "x", chat=chat_id)
    assert len(owui.storage.objects) == 2  # nothing persists beyond the reply in a temporary chat


def test_attach_shows_an_overwritten_copy_once_per_reply(owui):
    for size in (10, 20):
        asyncio.run(chat_files.attach("copy", "Bericht (bearbeitet).docx", "ct", size, "chat-1", "msg-1", None))
    assert [(f["id"], f["size"]) for f in owui.chats.messages["msg-1"]["files"]] == [("copy", 20)]
    asyncio.run(chat_files.attach("copy", "Bericht (bearbeitet).docx", "ct", 30, "chat-1", "msg-2", None))
    assert len(owui.chats.messages["msg-2"]["files"]) == 1


def test_copy_root_follows_the_mark(owui):
    copy_id, _, _ = _store(b"v1", "upload", "x")
    assert chat_files.copy_root(owui.files.rows[copy_id]) == "upload"
    assert chat_files.copy_root(owui.files.rows["upload"]) == "upload"


def test_several_edits_in_one_turn_read_before_each_edit_and_share_one_copy(owui):
    import re

    ctx = _merkblatt(owui, ("Titel", "Die Frist beträgt 30 Tage.", "Schluss."), context="full")
    tools = FILES_TOOL.Tools()
    version = lambda text: re.search(r"version ([0-9a-f]{10})", text).group(1)

    first_read = asyncio.run(tools.read_docx(file_name="Merkblatt.docx", **ctx))
    first = asyncio.run(
        tools.edit_docx(
            [{"paragraph": 2, "text": "Die Frist beträgt 60 Tage."}],
            version=version(first_read),
            file_name="Merkblatt.docx",
            **ctx,
        )
    )
    assert first.startswith('Created "Merkblatt (bearbeitet).docx"')
    assert not re.search(r"[0-9a-f]{10}", first)  # no version: the next edit has to read first

    # Editing again with what the model read before is refused: the chat's copy changed.
    stale = asyncio.run(
        tools.edit_docx(
            [{"paragraph": 3, "text": "Ende."}], version=version(first_read), file_name="Merkblatt.docx", **ctx
        )
    )
    assert "is not the current version of 'Merkblatt (bearbeitet).docx'" in stale

    # Reading the upload by its name shows the copy, so the second edit builds on the first.
    second_read = asyncio.run(tools.read_docx(file_name="Merkblatt.docx", **ctx))
    assert second_read.startswith("This chat already has an edited copy") and "60 Tage" in second_read
    second = asyncio.run(
        tools.edit_docx(
            [{"paragraph": 3, "text": "Ende."}], version=version(second_read), file_name="Merkblatt.docx", **ctx
        )
    )
    assert second.startswith('Overwrote this chat\'s edited copy "Merkblatt (bearbeitet).docx"')
    assert len(owui.storage.objects) == 2  # the upload and one copy

    final = asyncio.run(tools.read_docx(file_name="Merkblatt (bearbeitet).docx", **ctx))
    assert "60 Tage" in final and "[3] Ende." in final


def test_a_name_only_finds_files_of_this_chat(owui):
    # A file with the same name from another chat, and one copy made in this chat.
    owui.files.add("elsewhere", "u1", "Bericht_korrigiert.docx")
    owui.files.add(
        "other-chat-copy",
        "u1",
        "Bericht (bearbeitet).docx",
        {chat_files.COPY_MARK: {"root": "upload", "chat_id": "chat-2"}},
    )
    owui.files.add(
        "this-chat-copy",
        "u1",
        "Bericht (bearbeitet).docx",
        {chat_files.COPY_MARK: {"root": "upload", "chat_id": "chat-1"}},
    )
    files = [{"type": "file", "id": "upload", "name": "Bericht.docx"}]
    find = lambda name: asyncio.run(chat_files.find_file("u1", name, files, "chat-1", (".docx", ".pptx", ".xlsx")))[0]
    assert find("Bericht_korrigiert.docx") is None
    assert find("Bericht (bearbeitet).docx") == ("this-chat-copy", "Bericht (bearbeitet).docx")
    assert find("Bericht.docx") == ("upload", "Bericht.docx")


def test_a_knowledge_base_file_is_found_by_its_id(owui):
    owui.files.add("kb-form", "admin", "Checkliste.Allgemein1.doc")
    files = [{"type": "file", "id": "upload", "name": "Bericht.docx"}]
    find = lambda name, ext=(".docx", ".doc"): asyncio.run(chat_files.find_file("u1", name, files, "chat-1", ext))[0]
    assert find("kb-form") == ("kb-form", "Checkliste.Allgemein1.doc")
    assert find("kb-form", (".pptx",)) is None  # wrong type
    assert find("missing-id") is None
    assert find("Bericht.docx") == ("upload", "Bericht.docx")  # names of chat files still win


def test_a_form_from_a_knowledge_base_is_filled_into_a_chat_copy(owui, monkeypatch):
    import io as _io
    import re

    from docx import Document

    doc = Document()
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "1. Was ist der Inhalt der Vorlage?"
    buf = _io.BytesIO()
    doc.save(buf)
    owui.files.add("kb-form", "admin", "Checkliste.docx")
    owui.storage.objects["kb-form_Checkliste.docx"] = buf.getvalue()

    async def reader(_uid):
        return SimpleNamespace(id="u1", role="user")

    granted = []

    async def has_access(file_id, access_type, user):
        granted.append((file_id, access_type))
        return file_id == "kb-form"

    monkeypatch.setattr(sys.modules["open_webui.models.users"], "Users", SimpleNamespace(get_user_by_id=reader))
    monkeypatch.setattr(sys.modules["open_webui.utils.access_control.files"], "has_access_to_file", has_access)
    ctx = {"__user__": {"id": "u1"}, "__files__": [], "__chat_id__": "chat-1"}
    tools = FILES_TOOL.Tools()

    read = asyncio.run(tools.read_docx(file_name="kb-form", **ctx))
    assert "| (leeres Feld)" in read and ("kb-form", "read") in granted
    version = re.search(r"version ([0-9a-f]{10})", read).group(1)
    result = asyncio.run(
        tools.edit_docx(
            [{"action": "rewrite", "paragraph": 2, "text": "Erfüllt."}], version=version, file_name="kb-form", **ctx
        )
    )
    assert result.startswith('Created "Checkliste (bearbeitet).docx"')
    assert owui.storage.objects["kb-form_Checkliste.docx"] == buf.getvalue()  # the template stays as it was


def _merkblatt(owui, paragraphs=("Titel", "Die Frist beträgt 30 Tage."), context=None):
    """An uploaded Word file and the tool context of a chat with it."""
    import io as _io

    from docx import Document

    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    buf = _io.BytesIO()
    doc.save(buf)
    owui.files.add("orig", "u1", "Merkblatt.docx")
    owui.storage.objects["orig_Merkblatt.docx"] = buf.getvalue()
    owui.files.rows["orig"].path = "s3://bucket/orig_Merkblatt.docx"
    entry = {"type": "file", "id": "orig", "name": "Merkblatt.docx"}
    if context is not None:
        entry["context"] = context
    return {"__user__": {"id": "u1"}, "__files__": [entry], "__chat_id__": "chat-1"}


def test_an_upload_in_focused_retrieval_mode_is_edited(owui):
    import re

    ctx = _merkblatt(owui)
    tools = FILES_TOOL.Tools()
    read = asyncio.run(tools.read_docx(file_name="Merkblatt.docx", **ctx))
    version = re.search(r"version ([0-9a-f]{10})", read).group(1)
    result = asyncio.run(
        tools.edit_docx([{"paragraph": 2, "text": "Die Frist beträgt 60 Tage."}], version=version, **ctx)
    )
    assert result.startswith('Created "Merkblatt (bearbeitet).docx"')


def test_a_failed_metadata_update_is_an_error(owui, monkeypatch):
    copy_id, _, _ = _store(b"v1", "upload", "x")

    async def missing(*_args):
        return None

    monkeypatch.setattr(owui.files, "update_file_metadata_by_id", missing)
    with pytest.raises(Exception, match="could not") as caught:
        _store(b"v2", copy_id, chat_files.file_version(b"v1"))
    assert not isinstance(caught.value, chat_files.CopyConflict)


def test_edit_docx_reports_a_failed_store(owui, monkeypatch):
    import re

    ctx = _merkblatt(owui)

    async def missing(*_args):
        return None

    monkeypatch.setattr(owui.files, "insert_new_file", missing)
    tools = FILES_TOOL.Tools()
    read = asyncio.run(tools.read_docx(file_name="Merkblatt.docx", **ctx))
    version = re.search(r"version ([0-9a-f]{10})", read).group(1)
    result = asyncio.run(
        tools.edit_docx([{"paragraph": 2, "text": "Die Frist beträgt 60 Tage."}], version=version, **ctx)
    )
    assert result.startswith("The document was edited but could not be stored")
    assert "msg" not in str(owui.chats.messages)
