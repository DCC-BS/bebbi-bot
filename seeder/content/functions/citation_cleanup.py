"""
title: Quellennummern bereinigen
author: Yanick Schraner
version: 0.3.0
description: Entfernt Quellennummern [n] ohne Quelle und macht aus [Quellenname] die Nummer der Quelle.
required_open_webui_version: 0.12.3
global: true
"""

# Runs after every answer (outlet) and removes each citation marker [n] that has no source behind it. Such markers
# render as plain text, never as a badge: a count the model put in brackets ([276]), an internal document number
# ([410807]), a list position past the last source ([35] with 30 sources) or [1] in an answer without any sources
# (e2e sweeps 2026-10-20: 180 such markers in 690 chats, README.md in this repo, mcp_citations.py).
#
# Knows nothing about the MCP servers or tools: it numbers the message's sources the way the frontend does
# (utils/citations.ts getCitations: one number per unique metadata.source; since 0.13.5 the number saved with the
# source, `citation_ids`, shared by all turns of the chat and so with gaps: a second turn can cite [3] and [4] with
# two sources of its own, else the position) and keeps exactly those numbers. Markdown links ([1](https://...)) and code (fenced or inline) are left alone.
#
# It also turns a source written by name, "[SG_165.100.md · § 2]", into its number: the rag_citations hook hands a
# sub-agent's text to the parent with its markers as [<source label>], and models sometimes cite a file by its name.
# Only brackets whose every part ("; "-separated) is the label of a source of the message, or the file part of one
# (before " · "), change.
#
# Load-bearing details:
#   * The frontend sends each message with its `sources` to /api/chat/completed and applies the content the outlet
#     returns (Chat.svelte chatCompletedHandler); the corrected text is what is saved.
#   * Only the last assistant message is changed: earlier ones were cleaned when they were answered.

import re

from pydantic import BaseModel, Field

from kdkp_web_utils import source_numbers

# The space in front belongs to the marker: "Text [276]." becomes "Text.", not "Text .".
MARKER = re.compile(r"([ \t]?)\[(\d+(?:\s*,\s*\d+)*)\](?!\()")
# CommonMark fenced code blocks (3+ backticks or tildes, matched by length) and inline code spans (1+ backticks).
CODE = re.compile(
    r"(?m)^[ \t]{0,3}(`{3,}|~{3,})[^\n]*\n.*?(?:^[ \t]{0,3}\1[ \t]*(?:\n|\Z)|\Z)|(`+)(?!`)(?:(?!\2)[^\n])+\2",
    re.DOTALL,
)


LABEL = re.compile(r"\[([^\[\]\n]{3,300})\](?!\()")


def numbered(sources: list | None) -> dict[int, str]:
    """{citation number: label} as the frontend gives them, labelled like the badge (metadata.name, else the source's
    name, else the key)."""
    return {number: label for number, (_, label) in source_numbers(sources).items()}


def source_labels(sources: list | None) -> list[str]:
    """The label of each citation number, 1 up to the highest one; a number nobody holds has an empty label."""
    labels = numbered(sources)
    return [labels.get(n, "") for n in range(1, max(labels, default=0) + 1)]


def _key(label: str) -> str:
    return re.sub(r"\s+", " ", label).strip().casefold()


def _as_labels(labels) -> dict[int, str]:
    """{number: label} from that dict or from a list (the label of number 1, 2, ...)."""
    items = labels.items() if isinstance(labels, dict) else enumerate(labels or [], 1)
    return {n: label for n, label in items if label}


def resolve_labels(text: str, labels) -> str:
    """[<label>] and [<label>; <label>] as [n] / [n, m]; the file part of a label ("[SG_165.100.md]") gives the
    first number with that file."""
    numbers: dict[str, int] = {}
    for n, label in sorted(_as_labels(labels).items()):
        numbers.setdefault(_key(label), n)
        numbers.setdefault(_key(label.split(" · ", 1)[0]), n)

    def fix(match: re.Match) -> str:
        parts = [_key(p) for p in re.split(r"\s*;\s*", match.group(1)) if p.strip()]
        if not parts or any(p not in numbers for p in parts):
            return match.group(0)
        return f"[{', '.join(str(n) for n in dict.fromkeys(numbers[p] for p in parts))}]"

    return LABEL.sub(fix, text)


def clean(text: str, valid, labels=None) -> tuple[str, int]:
    """(text with [<label>] resolved and without markers that are no citation number, number of numbers removed).
    `valid`: the citation numbers of the message (a count means 1..count)."""
    removed = 0
    valid = set(range(1, valid + 1)) if isinstance(valid, int) else set(valid)

    def fix(match: re.Match) -> str:
        nonlocal removed
        numbers = [n.strip() for n in match.group(2).split(",")]
        kept = [n for n in numbers if int(n) in valid]
        removed += len(numbers) - len(kept)
        if len(kept) == len(numbers):
            return match.group(0)
        return f"{match.group(1)}[{', '.join(kept)}]" if kept else ""

    def prose(chunk: str) -> str:
        return MARKER.sub(fix, resolve_labels(chunk, labels) if labels else chunk)

    parts, last = [], 0
    for code in CODE.finditer(text):
        parts.append(prose(text[last : code.start()]))
        parts.append(code.group(0))
        last = code.end()
    parts.append(prose(text[last:]))
    return "".join(parts), removed


class Filter:
    class Valves(BaseModel):
        enabled: bool = Field(default=True, description="Remove citation markers without a source")

    def __init__(self):
        self.valves = self.Valves()

    def outlet(self, body: dict, __user__: dict | None = None) -> dict:
        if not self.valves.enabled:
            return body
        messages = body.get("messages") or []
        for message in reversed(messages):
            if not isinstance(message, dict) or message.get("role") != "assistant":
                continue
            content = message.get("content")
            if isinstance(content, str) and "[" in content:
                labels = numbered(message.get("sources"))
                message["content"], _ = clean(content, labels, labels)
            break
        return body
