"""Unit tests for Excel formula and cell-text sanitization (kdkp_office.xlsx_formulas)."""

import pytest

from kdkp_office import xlsx_formulas


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ("=SUMME(B2:B3)", "=SUM(B2:B3)"),
        ("=WENN(B2>1;SUMME(B2:B3);0)", "=IF(B2>1,SUM(B2:B3),0)"),
        ("=SUM(B2;B3)", "=SUM(B2,B3)"),
        ('=IF(B2="a;b",1,0)', '=IF(B2="a;b",1,0)'),
        ("=XLOOKUP(A2,A:A,B:B)", "=_xlfn.XLOOKUP(A2,A:A,B:B)"),
        ('=textjoin(", ",TRUE,A2:A3)', '=_xlfn.TEXTJOIN(", ",TRUE,A2:A3)'),
        ("=IFS(B2>1,1,2)", "=_xlfn.IFS(B2>1,1,2)"),
        ("=_xlfn.IFS(B2>1,1,TRUE,0)", "=_xlfn.IFS(B2>1,1,TRUE,0)"),
        ('=IF(A2="IFS(",1,0)', '=IF(A2="IFS(",1,0)'),
        ("=RANK.EQ(B2,B2:B3)", "=_xlfn.RANK.EQ(B2,B2:B3)"),
        ("=LET(x,B2,x*2)", "=_xlfn.LET(x,B2,x*2)"),
        ('=TEXTBEFORE(A2," ")', '=_xlfn.TEXTBEFORE(A2," ")'),
        ("=SUM({1;2;3})", "=SUM({1;2;3})"),
        ("=SUM({1;2},3;4)", "=SUM({1;2},3,4)"),
        ("=SUM(Quellen!A1:A3)+'Budget'!B2", "=SUM(Quellen!A1:A3)+'Budget'!B2"),
        ("=budget!B2", "=budget!B2"),
    ],
)
def test_sanitize_formula_translates_and_prefixes(formula, expected):
    assert xlsx_formulas.sanitize_formula(formula, ["Budget", "Quellen"]) == expected


@pytest.mark.parametrize("name", ["Summe (2024)", "a;b", "Wenn (1)"])
def test_quoted_sheet_names_are_not_translated(name):
    formula = f"='{name}'!A1+SUMME(B1;B2)"
    assert xlsx_formulas.sanitize_formula(formula, [name, "Daten"]) == f"='{name}'!A1+SUM(B1,B2)"


@pytest.mark.parametrize(
    ("formula", "message"),
    [
        ("=SUM(B2:B3", "parenthes"),
        ("=SUM(B2:B3))", "parenthes"),
        ("=UNIQUE(B2:B5)", "UNIQUE"),
        ("=FILTER(A2:B3,B2:B3>0)", "returns several values"),
        ("=Blatt9!A1", "Blatt9"),
        ("=", "empty"),
    ],
)
def test_sanitize_formula_refuses_broken_spills_and_unknown_sheets(formula, message):
    with pytest.raises(ValueError, match=message):
        xlsx_formulas.sanitize_formula(formula, ["Daten"])


@pytest.mark.parametrize("given", ['"=SUM(B2:B3)"', "'=SUM(B2:B3)'", "`=SUM(B2:B3)`"])
def test_unquote_formula_strips_wrapping_quotes(given):
    assert xlsx_formulas.unquote_formula(given) == "=SUM(B2:B3)"


def test_clean_text_drops_control_chars_and_caps_length():
    assert xlsx_formulas.clean_text("a\x00b\x0bc\tline\nbreak") == "abc\tline\nbreak"
    assert len(xlsx_formulas.clean_text("x" * 40_000)) == 32_767
