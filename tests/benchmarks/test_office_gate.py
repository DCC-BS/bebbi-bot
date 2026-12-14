"""office_gate.py (benchmarks/skills): when the office tools are added to a request."""

import asyncio

import pytest

import tests.tool_loader  # noqa: F401  (pydantic stand-in)
from benchmarks.skills import office_gate as g


def body(text: str, files=None, history=()) -> dict:
    return {"messages": [*history, {"role": "user", "content": text}], "files": files or [], "tool_ids": []}


@pytest.mark.parametrize(
    ("request_body", "expected"),
    [
        (body("Erstelle ein Word-Dokument über die Veloroute."), "keyword"),
        (body("Mach daraus eine PDF."), "keyword"),
        (body("Ändere die Frist.", files=[{"type": "file", "name": "Verfügung.DOCX"}]), "file"),
        (body("Fass zusammen.", files=[{"type": "file", "file": {"filename": "bericht.pdf"}}]), "file"),
        (body("<$dokumente-bearbeiten|Bearbeiten> bitte"), "skill"),
        (
            body(
                "Und jetzt noch kürzer.",
                history=[{"role": "assistant", "content": '<details type="tool_calls" name="edit_docx">'}],
            ),
            "history",
        ),
        (body("Wie heisst die Hauptstadt der Schweiz?"), ""),
        (body("Was ist 17 mal 23?"), ""),
        (body("Ich brauche drei Regeln fürs Velo-Parkieren als Aushang."), ""),
    ],
)
def test_reason(request_body, expected):
    assert g.reason(request_body, {}) == expected


def test_inlet_adds_tools_once_and_keeps_others():
    b = body("Erstelle eine Excel-Tabelle.")
    b["tool_ids"] = ["web_search_rewrite_tool", "files_tool"]
    out = asyncio.run(g.Filter().inlet(b, {}))
    assert out["tool_ids"][0] == "web_search_rewrite_tool"
    assert sorted(out["tool_ids"]) == sorted({"web_search_rewrite_tool", *g.OFFICE_TOOL_IDS})


def test_inlet_leaves_background_tasks_and_plain_requests():
    for metadata, text in (({"task": "title_generation"}, "Word-Dokument"), ({}, "Sag kurz Hallo.")):
        out = asyncio.run(g.Filter().inlet(body(text), metadata))
        assert out["tool_ids"] == []


def test_runs_before_office_edit_hint():
    assert g.Filter().valves.priority < 0
