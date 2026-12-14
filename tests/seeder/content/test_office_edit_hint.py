"""The office edit hint filter: a note on the last user message when an office file is attached."""

import asyncio

from tests.tool_loader import load_function

hint_filter = load_function("office_edit_hint")


ALL_TOOLS = {"tool_ids": ["files_tool"]}


def _run(body, metadata=None, enabled=True):
    f = hint_filter.Filter()
    f.valves.enabled = enabled
    return asyncio.run(f.inlet(body, __metadata__=ALL_TOOLS if metadata is None else metadata))


def test_note_names_the_file_and_its_tools():
    body = {
        "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "Ändere B4."}],
        "files": [{"type": "file", "name": "Budget.xlsx"}, {"type": "file", "name": "notes.pdf"}],
    }
    text = _run(body)["messages"][-1]["content"]
    assert text.startswith("Ändere B4.") and "«Budget.xlsx» (read_xlsx, edit_xlsx)" in text and "notes.pdf" not in text


def test_no_note_without_office_files_for_background_tasks_or_when_disabled():
    plain = {"messages": [{"role": "user", "content": "Hallo"}], "files": [{"type": "file", "name": "a.pdf"}]}
    assert _run(plain)["messages"][-1]["content"] == "Hallo"
    office = {"messages": [{"role": "user", "content": "Hallo"}], "files": [{"type": "file", "name": "a.docx"}]}
    assert _run(office, {**ALL_TOOLS, "task": "title_generation"})["messages"][-1]["content"] == "Hallo"
    assert _run(office, enabled=False)["messages"][-1]["content"] == "Hallo"


def test_multimodal_content_gets_a_text_part():
    body = {
        "messages": [{"role": "user", "content": [{"type": "text", "text": "Kürze das."}]}],
        "files": [{"type": "file", "file": {"filename": "Deck.pptx"}}],
    }
    parts = _run(body)["messages"][-1]["content"]
    assert len(parts) == 2 and "edit_pptx" in parts[1]["text"]


def test_no_note_when_the_edit_tool_is_not_active():
    # A base model without tools, or tools switched off in the chat: the note would point to tools the model lacks.
    body = {
        "messages": [{"role": "user", "content": "Ändere B4."}],
        "files": [{"type": "file", "name": "Budget.xlsx"}, {"type": "file", "name": "Bericht.docx"}],
    }
    assert _run(body, {"tool_ids": []})["messages"][-1]["content"] == "Ändere B4."
