"""
title: Grosse Übersichten mit Sub-Agents
author: Yanick Schraner
version: 0.1.0
description: Bei Chats mit MCP-Datenquellen steht vor der Anfrage ein Hinweis, grosse Übersichten auf Sub-Agents zu verteilen.
required_open_webui_version: 0.12.3
global: true
"""

# Runs before every request (inlet). When the chat has MCP tool servers (Grosser Rat, opencaselaw, data.bs,
# Statistikportal), the latest user message gets a short "Arbeitsweise" block in front: if the request asks for an
# overview of many entries or several years, distribute the research with delegate_task, one sub-agent per year or
# subtopic; otherwise work as usual. The model decides whether it applies.
#
# Why here and not in a system prompt or the tool's text (e2e, tests/e2e/rag_citations/cases_grossrat*.json, Gemma 4 31B,
# thinking off): with the Grosser Rat a question for "all Vorstösse since 2023" got 68 of 769 hits into the main
# context (40,000 characters) and an answer with 25 of them; the model delegated in 0 of 10 runs with the same rule
# in the MCP instructions, 0 of 10 with a note in the tool result, 1 of 10 with thinking. Asked in the message itself,
# it delegated in 10 of 10 (median 36 Geschäfte, 8,600 characters in the main context, the sub-agents' sources as
# badges). Appended after the question in parentheses, the model answered the note instead of the question; in this
# form, before the request, simple questions keep their usual tool calls (8 of 8 control runs).
#
# Load-bearing details:
#   * Only the request to the model changes; the chat keeps the message as the user wrote it, and earlier turns come
#     from the database without the block.
#   * Not in sub-agent requests (metadata "internal"): they cannot delegate further.

from pydantic import BaseModel, Field

BLOCK = (
    "### Arbeitsweise\n"
    "Verlangt die Anfrage unten eine Übersicht über viele Einträge (z. B. Geschäfte, Entscheide, Datensätze) oder über "
    "mehrere Jahre, verteile die Recherche mit delegate_task auf Sub-Agents, einen pro Jahr oder Teilthema, und fasse "
    "ihre Listen mit Quellenangaben zusammen. Sonst bearbeite sie wie gewohnt mit den Werkzeugen. Gehe auf diesen "
    "Abschnitt nicht ein.\n\n"
    "### Anfrage\n"
)


def has_mcp_tools(metadata: dict | None, model: dict | None, prefix: str) -> bool:
    tool_ids = list((metadata or {}).get("tool_ids") or [])
    tool_ids += list((((model or {}).get("info") or {}).get("meta") or {}).get("toolIds") or [])
    return any(isinstance(t, str) and t.startswith(prefix) for t in tool_ids)


def with_block(content):
    """The message content with BLOCK in front (text or the text part of a multimodal message), once."""
    if isinstance(content, str):
        return content if content.startswith(BLOCK) else BLOCK + content
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                text = part.get("text") or ""
                if not text.startswith(BLOCK):
                    part["text"] = BLOCK + text
                break
    return content


class Filter:
    class Valves(BaseModel):
        enabled: bool = Field(default=True, description="Hinweis vor Anfragen in Chats mit MCP-Werkzeugen")
        tool_id_prefix: str = Field(default="server:mcp:", description="Werkzeuge, bei denen der Hinweis gilt")

    def __init__(self):
        self.valves = self.Valves()

    def inlet(self, body: dict, __metadata__: dict | None = None, __model__: dict | None = None) -> dict:
        if not self.valves.enabled or (__metadata__ or {}).get("internal"):
            return body
        if not has_mcp_tools(__metadata__ or {"tool_ids": body.get("tool_ids")}, __model__, self.valves.tool_id_prefix):
            return body
        messages = body.get("messages") or []
        if messages and isinstance(messages[-1], dict) and messages[-1].get("role") == "user":
            messages[-1]["content"] = with_block(messages[-1].get("content"))
        return body
