"""Tests for the Excel edit tool. No Open WebUI needed."""

import io
import threading

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from kdkp_office import xlsx_edit
from tests.tool_loader import load_tool

FILES_TOOL = load_tool("files_tool")


tool = xlsx_edit


def _book() -> Workbook:
    wb = Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws["A1"] = "Posten"
    ws["B1"] = "Betrag"
    ws["A1"].font = Font(bold=True)
    ws["A2"], ws["B2"] = "Personal", 1000
    ws["A3"], ws["B3"] = "Material", 250
    ws["B2"].number_format = "#,##0.00"
    ws["A4"], ws["B4"] = "Total", "=SUM(B2:B3)"
    ws.merge_cells("D1:E1")
    ws["D1"] = "Notiz"
    wb.create_sheet("Quellen")["A1"] = "BFS"
    return wb


def _save(wb) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_set_cells_keeps_formats_and_formulas():
    wb = _book()
    changes, errors, _written = tool.apply_edits(
        wb,
        [
            {"cell": "B2", "value": 1200},
            {"sheet": "quellen", "cell": "A1", "value": "BFS 2025"},
        ],
    )
    assert errors == []
    assert changes == ["Budget!B2: 1000 → 1200", "Quellen!A1: BFS → BFS 2025"]
    reloaded = load_workbook(io.BytesIO(_save(wb)))
    ws = reloaded["Budget"]
    assert ws["B2"].value == 1200 and ws["B2"].number_format == "#,##0.00"
    assert ws["B4"].value == "=SUM(B2:B3)"
    assert reloaded.calculation.fullCalcOnLoad is True


def test_rows_block_formulas_numbers_and_clearing():
    wb = _book()
    changes, errors, _written = tool.apply_edits(
        wb,
        [{"cell": "A5", "rows": [["Reserve", "100"], ["Neu-Total", "=SUM(B2:B5)"]]}, {"cell": "A3", "value": None}],
    )
    assert errors == []
    ws = wb["Budget"]
    assert ws["B5"].value == 100 and isinstance(ws["B5"].value, int)
    assert ws["B6"].value == "=SUM(B2:B5)"
    assert ws["A3"].value is None
    assert "Budget!A3: Material → leer" in changes


@pytest.mark.parametrize(
    "raw,expected", [("007", "007"), ("12.50", 12.5), ("1'000", "1'000"), (True, True), ("-3", -3)]
)
def test_coerce(raw, expected):
    assert tool._coerce(raw) == expected


def test_unchanged_value_is_not_logged():
    changes, errors, _written = tool.apply_edits(_book(), [{"cell": "B3", "value": 250}])
    assert changes == [] and errors == []


def test_errors_for_bad_sheet_reference_and_merged_cell():
    _changes, errors, _written = tool.apply_edits(
        _book(),
        [
            {"sheet": "Fehlt", "cell": "A1", "value": 1},
            {"cell": "ZZ", "value": 1},
            {"cell": "E1", "value": "x"},
            {"cell": "A1"},
        ],
    )
    assert len(errors) == 4
    assert "sheets: Budget, Quellen" in errors[0]
    assert "invalid cell reference" in errors[1]
    assert "merged range" in errors[2]
    assert "needs 'value'" in errors[3]


def test_existing_comments_stay_and_no_new_ones_are_added():
    from openpyxl.comments import Comment

    wb = _book()
    wb["Budget"]["B3"].comment = Comment("Offerte vom März", "Anna")
    tool.apply_edits(wb, [{"cell": "B3", "value": 300}, {"cell": "B2", "value": 1100}])
    reloaded = load_workbook(io.BytesIO(_save(wb)))["Budget"]
    assert reloaded["B3"].comment.text == "Offerte vom März"
    assert reloaded["B2"].comment is None
    assert reloaded["B2"].fill.fgColor.rgb == "00000000"


def test_lossy_features_detected_from_package_parts():
    data = _save(_book())
    assert tool.lossy_features(data) == []
    buf = io.BytesIO()
    import zipfile

    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(buf, "w") as dst:
        for item in src.infolist():
            dst.writestr(item, src.read(item))
        dst.writestr("xl/charts/chart1.xml", "<c/>")
        dst.writestr("xl/pivotTables/pivotTable1.xml", "<p/>")
    assert tool.lossy_features(buf.getvalue()) == ["charts", "pivot tables"]


def test_cell_comments_alone_are_not_lossy():
    from openpyxl.comments import Comment

    wb = _book()
    wb["Budget"]["A1"].comment = Comment("Hinweis", "Anna")
    assert tool.lossy_features(_save(wb)) == []


def test_workbook_text_shows_refs_formulas_and_values():
    data = _save(_book())
    text = tool.workbook_text(
        load_workbook(io.BytesIO(data)), load_workbook(io.BytesIO(data), data_only=True), 10000, 100
    )
    assert "## Blatt «Budget»" in text
    assert "A2: Personal | B2: 1000" in text
    assert "B4: =SUM(B2:B3) (= leer)" in text
    assert "## Blatt «Quellen»" in text


def test_a_stray_cell_far_away_does_not_expand_the_read_to_the_whole_range():
    wb = _book()
    wb["Budget"]["XFD1048576"] = "x"
    data = _save(wb)
    text = tool.workbook_text(
        load_workbook(io.BytesIO(data)), load_workbook(io.BytesIO(data), data_only=True), 10000, 100
    )
    assert "A2: Personal | B2: 1000" in text and "XFD1048576: x" in text
    assert tool._missing_results(load_workbook(io.BytesIO(data)), load_workbook(io.BytesIO(data), data_only=True))


def test_prepare_formula_sanitizes_and_raises_edit_error():
    assert tool.prepare_formula(_book(), "=WENN(B2>0;SUMME(B2:B3);0)") == "=IF(B2>0,SUM(B2:B3),0)"
    with pytest.raises(tool.EditError, match="does not exist"):
        tool.prepare_formula(_book(), "=SUM(Fehlt!A1:A3)")


def test_two_edits_on_the_same_cell_are_rejected_and_nothing_is_written():
    wb = _book()
    changes, errors, _written = tool.apply_edits(
        wb, [{"cell": "B2", "value": 1}, {"cell": "A2", "rows": [["Personal", 2]]}]
    )
    assert changes == [] and errors == ["edits 1 and 2 both write Budget!B2; keep one"]
    assert wb["Budget"]["B2"].value == 1000


def test_self_check_reads_the_written_values_back():
    wb = _book()
    _changes, errors, written = tool.apply_edits(wb, [{"cell": "B2", "value": "=XLOOKUP(1,A:A,B:B)"}])
    assert errors == []
    assert tool._self_check(_save(wb), written) == ""
    assert "after saving" in tool._self_check(_save(_book()), written)


def test_coerce_edits_aliases():
    assert tool.coerce_edits('{"range": "B2", "val": 3}') == [{"cell": "B2", "value": 3}]


def test_a_workbook_over_the_byte_limit_is_refused_before_it_is_loaded():
    import asyncio

    tools = FILES_TOOL.Tools()
    tools.valves.excel_max_file_bytes = 1000

    async def fake_open(*_args):
        return b"x" * 1001, "gross.xlsx", "id", None, False

    tools._xlsx_open = fake_open
    for call in (tools.read_xlsx(), tools.edit_xlsx(edits=[], version="v")):
        result = asyncio.run(call)
        assert result.startswith("Error: ") and "gross.xlsx" in result and "1000" in result


def test_new_cells_take_the_look_of_their_neighbours():
    wb = _book()
    ws = wb["Budget"]
    ws["B3"].number_format = "#,##0.00"
    _changes, errors, _written = tool.apply_edits(
        wb,
        [
            {"cell": "C1", "value": "Anteil"},  # header: bold like B1? B1 is plain, A1 bold
            {"cell": "A5", "rows": [["Reserve", 100]]},  # below the table
        ],
    )
    assert errors == []
    assert ws["A5"].font.bold == ws["A4"].font.bold
    assert ws["B5"].number_format == "#,##0.00" or ws["B5"].number_format == ws["B4"].number_format


def test_header_cell_copies_left_neighbour_style_and_format_key_sets_number_format():
    from openpyxl.styles import Font, PatternFill

    wb = _book()
    ws = wb["Budget"]
    for cell in ("A1", "B1"):
        ws[cell].font = Font(bold=True)
        ws[cell].fill = PatternFill("solid", fgColor="DDEBF7")
    _changes, errors, _written = tool.apply_edits(
        wb, [{"cell": "C1", "value": "Anteil"}, {"cell": "C2", "value": "=B2/SUM(B2:B3)", "format": "0.0%"}]
    )
    assert errors == []
    assert ws["C1"].font.bold is True and ws["C1"].fill.fgColor.rgb.endswith("DDEBF7")
    assert ws["C2"].number_format == "0.0%"
    # existing cells keep their own style
    tool.apply_edits(wb, [{"cell": "A2", "value": "Löhne"}])
    assert ws["A2"].font.bold is not True


def test_bad_format_is_rejected():
    _changes, errors, _written = tool.apply_edits(_book(), [{"cell": "C2", "value": 1, "format": 5}])
    assert errors and "format" in errors[0]


def _with_sheet_xml(data: bytes, extra: str, sheet: str = "xl/worksheets/sheet1.xml") -> bytes:
    """The package with extra XML put at the end of a worksheet, as Excel writes extensions."""
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(buf, "w") as dst:
        for item in src.infolist():
            content = src.read(item)
            if item.filename == sheet:
                content = content.replace(b"</worksheet>", extra.encode() + b"</worksheet>")
            dst.writestr(item, content)
    return buf.getvalue()


X14 = 'xmlns:x14="http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"'
XM = 'xmlns:xm="http://schemas.microsoft.com/office/excel/2006/main"'


@pytest.mark.parametrize(
    "ext,label",
    [
        (
            f'<ext uri="{{CCE6A557-97BC-4b89-ADB6-D9C93CAAB3DF}}" {X14}><x14:dataValidations count="1" {XM}>'
            '<x14:dataValidation type="list"><x14:formula1><xm:f>Quellen!$A$1:$A$3</xm:f></x14:formula1>'
            "<xm:sqref>B2:B10</xm:sqref></x14:dataValidation></x14:dataValidations></ext>",
            "dropdown lists referring to other sheets / extended data validation",
        ),
        (
            f'<ext uri="{{78C0D931-6437-407d-A8EE-F0AAD7539E65}}" {X14}><x14:conditionalFormattings>'
            '<x14:conditionalFormatting><x14:cfRule type="dataBar" id="{1}"/></x14:conditionalFormatting>'
            "</x14:conditionalFormattings></ext>",
            "extended conditional formatting (data bars, icon sets)",
        ),
        (
            f'<ext uri="{{05C60535-1F16-4fd2-B633-F4F36F0B64E0}}" {X14}><x14:sparklineGroups {XM}>'
            "<x14:sparklineGroup><x14:sparklines/></x14:sparklineGroup></x14:sparklineGroups></ext>",
            "sparklines",
        ),
        ('<ext uri="{AAAAAAAA-0000-0000-0000-000000000000}"><x:other xmlns:x="urn:x"/></ext>', "Excel extensions"),
    ],
)
def test_worksheet_extensions_are_lossy(ext, label):
    data = _with_sheet_xml(_save(_book()), f"<extLst>{ext}</extLst>")
    found = tool.lossy_features(data)
    assert len(found) == 1 and found[0].startswith(label)


def test_plain_data_validation_is_not_lossy():
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = _book()
    validation = DataValidation(type="list", formula1='"ja,nein"')
    wb["Budget"].add_data_validation(validation)
    validation.add("C2:C5")
    assert tool.lossy_features(_save(wb)) == []


def test_rich_text_cells_keep_their_formatting():
    from openpyxl.cell.rich_text import CellRichText, TextBlock
    from openpyxl.cell.text import InlineFont

    wb = _book()
    wb["Budget"]["A6"] = CellRichText(["Hinweis: ", TextBlock(InlineFont(b=True), "wichtig")])
    data = _save(wb)
    result, changes, errors, _written, problem = tool.edit_workbook(data, [{"cell": "B2", "value": 1100}])
    assert errors == [] and problem == "" and changes == ["Budget!B2: 1000 → 1100"]
    cell = load_workbook(io.BytesIO(result), rich_text=True)["Budget"]["A6"]
    assert isinstance(cell.value, CellRichText) and str(cell.value) == "Hinweis: wichtig"
    assert any(isinstance(part, TextBlock) and part.font.b for part in cell.value)
    text = tool.workbook_text(load_workbook(io.BytesIO(result), rich_text=True), None, 10000, 100)
    assert "A6: Hinweis: wichtig" in text


def test_writing_a_table_header_renames_the_table_column():
    from openpyxl.worksheet.table import Table

    wb = _book()
    wb["Budget"].add_table(Table(displayName="Posten", ref="A1:B3"))
    data = _save(wb)
    result, _changes, errors, _written, problem = tool.edit_workbook(data, [{"cell": "B1", "value": "Betrag CHF"}])
    assert errors == [] and problem == ""
    table = load_workbook(io.BytesIO(result))["Budget"].tables["Posten"]
    assert [c.name for c in table.tableColumns] == ["Posten", "Betrag CHF"]


def test_a_table_header_cannot_be_cleared():
    from openpyxl.worksheet.table import Table

    wb = _book()
    wb["Budget"].add_table(Table(displayName="Posten", ref="A1:B3"))
    _result, _changes, errors, _written, _problem = tool.edit_workbook(_save(wb), [{"cell": "A1", "value": None}])
    assert errors and "table" in errors[0]


def test_empty_string_clears_a_cell():
    result, changes, errors, _written, problem = tool.edit_workbook(_save(_book()), [{"cell": "A3", "value": ""}])
    assert errors == [] and problem == ""
    assert changes == ["Budget!A3: Material → leer"]
    assert load_workbook(io.BytesIO(result))["Budget"]["A3"].value is None
    assert tool._coerce("  ") is None


def test_a_date_is_written_as_a_formula_with_a_date_format():
    result, _changes, errors, _written, problem = tool.edit_workbook(
        _save(_book()), [{"cell": "C2", "value": "=DATE(2026,3,1)", "format": "dd.mm.yyyy"}]
    )
    assert errors == [] and problem == ""
    cell = load_workbook(io.BytesIO(result))["Budget"]["C2"]
    assert cell.value == "=DATE(2026,3,1)" and cell.number_format == "dd.mm.yyyy"


# DCC-BS/Feedback#345: input that made the saved workbook unreadable or the tool raise.


def test_control_characters_quoted_and_broken_formulas_in_edits():
    wb = _book()
    _changes, errors, _written = tool.apply_edits(
        wb,
        [
            {"cell": "A6", "value": "a\x00b\x0bc"},
            {"cell": "A7", "value": "x" * 40000},
            {"cell": "C2", "value": '"=SUM(B2:B3)"'},
        ],
    )
    assert errors == []
    reloaded = load_workbook(io.BytesIO(_save(wb)))["Budget"]
    assert reloaded["A6"].value == "abc" and len(reloaded["A7"].value) == 32767
    assert reloaded["C2"].value == "=SUM(B2:B3)" and reloaded["C2"].data_type == "f"
    _c, bad_errors, _w = tool.apply_edits(_book(), [{"cell": "C2", "value": "=SUM(B2:B3"}])
    assert len(bad_errors) == 1 and "parenthes" in bad_errors[0]


@pytest.mark.slow
@pytest.mark.parametrize(
    "payload", ["'" * 1_000_000, "a" * 1_000_000, "SUM(" * 250_000, '"' * 1_000_000, " " * 1_000_000]
)
def test_one_megabyte_in_a_cell_is_fast(payload):
    import time

    started = time.perf_counter()
    for value in (payload, "=" + payload):
        tool.apply_edits(_book(), [{"cell": "C2", "value": value}])
    assert time.perf_counter() - started < 3


def _big(unpacked=2_000_000):
    """A valid zip whose sheet part is `unpacked` bytes long and compresses to almost nothing."""
    import zipfile

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/worksheets/sheet1.xml", b"a" * unpacked)
    return out.getvalue()


def test_the_size_that_counts_is_the_unpacked_one():
    bomb = _big(32_000_000)
    assert len(bomb) < 100_000 and tool.unpacked_size(bomb) == 32_000_000
    assert tool.unpacked_size(b"not a zip") == 9


def test_a_zip_bomb_is_refused_before_it_is_loaded():
    import asyncio

    tools = FILES_TOOL.Tools()

    async def fake_open(*_args):
        return _big(32_000_000), "bombe.xlsx", "id", None, False

    tools._xlsx_open = fake_open
    for call in (tools.read_xlsx(), tools.edit_xlsx(edits=[], version="v")):
        result = asyncio.run(call)
        assert result.startswith("Error: ") and "bombe.xlsx" in result


def test_a_busy_slot_gives_a_clear_error_instead_of_waiting_forever(monkeypatch):
    import asyncio

    monkeypatch.setattr(tool, "SLOT_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(tool, "_WORKBOOK_JOBS", asyncio.Semaphore(1))
    data = _big()

    async def main():
        release = threading.Event()
        holder = asyncio.create_task(tool._run_job(data, release.wait))
        await asyncio.sleep(0.05)
        try:
            with pytest.raises(tool.Busy):
                await tool._run_job(data, lambda: None)
        finally:
            release.set()
            await holder

    asyncio.run(main())


def test_small_files_do_not_wait_for_the_slot(monkeypatch):
    import asyncio

    monkeypatch.setattr(tool, "SLOT_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(tool, "_WORKBOOK_JOBS", asyncio.Semaphore(1))

    async def main():
        release = threading.Event()
        holder = asyncio.create_task(tool._run_job(_big(), release.wait))
        await asyncio.sleep(0.05)
        try:
            return await tool._run_job(_big(1000), lambda: "ran")
        finally:
            release.set()
            await holder

    assert asyncio.run(main()) == "ran"


def test_cancelling_a_job_keeps_the_slot_until_its_thread_ends(monkeypatch):
    """A stop + retry in Open WebUI cancels the request, but the worker thread keeps running."""
    import asyncio

    monkeypatch.setattr(tool, "SLOT_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(tool, "_WORKBOOK_JOBS", asyncio.Semaphore(1))
    data = _big()

    async def main():
        running, release, second_started = threading.Event(), threading.Event(), threading.Event()
        first = asyncio.create_task(tool._run_job(data, lambda: (running.set(), release.wait())))
        while not running.is_set():
            await asyncio.sleep(0.01)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        with pytest.raises(tool.Busy):  # the first thread still runs: no second large job may start
            await tool._run_job(data, second_started.set)
        assert not second_started.is_set()
        release.set()
        await asyncio.sleep(0.1)
        await tool._run_job(data, second_started.set)  # the thread ended: the slot is free
        assert second_started.is_set()

    asyncio.run(main())


@pytest.mark.slow
def test_a_large_edit_does_not_stall_the_event_loop():
    """A 20,000-row workbook is 500,000 cells; a garbage collection over them stalled the loop for 400 ms."""
    import asyncio
    import time

    wb = Workbook()
    for i in range(20_000):
        wb.active.append([f"N{i}", i, i * 1.5, "Basel"])
    data = _save(wb)
    edits = [{"cell": f"E{i}", "value": i} for i in range(2, 5002)]
    lag = []

    async def main():
        stop = False

        async def ticker():
            while not stop:
                started = time.perf_counter()
                await asyncio.sleep(0.005)
                lag.append(time.perf_counter() - started - 0.005)

        task = asyncio.create_task(ticker())
        await asyncio.sleep(0.05)
        # a job of this size is in the slot: garbage collection is paused, its cells are freed at once
        result = await tool._run_job(data, tool.edit_workbook, data, edits)
        stop = True
        await task
        return result

    assert tool.unpacked_size(data) >= tool.SMALL_FILE_BYTES
    asyncio.run(main())
    assert max(lag) < 0.2


def test_loaded_workbooks_are_freed_without_a_garbage_collection():
    import gc

    wb = Workbook()
    for i in range(5_000):
        wb.active.append([f"N{i}", i, i * 1.5, "Basel"])
    data = _save(wb)
    del wb
    gc.collect()
    gc.disable()
    try:
        tool.edit_workbook(data, [{"cell": "E2", "value": 1}])
        tool.read_workbook(data, False, 10, 10000, 100)
        assert gc.collect() < 5_000  # 240,000 cyclic objects when the cells are left to the collector
    finally:
        gc.enable()


def test_a_formula_next_to_its_computed_value_is_written_as_the_formula():
    edits = xlsx_edit.coerce_edits([
        {"cell": "D7", "formula": "=SUM(D2:D6)", "value": "6520000"},
        {"cell": "D8", "formula": "SUM(D2:D5)"},
        {"cell": "D9", "value": 5},
    ])
    assert [e["value"] for e in edits] == ["=SUM(D2:D6)", "=SUM(D2:D5)", 5]
    assert all("formula" not in e for e in edits)


def test_read_xlsx_says_to_compute_on_the_file_not_on_copied_values():
    import asyncio
    import io

    from openpyxl import Workbook

    wb = Workbook()
    wb.active.append(["Name", "Departement"])
    buf = io.BytesIO()
    wb.save(buf)
    tools = FILES_TOOL.Tools()

    async def fake_open(*_a):
        return buf.getvalue(), "anmeldungen.xlsx", "f1", None, False

    tools._xlsx_open = fake_open
    tools.valves.excel_recalculate = False
    result = asyncio.run(tools.read_xlsx(file_name="anmeldungen.xlsx", __user__={"id": "u"}))
    assert "pandas.read_excel('/mnt/uploads/anmeldungen.xlsx'" in result
    assert "never copy values from this text into code" in result
    assert "A1: Name" in result


def test_a_formula_sent_quoted_or_with_spaces_is_still_a_formula():
    edits = xlsx_edit.coerce_edits([
        {"cell": "A1", "formula": " =SUM(B1:B2)"},
        {"cell": "A2", "formula": '"=SUM(B1:B2)"'},
    ])
    assert [e["value"] for e in edits] == ["=SUM(B1:B2)", "=SUM(B1:B2)"]
    with pytest.raises(xlsx_edit.EditError, match="formula"):
        xlsx_edit.coerce_edits([{"cell": "A1", "formula": ["=SUM(B1)"]}])
