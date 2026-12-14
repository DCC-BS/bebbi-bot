"""The create_* tools point to edit_* when a file of the same type is attached.

In end-to-end tests Gemma 4 sometimes rebuilt an attached Word file with create_docx
from the extracted text instead of editing it, losing its layout and tracked changes.
"""

import asyncio

import pytest

from tests.tool_loader import load_tool

CASES = [
    ("create_docx", {"content": "# Titel"}, "Bericht.docx", "edit_docx"),
    ("create_pptx", {"content": "## A"}, "Deck.pptx", "edit_pptx"),
    ("create_xlsx", {"rows": [[1]]}, "Budget.xlsx", "edit_xlsx"),
]


@pytest.mark.parametrize(("method", "args", "attached", "editor"), CASES)
def test_create_points_to_edit_when_the_same_type_is_attached(method, args, attached, editor):
    tools = load_tool("files_tool").Tools()
    files = [{"type": "file", "id": "1", "name": attached}, {"type": "file", "id": "2", "name": "notes.pdf"}]
    result = asyncio.run(getattr(tools, method)(**args, __user__={"id": "u"}, __files__=files))
    assert attached in result and editor in result and "new_document=true" in result


@pytest.mark.parametrize(("method", "args", "attached", "editor"), CASES)
def test_new_document_true_or_another_type_or_empty_list_passes_the_guard(method, args, attached, editor):
    tools = load_tool("files_tool").Tools()
    other = [{"type": "file", "id": "2", "name": "notes.pdf"}]
    same = [{"type": "file", "id": "1", "name": attached}]
    for files, flag in ((other, False), (same, True), ([], False), (None, False)):
        # No user id: the tool stops right after the guard, before writing a file.
        result = asyncio.run(getattr(tools, method)(**args, new_document=flag, __user__=None, __files__=files))
        assert editor not in result and "new_document=true" not in result
