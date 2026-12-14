"""Old office formats (.doc, .ppt, .xls): the read_*/edit_* tools convert them with LibreOffice.

A user uploaded a checklist as .doc and asked to fill it. edit_docx refused .doc, the model
fell back to create_docx, and the create guard told it to read a different .docx in the chat.
"""

import asyncio
import io
import re
import shutil

import pytest

from kdkp_office import chat_files, office_service
from kdkp_office.libreoffice import convert_with_libreoffice
from kdkp_office.names import edited_name
from tests.tool_loader import load_tool

FILES_TOOL = load_tool("files_tool")
needs_libreoffice = pytest.mark.skipif(
    not (shutil.which("soffice") or shutil.which("libreoffice")), reason="LibreOffice is not installed"
)


def _version(text: str) -> str:
    return re.search(r"version ([0-9a-f]{10})", text).group(1)


def test_the_edited_copy_of_an_old_file_gets_the_new_extension():
    assert edited_name("Checkliste.Allgemein1.doc", None, ".docx") == "Checkliste.Allgemein1 (bearbeitet).docx"
    assert edited_name("Folien.ppt", None, ".pptx") == "Folien (bearbeitet).pptx"
    assert edited_name("Budget.xls", None, ".xlsx") == "Budget (bearbeitet).xlsx"
    assert edited_name("Bericht.docx", None, ".docx") == "Bericht (bearbeitet).docx"


def test_a_converted_file_keeps_the_version_of_the_upload():
    converted = chat_files.Converted(b"converted bytes")
    converted.source_version = chat_files.file_version(b"upload")
    assert chat_files.file_version(converted) == chat_files.file_version(b"upload")
    assert chat_files.file_version(bytes(converted)) != chat_files.file_version(b"upload")


def test_the_create_guard_names_no_single_file_when_several_are_attached():
    tools = FILES_TOOL.Tools()
    files = [
        {"type": "file", "id": "1", "name": "RR-Bericht.docx"},
        {"type": "file", "id": "2", "name": "Projektauftrag.docx"},
        {"type": "file", "id": "3", "name": "Checkliste.doc"},
    ]
    result = asyncio.run(tools.create_docx(content="# Titel", __user__={"id": "u"}, __files__=files))
    assert "No file was created" in result and "Checkliste.doc" in result
    assert "read_docx(file_name=" not in result  # the model chooses; the last file is often the wrong one
    assert "converted automatically" in result and "new_document=true" in result


@pytest.mark.parametrize(
    ("method", "args", "attached"),
    [("create_docx", {"content": "# T"}, "A.doc"), ("create_pptx", {"content": "## A"}, "A.ppt")],
)
def test_the_create_guard_counts_old_format_uploads(method, args, attached):
    tools = FILES_TOOL.Tools()
    files = [{"type": "file", "id": "1", "name": attached}]
    result = asyncio.run(getattr(tools, method)(**args, __user__={"id": "u"}, __files__=files))
    assert f"file_name={attached!r}" in result


def _upload(owui, file_id: str, name: str, data: bytes) -> dict:
    owui.files.add(file_id, "u1", name)
    owui.storage.objects[f"{file_id}_{name}"] = data
    owui.files.rows[file_id].path = f"s3://bucket/{file_id}_{name}"
    return {
        "__user__": {"id": "u1"},
        "__files__": [{"type": "file", "id": file_id, "name": name}],
        "__chat_id__": "chat-1",
    }


@pytest.fixture
def fresh_cache(monkeypatch):
    monkeypatch.setattr(office_service, "CONVERTED", office_service.TextCache(entries=4, chars=10**9))


@needs_libreoffice
def test_a_doc_checklist_is_read_and_edited_as_docx(owui, fresh_cache):
    from docx import Document

    doc = Document()
    for text in ("Checkliste", "1. Was ist der Inhalt der Vorlage?", "2. Was ist der Nutzen?"):
        doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    legacy = convert_with_libreoffice(buf.getvalue(), ".docx", "doc", 60)
    assert not legacy.startswith(b"PK")  # a real binary .doc, not a zip
    ctx = _upload(owui, "doc1", "Checkliste.doc", legacy)
    tools = FILES_TOOL.Tools()

    read = asyncio.run(tools.read_docx(file_name="Checkliste.doc", **ctx))
    assert "old .doc file" in read and "Was ist der Inhalt" in read
    # Another worker converts again: LibreOffice writes other bytes, the version must not change.
    office_service.CONVERTED.items.clear()
    edit = asyncio.run(
        tools.edit_docx(
            [{"action": "insert", "paragraph": 2, "position": "after", "text": "Status: erfüllt"}],
            version=_version(read),
            file_name="Checkliste.doc",
            **ctx,
        )
    )
    assert edit.startswith('Created "Checkliste (bearbeitet).docx"'), edit

    copy = asyncio.run(tools.read_docx(file_name="Checkliste.doc", **ctx))
    assert copy.startswith("This chat already has an edited copy") and "Status: erfüllt" in copy
    assert "old .doc file" not in copy


@needs_libreoffice
def test_an_xls_is_read_and_edited_as_xlsx(owui, fresh_cache):
    import openpyxl

    wb = openpyxl.Workbook()
    wb.active.append(["Posten", "Betrag"])
    wb.active.append(["Miete", 1000])
    buf = io.BytesIO()
    wb.save(buf)
    legacy = convert_with_libreoffice(buf.getvalue(), ".xlsx", "xls", 60)
    ctx = _upload(owui, "xls1", "Budget.xls", legacy)
    tools = FILES_TOOL.Tools()

    read = asyncio.run(tools.read_xlsx(file_name="Budget.xls", **ctx))
    assert "old .xls file" in read and "Miete" in read
    office_service.CONVERTED.items.clear()
    edit = asyncio.run(
        tools.edit_xlsx([{"cell": "B2", "value": 1200}], version=_version(read), file_name="Budget.xls", **ctx)
    )
    assert 'Created "Budget (bearbeitet).xlsx"' in edit, edit


@needs_libreoffice
def test_a_ppt_is_read_as_pptx(owui, fresh_cache):
    from pptx import Presentation

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Roadmap"
    slide.placeholders[1].text = "Phase 1"
    buf = io.BytesIO()
    prs.save(buf)
    legacy = convert_with_libreoffice(buf.getvalue(), ".pptx", "ppt", 60)
    ctx = _upload(owui, "ppt1", "Folien.ppt", legacy)

    read = asyncio.run(FILES_TOOL.Tools().read_pptx(file_name="Folien.ppt", **ctx))
    assert "old .ppt file" in read and "Roadmap" in read and "Phase 1" in read


def test_a_doc_that_libreoffice_cannot_convert_is_refused_with_a_reason(owui, fresh_cache, monkeypatch):
    from kdkp_office.libreoffice import RenderError

    def broken(*_args):
        raise RenderError("LibreOffice could not convert the file")

    monkeypatch.setattr(office_service, "convert_with_libreoffice", broken)
    ctx = _upload(owui, "doc2", "Kaputt.doc", b"\xd0\xcf\x11\xe0 not really a doc")
    result = asyncio.run(FILES_TOOL.Tools().read_docx(file_name="Kaputt.doc", **ctx))
    assert "could not be opened" in result and "save it as .docx" in result
