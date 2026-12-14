"""Rendering and recalculation through headless LibreOffice.

Runs against the LibreOffice installed on the machine; skipped where there is none.
The Open WebUI image installs it (Dockerfile).
"""

import asyncio
import base64
import io
import re
import shutil
import subprocess

import pytest
from docx import Document
from docx.enum.text import WD_BREAK
from openpyxl import Workbook

from kdkp_office import docx_edit, libreoffice, pptx_edit, xlsx_edit
from tests.conftest import needs_libreoffice
from tests.seeder.content.test_edit_pptx_tool import _deck
from tests.tool_loader import load_tool

FILES_TOOL = load_tool("files_tool")


docx_tool = docx_edit
pptx_tool = pptx_edit
xlsx_tool = xlsx_edit


def _libreoffice_version() -> tuple[int, int]:
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        return (0, 0)
    out = subprocess.run([exe, "--version"], capture_output=True, text=True, check=False).stdout
    m = re.search(r"(\d+)\.(\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def _bytes(document) -> bytes:
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


def _tools_reading(data: bytes, name: str):
    tools = FILES_TOOL.Tools()

    async def fetch(*_args):
        return data, name, "file-id", None, False

    setattr(tools, f"_{name.rsplit('.', 1)[1]}_fetch", fetch)
    return tools


@pytest.mark.parametrize(
    "spec,expected",
    [("", [1, 2, 3, 4]), ("2", [2]), ("1-3,5", [1, 2, 3]), ("3,3,1", [3, 1]), ("4-9", [4])],
)
def test_parse_pages(spec, expected):
    assert libreoffice.parse_pages(spec, total=4, limit=10) == expected[:10]


def test_parse_pages_errors():
    with pytest.raises(libreoffice.RenderError, match="page list"):
        libreoffice.parse_pages("eins", 3, 5)
    with pytest.raises(libreoffice.RenderError, match="file has 3"):
        libreoffice.parse_pages("7", 3, 5)


@needs_libreoffice
def test_render_docx_returns_text_and_one_jpeg_per_page():
    doc = Document()
    doc.add_heading("Seite eins", 1)
    doc.add_paragraph("Text").add_run().add_break(WD_BREAK.PAGE)
    doc.add_paragraph("Seite zwei")
    tools = _tools_reading(_bytes(doc), "zwei.docx")
    result = asyncio.run(tools.render_docx(pages="1-5"))
    assert result[0].startswith("Pages 1, 2 of 2 of 'zwei.docx'")
    assert len(result) == 3
    jpeg = base64.b64decode(result[1].split(",", 1)[1])
    assert result[1].startswith("data:image/jpeg;base64,") and jpeg[:2] == b"\xff\xd8"


@needs_libreoffice
def test_render_pptx_maps_hidden_slides():
    prs = _deck()
    list(prs.slides)[1]._element.set("show", "0")
    tools = _tools_reading(_bytes(prs), "deck.pptx")
    result = asyncio.run(tools.render_pptx(slides="1-3"))
    assert result[0].startswith("Slides 1, 3 of 2 of 'deck.pptx'")
    assert "Slides 2 are hidden" in result[0]
    assert len(result) == 3


@needs_libreoffice
def test_recalc_report_gives_results_and_only_new_errors():
    wb = Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws["B1"], ws["B2"] = 1000, 250
    ws["C1"] = "=1/0"  # an error the original already has
    original = libreoffice.convert_with_libreoffice(_bytes(wb), ".xlsx", "xlsx", 60)  # stores cached results
    from openpyxl import load_workbook

    edited = load_workbook(io.BytesIO(original))
    _changes, errors, written = xlsx_tool.apply_edits(
        edited, [{"cell": "B3", "value": "=SUM(B1:B2)"}, {"cell": "B4", "value": "=B3/0"}]
    )
    assert errors == []
    results, new_errors = xlsx_tool.recalc_report(original, _bytes(edited), written, 60)
    assert results == ["Budget!B3 = 1250", "Budget!B4 = #DIV/0!"]
    assert new_errors == ["Budget!B4: #DIV/0!"]


@needs_libreoffice
@pytest.mark.skipif(_libreoffice_version() < (24, 8), reason="XLOOKUP requires LibreOffice 24.8+")
def test_xlookup_is_computed():
    wb = Workbook()
    ws = wb.active
    ws["A1"], ws["B1"], ws["A2"], ws["B2"] = "Personal", 1000, "Material", 250
    _changes, _errors, written = xlsx_tool.apply_edits(
        wb, [{"cell": "C1", "value": '=XLOOKUP("Material",A1:A2,B1:B2)'}]
    )
    results, _new_errors = xlsx_tool.recalc_report(_bytes(Workbook()), _bytes(wb), written, 60)
    assert results[0] == "Sheet!C1 = 250"


@needs_libreoffice
def test_render_pptx_names_a_hidden_slide_after_the_last_visible_one():
    prs = _deck()
    list(prs.slides)[2]._element.set("show", "0")
    tools = _tools_reading(_bytes(prs), "deck.pptx")
    result = asyncio.run(tools.render_pptx(slides="3"))
    assert result == ["Slides 3 are hidden and not rendered."]
    result = asyncio.run(tools.render_pptx(slides="2-3"))
    assert result[0].startswith("Slides 2 of 2 of 'deck.pptx'") and "Slides 3 are hidden" in result[0]


@needs_libreoffice
def test_recalc_report_does_not_repeat_old_errors_on_a_second_edit():
    wb = Workbook()
    ws = wb.active
    ws["A1"], ws["A2"] = 10, "=A1/0"  # an error the upload already has; openpyxl stores no results
    first = _bytes(wb)
    second, _changes, errors, written, problem = xlsx_tool.edit_workbook(first, [{"cell": "B1", "value": 5}])
    assert errors == [] and problem == ""
    assert xlsx_tool.recalc_report(first, second, written, 60)[1] == []
    third, _changes, errors, written, problem = xlsx_tool.edit_workbook(
        second, [{"cell": "B2", "value": "=DATE(2026,3,1)", "format": "dd.mm.yyyy"}]
    )
    assert errors == [] and problem == ""
    results, new_errors = xlsx_tool.recalc_report(second, third, written, 60)
    assert new_errors == []
    assert results == ["Sheet!B2 = 01.03.2026"]


def _alive(pid: int) -> bool:
    """True while the process exists and is not a zombie waiting to be reaped."""
    try:
        with open(f"/proc/{pid}/status") as fh:
            return not any(line.startswith("State:") and "Z" in line.split()[1] for line in fh)
    except (FileNotFoundError, ProcessLookupError):  # the process can vanish while /proc is read
        return False


def test_libreoffice_timeout_kills_the_whole_process_group(monkeypatch, tmp_path):
    import os
    import time

    pidfile = tmp_path / "child.pid"
    fake = tmp_path / "bin" / "soffice"
    fake.parent.mkdir()
    # Like soffice: the launcher starts soffice.bin as a child process and waits for it.
    fake.write_text('#!/bin/sh\nsleep 300 &\necho $! > "$FAKE_PIDFILE"\nwait\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_PIDFILE", str(pidfile))
    with pytest.raises(libreoffice.RenderError, match="longer than 1 s"):
        libreoffice.convert_with_libreoffice(b"x", ".docx", "pdf", 1)
    child = int(pidfile.read_text())
    deadline = time.monotonic() + 3
    while _alive(child) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(child)
