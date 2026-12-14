"""
title: Hinweis Office-Dateien bearbeiten
author: Yanick Schraner
version: 0.1.0
description: Tells the model, with every message that has a Word, PowerPoint or Excel file attached and the matching edit tool active, that it can change that file with read_* and edit_* and should return the changed file.
required_open_webui_version: 0.11.0
global: true
"""

# Why a filter: in the office edit benchmark (benchmarks/office_edit/), Gemma 4 sometimes
# treated an attached file only as a source to cite and answered with a table in the
# chat, even with the system prompt and the office skill (dokumente) telling it to
# edit and return the file. A note on the user's own message, naming the file and the
# tools, is harder to overlook.
#
# The note goes into the messages sent to the model only; the chat stores the user's
# message as typed (inlet runs on the request payload, utils/middleware.py
# process_chat_payload). It runs before Open WebUI takes the files out of the payload,
# so body["files"] still lists them.

from pydantic import BaseModel, Field

from kdkp_web_utils import BACKGROUND_TASKS

TOOLS = {
    ".docx": ("read_docx", "edit_docx"),
    ".pptx": ("read_pptx", "edit_pptx"),
    ".xlsx": ("read_xlsx", "edit_xlsx"),
    # Old formats: the tools convert them with LibreOffice; the edited copy is in the new format.
    ".doc": ("read_docx", "edit_docx"),
    ".ppt": ("read_pptx", "edit_pptx"),
    ".xls": ("read_xlsx", "edit_xlsx"),
}
# The seeded tool that provides read_*/edit_*.
TOOL_ID = "files_tool"


def _office_files(files, tool_ids) -> list:
    """Attached office files whose edit tool is active in this request."""
    names, seen = [], set()
    for item in files or []:
        if not isinstance(item, dict) or item.get("type") not in (None, "file"):
            continue
        name = item.get("name") or (item.get("file") or {}).get("filename") or ""
        ext = name[name.rfind(".") :].lower()
        if ext in TOOLS and TOOL_ID in tool_ids and name not in seen:
            seen.add(name)
            names.append(name)
    return names


def hint(names: list) -> str:
    parts = []
    for name in names:
        read, edit = TOOLS[name[name.rfind(".") :].lower()]
        parts.append(f"«{name}» ({read}, {edit})")
    return (
        "\n\n[Hinweis für den Assistenten, nicht von der nutzenden Person: Angehängt ist "
        + ", ".join(parts)
        + ". Verlangt die Nachricht eine Änderung an dieser Datei, lies sie mit dem read-Werkzeug und ändere sie "
        "mit dem edit-Werkzeug, und gib so die geänderte Datei zurück, statt den Inhalt im Chat zu zeigen. "
        "Geht es nur um Fragen oder eine Auswertung ohne Änderung, antworte normal. Bestimmte Stellen in der Datei "
        "findest du mit grep_files.]"
    )


class Filter:
    class Valves(BaseModel):
        enabled: bool = Field(default=True, description="Add the note to messages with an office file attached.")

    def __init__(self):
        self.valves = self.Valves()

    async def inlet(self, body: dict, __metadata__: dict | None = None) -> dict:
        if not self.valves.enabled or (__metadata__ or {}).get("task") in BACKGROUND_TASKS:
            return body
        # Only for tools this request actually has: a base model without the edit tools, or tools
        # switched off in the chat, would otherwise be told to call tools it does not have.
        tool_ids = set((__metadata__ or {}).get("tool_ids") or body.get("tool_ids") or [])
        names = _office_files(body.get("files") or (__metadata__ or {}).get("files"), tool_ids)
        messages = body.get("messages") or []
        last_user = next((m for m in reversed(messages) if m.get("role") == "user"), None)
        if not names or last_user is None:
            return body
        note = hint(names)
        content = last_user.get("content")
        if isinstance(content, str):
            last_user["content"] = content + note
        elif isinstance(content, list):
            content.append({"type": "text", "text": note.strip()})
        return body
