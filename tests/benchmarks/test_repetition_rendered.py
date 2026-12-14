"""Host side of the rendered-prompt scenarios (prod chat template, OWUI tools array, /v1/completions)."""

import ast
import json

from benchmarks.repetition import rendered as r


def test_tools_array_is_the_seeded_office_tools():
    tools = r.load_tools()
    names = {t["function"]["name"] for t in tools}
    assert {"create_docx", "edit_docx", "create_xlsx", "read_pptx"} <= names
    assert {
        "get_current_timestamp",
        "calculate_timestamp",
        "ask_user",
        "delegate_task",
        "timer",
        "add_memory",
        "execute_code",
    } <= names
    assert all(t["type"] == "function" and "parameters" in t["function"] for t in tools)


def test_system_prompt_is_the_seeded_bebbi_bot_prompt_with_variables_filled():
    prompt = r.system_prompt()
    assert "Bebbi Bot" in prompt and "{{" not in prompt


def test_history_alternates_and_reaches_the_target_size():
    answers = ["Antwort " + "x" * 3000] * 40
    msgs = r.history_messages(answers, target_chars=100_000)
    assert [m["role"] for m in msgs[:4]] == ["user", "assistant", "user", "assistant"]
    assert msgs[-1]["role"] == "assistant"
    assert 100_000 <= sum(len(m["content"]) for m in msgs) < 110_000


def test_jobs_carry_template_tools_and_thinking():
    msgs = [{"role": "user", "content": "Hallo"}]
    a = r.job("A", msgs, thinking=False, samples=2, max_tokens=100)
    assert a["enable_thinking"] is False and a["samples"] == 2 and a["tools"] == r.load_tools()
    assert a["messages"][0]["role"] == "system" and a["messages"][-1] == msgs[-1]


def test_remote_script_is_valid_python_and_asks_for_raw_tokens():
    ast.parse(r.REMOTE)
    assert "skip_special_tokens" in r.REMOTE and "add_special_tokens" in r.REMOTE


def test_score_flags_a_loop_and_a_missing_tool_call():
    looped = {
        "name": "B",
        "text": "<|tool_call>call:create_docx{" + "Das Amt prüft den Antrag. " * 60,
        "finish_reason": "length",
        "stop_reason": None,
        "completion_tokens": 10,
        "prompt_tokens": 5,
    }
    row = r.score(looped)
    assert row["loop"] and row["truncated"] and row["tool_call"]
    ok = {**looped, "text": "Hallo Welt, kein Werkzeug.", "finish_reason": "stop"}
    row = r.score(ok)
    assert not row["loop"] and not row["tool_call"]
    stopped = {**looped, "finish_reason": "stop", "stop_reason": "repetition_detected"}
    assert r.score(stopped)["detected"]
    json.dumps(row)
