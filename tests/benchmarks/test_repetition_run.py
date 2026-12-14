"""Scoring and summary logic of benchmarks/repetition/run.py (no endpoint needed)."""

from benchmarks.repetition.prompts import quality_cases
from benchmarks.repetition.run import score, summarize

CASE = quality_cases()[0]


def answer(content, finish="stop", reasoning=""):
    return {"content": content, "reasoning": reasoning, "finish": finish, "tokens": 10, "prompt_tokens": 5}


def test_good_answer_passes_quality_and_is_no_loop():
    row = score(CASE, answer(CASE.messages[-1]["content"].split("\n\n", 1)[1]))
    assert row["ok"] and not row["loop"] and not row["truncated"]


def test_loop_in_reasoning_counts_and_fails_quality():
    row = score(CASE, answer("x", reasoning="Moment " * 100))
    assert row["loop"] and row["loop_in"] == "reasoning" and not row["ok"]


def test_summary_counts_per_case():
    rows = [
        {"case": "a", "loop": True, "truncated": True, "tokens": 10},
        {"case": "a", "loop": False, "truncated": False, "tokens": 30},
    ]
    assert summarize(rows)[0] | {"detected": 0} == {
        "case": "a",
        "n": 2,
        "loops": 1,
        "length": 1,
        "ok": None,
        "tokens": 20,
        "detected": 0,
    }


def test_server_side_stop_is_counted_as_detected():
    a = answer("Zeile\n" * 3, finish="stop")
    a["stop_reason"] = "repetition_detected"
    row = score(CASE, a)
    assert row["detected"] and not row["truncated"]
    assert not score(CASE, answer("ok"))["detected"]


def test_summary_counts_server_side_stops():
    rows = [
        {"case": "a", "loop": False, "truncated": False, "tokens": 10, "detected": True},
        {"case": "a", "loop": False, "truncated": False, "tokens": 30, "detected": False},
    ]
    assert summarize(rows)[0]["detected"] == 1


def test_tool_call_arguments_are_part_of_the_scored_text():
    from benchmarks.repetition.run import message_text

    msg = {"content": "ok", "tool_calls": [{"function": {"name": "create_xlsx", "arguments": '{"rows": []}'}}]}
    assert message_text(msg) == 'ok\n{"rows": []}'
    assert message_text({"content": None}) == ""
