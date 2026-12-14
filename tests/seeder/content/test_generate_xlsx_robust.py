"""create_xlsx turns what Gemma sends into a file Excel opens without a repair prompt, or into a clear error.

DCC-BS/Feedback#345: Excel generation failed with unclear errors, and files with broken formulas or header
cells opened with Excel's repair dialog. Every case here is an input Gemma produced or could produce.
"""

import asyncio
import contextlib
import datetime
import io
import threading

import pytest
from openpyxl import load_workbook

from kdkp_office import xlsx_table
from tests.tool_loader import load_tool

FILES_TOOL = load_tool("files_tool")


tool = xlsx_table


def _sheet(rows, headers=None, name=None):
    return load_workbook(io.BytesIO(tool.build_workbook(rows, headers, name))).active


def test_control_characters_and_overlong_cells_are_cleaned():
    ws = _sheet([["a\x00b\x0bc", "ok\tline\nbreak", "x" * 40000]], ["K\x07", "T", "L"])
    assert ws["A2"].value == "abc"
    assert ws["B2"].value == "ok\tline\nbreak"
    assert len(ws["C2"].value) == 32767
    assert ws["A1"].value == "K"


@pytest.mark.parametrize("header", ["=A1", "+Summe", "-Netto", "@Name"])
def test_header_cells_are_text_never_formulas(header):
    ws = _sheet([[1]], [header])
    assert ws["A1"].data_type == "s" and ws["A1"].value == header


@pytest.mark.parametrize("given", ['"=SUM(B2:B3)"', "=WENN(B2>1;SUMME(B2:B3);0)", "=IFS(B2>1,1,2)", "  =B2*C2 "])
def test_formulas_are_repaired_in_built_workbooks(given):
    ws = _sheet([[1, 2, given]], ["A", "B", "C"])
    assert ws["C2"].data_type == "f" and ws["C2"].value.startswith("=")


def test_bad_formula_names_the_cell():
    with pytest.raises(ValueError, match="parenthes") as e:
        tool.build_workbook([[1, 2, "=SUM(B2:B3"]], ["A", "B", "C"])
    assert "C2" in str(e.value)


def test_a_formula_on_the_sheet_itself_is_allowed():
    ws = _sheet([[1, "=Daten!A2*2"]], ["A", "B"], "Daten")
    assert ws["B2"].value == "=Daten!A2*2"


@pytest.mark.parametrize("headers", ['["Name", "Wert"]', "Name, Wert", "Name;Wert", ("Name", "Wert")])
def test_headers_may_arrive_as_text_or_tuple(headers):
    ws = _sheet([["a", 1]], headers)
    assert [c.value for c in ws[1]] == ["Name", "Wert"]


def test_nested_and_odd_cells_become_text():
    ws = _sheet([[{"a": 1}, [1, 2], float("nan")]], ["A", "B", "C"])
    assert ws["A2"].value == '{"a": 1}' and ws["B2"].value == "[1, 2]" and ws["C2"].value is None


def _call(**kw):
    return asyncio.run(FILES_TOOL.Tools().create_xlsx(__user__={"id": "u"}, **kw))


def test_errors_are_clean_strings_the_model_can_act_on():
    result = _call(rows=[[1, "=SUM(B2:B3"]], headers=["A", "B"])
    assert result.startswith("Error: ") and "B2" in result and "parenthes" in result
    assert "Traceback" not in result


def test_nothing_raises_out_of_the_tool(monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("Error in LN XZY")

    from kdkp_office import office_service

    monkeypatch.setattr(office_service, "persist", boom)
    result = _call(rows=[[1]])
    assert result.startswith("Error: ") and "LN XZY" in result

    async def attach_fails(*a, **k):
        raise KeyError("message")

    async def stored(*a, **k):
        return "file-id"

    monkeypatch.setattr(office_service, "persist", stored)
    monkeypatch.setattr(office_service, "attach", attach_fails)
    result = _call(rows=[[1]])
    assert result.startswith("Error: ") and "attach" in result.lower()


def test_stray_object_as_rows_is_an_error_not_an_exception():
    assert _call(rows=object()).startswith("Error: ")


def test_rows_sent_as_python_text_are_parsed_not_put_in_one_cell():
    """Benchmark finding: Gemma sent 80 rows as "[['1', 'Hans', 45], ...]" (single quotes); all of it landed in one cell."""
    ws = _sheet("[['1', 'Hans Muster', 45], ['2', 'Anna', 32.5]]", ["Nr", "Name", "Alter"])
    assert [[c.value for c in r] for r in ws.iter_rows(min_row=2)] == [["1", "Hans Muster", 45], ["2", "Anna", 32.5]]


def test_the_text_null_is_an_empty_cell():
    """Benchmark finding: a formula-free first row was sent as "null" strings and shown as the word null."""
    ws = _sheet([["2020", "null", None]], ["Jahr", "Veränderung", "x"])
    assert ws["B2"].value is None


@pytest.mark.parametrize("header", ["Jahr", "Year", "Jahrgang"])
def test_years_have_no_thousands_separator(header):
    ws = _sheet([["2021", 5000], [2022, 5000]], [header, "Einwohner"])
    assert ws["A2"].value == 2021 and ws["A2"].number_format == "0" and ws["A3"].number_format == "0"
    assert ws["B2"].number_format == "#,##0"


# Untrusted input of 1 MB must not take more than about a second (no super-linear regex or loops).
ADVERSARIAL = [
    "'" * 1_000_000,
    "a" * 1_000_000,
    " " * 1_000_000,
    "SUM" + " " * 1_000_000,
    "SUM(" * 250_000,
    '"' * 1_000_000,
    "1" * 1_000_000,
    "1 " * 500_000,
    "1.234" * 200_000,
    "-" * 1_000_000,
    "9" * 999 + "," + "9" * 999,
]


@pytest.mark.slow
@pytest.mark.parametrize("payload", ADVERSARIAL, ids=lambda p: f"{p[:6]!r}x{len(p)}")
def test_one_megabyte_of_pathological_input_is_fast(payload):
    import time

    started = time.perf_counter()
    for cell in (payload, "=" + payload, "=A1&" + payload):
        with contextlib.suppress(ValueError):
            tool.build_workbook([[cell]], [payload[:50]])
    assert time.perf_counter() - started < 3


@pytest.mark.slow
def test_many_formulas_at_the_length_limit_stay_fast():
    import time

    started = time.perf_counter()
    cells = [["=" + "'" * 8000] for _ in range(120)]  # 1 MB in total
    tool.build_workbook(cells, ["A"])
    # The quadratic sheet-reference scan took ~68 s here; linear takes ~2 s locally and ~3.5 s on a CI runner.
    assert time.perf_counter() - started < 15


def test_a_huge_table_is_refused_before_it_is_built():
    result = _call(rows=[[1, 2, 3]] * 40_000, headers=["A", "B", "C"])
    assert result.startswith("Error: ") and "cells" in result


def test_building_runs_off_the_event_loop(monkeypatch):
    threads = []
    real_build = tool.build_workbook

    def spy(*args, **kwargs):
        threads.append(threading.current_thread())
        return real_build(*args, **kwargs)

    async def stored(*_a, **_k):
        return "file-id"

    from kdkp_office import office_service

    monkeypatch.setattr(tool, "build_workbook", spy)
    monkeypatch.setattr(office_service, "persist", stored)
    monkeypatch.setattr(office_service, "attach", stored)

    assert _call(rows=[[1, 2]], headers=["A", "B"]).startswith("Created")
    assert threads and threads[0] is not threading.main_thread()


def test_a_json_text_table_is_counted_in_cells_not_characters(monkeypatch):
    from kdkp_office import office_service

    async def stored(*a, **k):
        return "file-id"

    monkeypatch.setattr(office_service, "persist", stored)
    monkeypatch.setattr(office_service, "attach", stored)
    rows = [["x" * 20, i, i, i] for i in range(3000)]
    import json

    assert len(json.dumps(rows)) > 100_000  # more characters than the default limit of cells
    assert _call(rows=json.dumps(rows), headers=["a", "b", "c", "d"]).startswith("Created")


def test_header_cells_count_towards_the_limit_and_columns_are_capped():
    assert "columns" in tool_error(rows=[[1]], headers=["h"] * 16_385)
    assert "cells" in tool_error(rows=[[1]] * 10, headers=["h"] * 16_000)


def tool_error(**kw):
    result = _call(**kw)
    assert result.startswith("Error: ")
    return result


@pytest.mark.slow
def test_one_megabyte_of_duplicate_headers_is_fast_and_unique():
    import time

    started = time.perf_counter()
    titles = tool.table_headers(["a"] * 16_384, 16_384)
    assert time.perf_counter() - started < 1 and len({t.lower() for t in titles}) == 16_384
    started = time.perf_counter()
    with pytest.raises(ValueError, match="columns"):
        tool.build_workbook([[1]], "a," * 500_000)
    assert time.perf_counter() - started < 1


@pytest.mark.slow
@pytest.mark.parametrize("nested", ["[" * 1_000_000, "[[1]," * 200_000, "{" * 1_000_000])
def test_deeply_nested_text_is_an_error_not_a_crash(nested):
    import time

    started = time.perf_counter()
    with contextlib.suppress(ValueError):
        tool.build_workbook(nested, ["A"])
    assert time.perf_counter() - started < 3


def test_the_preview_uses_the_parsed_rows(monkeypatch):
    seen = []

    async def stored(_data, _name, _type, _uid, preview):
        seen.append(preview)
        return "file-id"

    async def attached(*a, **k):
        return None

    from kdkp_office import office_service

    monkeypatch.setattr(office_service, "persist", stored)
    monkeypatch.setattr(office_service, "attach", attached)
    assert _call(rows='[["a", 1]]', headers=["K", "W"]).startswith("Created")
    assert "| a | 1 |" in seen[0]


def test_explicit_column_types_override_header_heuristics():
    data = tool.build_workbook(
        rows=[["4051", 2026, "12.5", "0.25", "15 %", "2026-10-15", "42"]],
        headers=["Fallcode", "Periode", "Betrag", "Quote", "Anteil", "Stichtag", "ID"],
        column_types=["text", "year", "number", "percent", "percent", "date", "integer"],
    )
    wb = load_workbook(io.BytesIO(data))
    ws = wb.active
    assert ws["A2"].value == "4051" and ws["A2"].number_format == "@"
    assert ws["B2"].value == 2026 and ws["B2"].number_format == "0"
    assert ws["C2"].value == 12.5 and ws["C2"].number_format == "#,##0.00"
    assert ws["D2"].value == 0.25 and ws["D2"].number_format == "0%"
    assert ws["E2"].value == 0.15 and ws["E2"].number_format == "0%"
    assert ws["F2"].value == datetime.datetime(2026, 10, 15, 0, 0) and ws["F2"].number_format == "DD.MM.YYYY"
    assert ws["G2"].value == 42 and ws["G2"].number_format == "#,##0"


def test_column_types_accept_json_string_aliases_and_reject_unknown():
    data = tool.build_workbook(
        rows=[[4051, "100"]],
        headers=["Code", "Menge"],
        column_types='["string", "int"]',
    )
    wb = load_workbook(io.BytesIO(data))
    ws = wb.active
    assert ws["A2"].value == "4051" and ws["A2"].number_format == "@"
    assert ws["B2"].value == 100 and ws["B2"].number_format == "#,##0"
    assert "unknown column type" in tool_error(rows=[[1]], headers=["A"], column_types=["currency"])
