"""
title: Office-Werkzeuge bei Bedarf (Benchmark-Prototyp)
author: Yanick Schraner
version: 0.0.1
description: Adds the seven office tools to a request only when it needs them: an office or PDF file is attached, the message names a document type, a dokumente-* skill is mentioned, or an earlier turn of the chat used an office tool.
required_open_webui_version: 0.12.4
"""

# Benchmark prototype for the `gated-*` models of benchmarks/skills (README, "Open WebUI 0.12.4:
# office skills"). Not seeded. Open WebUI 0.12.4 has no way to bind tools to a skill, so this inlet
# filter stands in for "the office skill brings its tools": the model's toolIds stay empty, so the
# chat's tool picker and active-tool chips stay empty too, and the filter puts the tools into the
# request (`tool_ids` is still in the payload at inlet; utils/middleware.py pops it after the filters).
# Shipping it would also need the tools hidden from the picker (no upstream switch for that; see README).
#
# The trigger is a plain substring test: no regular expressions, linear in the message length.

from pydantic import BaseModel, Field

OFFICE_TOOL_IDS = ["files_tool"]
OFFICE_FUNCTIONS = (
    "create_docx",
    "create_xlsx",
    "create_pptx",
    "create_pdf",
    "read_docx",
    "edit_docx",
    "render_docx",
    "read_pptx",
    "edit_pptx",
    "render_pptx",
    "read_xlsx",
    "edit_xlsx",
)
OFFICE_EXTENSIONS = (".docx", ".pptx", ".xlsx", ".xls", ".pdf")
# Lower-case substrings of the user's last message that point at a file to create or change.
KEYWORDS = (
    "word",
    "excel",
    "powerpoint",
    "pdf",
    "docx",
    "pptx",
    "xlsx",
    "dokument",
    "datei",
    "tabelle",
    "präsentation",
    "folie",
    "merkblatt",
    "vorlage",
    "herunterladen",
    "download",
)
SKILL_MENTIONS = ("<$dokumente",)  # dokumente, and the two skills it replaced

BACKGROUND_TASKS = {
    "title_generation",
    "tags_generation",
    "follow_up_generation",
    "emoji_generation",
    "query_generation",
    "autocomplete_generation",
    "moa_response_generation",
}


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    return ""


def _file_names(files) -> list:
    names = []
    for item in files or []:
        if isinstance(item, dict):
            names.append((item.get("name") or (item.get("file") or {}).get("filename") or "").lower())
    return names


def reason(body: dict, metadata: dict) -> str:
    """Why the office tools are needed, or "" when they are not."""
    files = body.get("files") or metadata.get("files")
    if any(name.endswith(OFFICE_EXTENSIONS) for name in _file_names(files)):
        return "file"
    messages = body.get("messages") or []
    users = [m for m in messages if m.get("role") == "user"]
    last = _text(users[-1].get("content")).lower() if users else ""
    if any(m in last for m in SKILL_MENTIONS):
        return "skill"
    if any(k in last for k in KEYWORDS):
        return "keyword"
    for m in messages[:-1]:
        if m.get("role") == "user" and any(n.endswith(OFFICE_EXTENSIONS) for n in _file_names(m.get("files"))):
            return "history"
        if m.get("role") in ("assistant", "tool") and any(f in str(m) for f in OFFICE_FUNCTIONS):
            return "history"
    return ""


class Filter:
    class Valves(BaseModel):
        # Before office_edit_hint (priority 0), which only adds its note for tools the request has.
        priority: int = Field(default=-10, description="Filter order; lower runs first.")

    def __init__(self):
        self.valves = self.Valves()

    async def inlet(self, body: dict, __metadata__: dict | None = None) -> dict:
        metadata = __metadata__ or {}
        if metadata.get("task") in BACKGROUND_TASKS or not reason(body, metadata):
            return body
        ids = list(body.get("tool_ids") or [])
        body["tool_ids"] = ids + [t for t in OFFICE_TOOL_IDS if t not in ids]
        return body
