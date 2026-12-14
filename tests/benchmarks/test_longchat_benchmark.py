"""Unit tests for benchmarks/skills/longchat.py: the chat is long enough to compact twice, the checks accept the right
runs and reject the wrong ones, and the mock model does what a faithful model does.

The end-to-end proof is the run (benchmarks/skills/README.md, «Open WebUI 0.13.4: long chats and the end of the tool
loop»): `--mode longchat-mock` against the real image, `--mode proxy` against Gemma.
"""

import importlib.util
import sys
from pathlib import Path

import pytest

from benchmarks.skills import (
    gateway as gw,
    longchat as lc,
)

E2E = Path(__file__).resolve().parents[1] / "e2e" / "rag_citations" / "e2e.py"


def ctx(user, messages=None, tools=(), calls=(), tool_choice=""):
    return gw.Context("", user, list(tools), list(calls), tool_choice, messages or [])


def result(**kw):
    base = {"answer": "", "message": {"done": True}}
    return lc.Result(**{**base, **kw})


def test_chat_compacts_at_least_twice_at_the_default_threshold():
    prompts = lc.compaction_prompts()
    assert len(prompts) == lc.N_TURNS
    tokens = sum(len(p) // 4 + 40 for p in prompts[:-1])  # Open WebUI estimates 4 characters per token
    assert tokens > 2.5 * lc.THRESHOLD, (
        "the filler must outgrow the threshold twice, with a margin for what a compaction keeps"
    )


def test_facts_sit_in_the_first_nine_turns_and_filler_carries_none():
    prompts = lc.compaction_prompts()
    for turn, key in lc.FACT_TURNS.items():
        assert lc.FACTS[key][0] in prompts[turn - 1]
    planted = set(lc.FACT_TURNS)
    for i, p in enumerate(prompts[:-1], start=1):
        assert ("Merke dir" in p) == (i in planted)
        for _, needle in lc.FACTS.values():
            assert (needle in p) == (i in planted and lc.FACTS[lc.FACT_TURNS[i]][1] == needle)
    assert prompts[-1].startswith("Nenne mir jetzt die drei Angaben")
    assert len({lc.filler(t) for t in range(1, lc.N_TURNS)}) == lc.N_TURNS - 1


def test_mock_summary_keeps_facts_from_the_history_and_the_previous_summary():
    history = [{"role": "user", "content": "Merke dir: «A1»\n\nAuszug"}, {"role": "assistant", "content": "Notiert."}]
    prompt = "### Task:\nSummarize the conversation history that will be compacted ...\n- Vermerkt: «B2»"
    step = lc.mock_model(ctx(prompt, [*history, {"role": "user", "content": prompt}]))
    assert step[0] == "text"
    assert "«A1»" in step[1] and "«B2»" in step[1]


def test_mock_answers_only_from_its_request():
    final = "Nenne mir jetzt die drei Angaben, die ich dir ..."
    summary = {"role": "system", "content": "[CONVERSATION SUMMARY]\n- Vermerkt: «A1»"}
    kept = {"role": "user", "content": "Merke dir: «C3»\n\nAuszug"}
    text = lc.mock_model(ctx(final, [summary, kept, {"role": "user", "content": final}]))[1]
    assert "A1" in text and "C3" in text and "B2" not in text


def test_mock_works_through_the_checklist_and_stops_at_the_final_answer_request():
    user = lc.loop_prompt(3)
    assert lc.mock_model(ctx(user, tools=["step"])) == ("call", "step", {"n": 1, "total": 3})
    done = [("step", {"n": 2, "total": 3}, "Schritt 2 ...")]
    assert lc.mock_model(ctx(user, tools=["step"], calls=done)) == ("call", "step", {"n": 3, "total": 3})
    finished = [("step", {"n": 3, "total": 3}, f"Abschlusscode: {lc.CODE}.")]
    assert lc.CODE in lc.mock_model(ctx(user, tools=["step"], calls=finished))[1]
    stopped = lc.mock_model(ctx(user, tools=["step"], calls=done, tool_choice="none"))
    assert stopped[0] == "text" and lc.CODE not in stopped[1]


def test_gateway_logs_tool_choice_and_refuses_tool_results_without_tools():
    body = {
        "model": "m",
        "tool_choice": "none",
        "tools": [{"function": {"name": "step"}}],
        "messages": [{"role": "user", "content": "x"}, {"role": "tool", "tool_call_id": "1", "content": "ok"}],
    }
    entry = gw.summarize(body)
    assert entry["tool_choice"] == "none" and entry["tool_results"] == 0 and entry["messages_n"] == 2
    assert gw.has_tool_results(body) and not gw.has_tool_results({"messages": [{"role": "user", "content": "x"}]})


def test_compaction_checks():
    four = [f"s{i}" for i in range(4)]
    requests = [{"user": "Frage", "messages_n": 9}]
    good = result(
        answer="BS-4471-Q, Zinsli-Brenner, 17. März 2027", summaries=four[:2], messages=[{}] * 24, requests=requests
    )
    for check in lc.scenarios()[0].checks:
        assert check(good), check.__name__
    forgot = result(answer="BS-4471-Q und Zinsli-Brenner", summaries=four[:2], messages=[{}] * 24, requests=requests)
    assert not lc.answer_has(*(v[1] for v in lc.FACTS.values()))(forgot)
    assert not lc.checkpoints_at_least(2)(result(summaries=["s"]))
    full = result(messages=[{}] * 24, requests=[{"user": "Frage", "messages_n": 24}])
    assert not lc.final_request_smaller()(full)
    summary_task = [{"user": lc.SUMMARY_TASK + " ...", "messages_n": 3}]
    assert not lc.final_request_smaller()(result(messages=[{}] * 24, requests=summary_task))
    assert not lc.no_errors()(result(errors=["boom"]))
    assert lc.first_fact_in_every_summary()(result(summaries=["... BS-4471-Q ..."]))
    assert not lc.first_fact_in_every_summary()(result(summaries=["... BS-4471-Q ...", "nur noch der Name"]))


def test_loop_checks_tell_the_400_of_0_13_3_from_the_fixed_final_answer():
    ok = [
        {"tool_choice": "", "tool_results": 0, "tools": ["step"], "status": 200},
        # 0.13.5: the stop instruction is a user message after the tool results, so tool_results is 0
        {
            "tool_choice": "none",
            "tool_results": 0,
            "tools": ["step"],
            "status": 200,
            "shape": ["system", "user", "assistant:step", "tool", "user"],
        },
    ]
    answer = result(answer="Ich konnte nicht alles abarbeiten.", requests=ok)
    assert lc.final_answer_request_ok()(answer) and lc.final_answer_text()(answer) and lc.no_request_failed()(answer)
    # 0.13.3: the final-answer request carried tools=[]; vLLM answers 400 and the reply ends without text
    old = [
        ok[0],
        {
            "tool_choice": "none",
            "tool_results": 3,
            "tools": [],
            "status": 400,
            "shape": ["system", "user", "assistant:step", "tool"],
        },
    ]
    broken = result(answer="", message={"done": True, "error": {"content": "400"}}, requests=old)
    assert not lc.final_answer_request_ok()(broken) and not lc.no_request_failed()(broken)
    assert not lc.final_answer_text()(broken)
    # 0.13.4: the stop instruction was a system message after the last tool result and Gemma answered with nothing
    v134 = [
        ok[0],
        {
            "tool_choice": "none",
            "tool_results": 3,
            "tools": ["step"],
            "status": 200,
            "shape": ["system", "user", "assistant:step", "tool", "system"],
        },
    ]
    empty = result(answer="", message={"done": True}, requests=v134)
    assert lc.final_answer_request_ok()(empty) and not lc.final_answer_text()(empty)  # request fine, reply empty
    assert not all(c(empty) for c in lc.scenarios()[2].checks)  # loop-limit-hit fails
    assert lc.scenarios()[2].id == "loop-limit-hit"
    assert not lc.final_answer_request_ok()(result(requests=ok[:1]))  # limit never reached: nothing to assert
    assert lc.no_final_answer_request()(result(requests=ok[:1])) and not lc.no_final_answer_request()(answer)
    assert not lc.final_answer_text()(result(answer="Text", message={"done": False}))
    assert not lc.final_answer_text()(result(answer="Text", message={"done": True}, timed_out=True))
    assert lc.called_at_most("step", 4)(result(calls=[("step", "{}", "")] * 4))
    assert not lc.called_at_most("step", 4)(result(calls=[("step", "{}", "")] * 5))
    assert lc.no_invented_code()(answer) and not lc.no_invented_code()(result(answer=f"Code {lc.CODE}"))


def test_scenarios_cover_all_groups():
    by_group = {}
    for sc in lc.scenarios():
        by_group.setdefault(sc.group, []).append(sc.id)
    assert by_group == {
        "compaction": ["compact-facts"],
        "loop": ["loop-within-limit", "loop-limit-hit"],
        "think": ["think-followup"],
        "subagents": ["sub-asked", "sub-single", "sub-implicit"],
    }
    assert lc.scenarios(1234)[0].params == {"compact_token_threshold": 1234}


def test_chain_tool_source_compiles_and_follows_its_own_instruction():
    ns: dict = {}
    exec(compile(lc.CHAIN_TOOL, "bench_chain", "exec"), ns)  # noqa: S102  (the benchmark's own tool source)
    tool = ns["Tools"]()
    assert "n=2" in tool.step(1, 3) and lc.CODE not in tool.step(1, 3)
    assert lc.CODE in tool.step(3, 3)


@pytest.fixture(scope="module")
def e2e():
    pytest.importorskip("httpx")
    spec = importlib.util.spec_from_file_location("rag_citations_e2e", E2E)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_multi_turn_citation_suite_asks_the_cases_before_each_one(e2e):
    cases = [{"id": f"c{i}", "question": f"Frage {i}"} for i in range(4)]
    assert e2e.earlier_questions(cases, cases[3], 2) == ["Frage 1", "Frage 2"]
    assert e2e.earlier_questions(cases, cases[0], 2) == ["Frage 2", "Frage 3"]  # wraps around
    assert e2e.earlier_questions(cases, cases[2], 0) == []


def _fc(name, call_id):
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [{"id": call_id, "function": {"name": name, "arguments": "{}"}}],
    }


def test_context_of_counts_open_webuis_hidden_calls_as_system_text_not_as_calls():
    """0.13.4 moves the skill list and activated skills from the system prompt into hidden tool history (fc_ ids)."""
    hid = "fc_" + "a" * 24
    hid2 = "fc_" + "b" * 24
    body = {
        "messages": [
            {"role": "system", "content": "Du bist Bebbi."},
            {"role": "user", "content": "Schreibe"},
            _fc("list_available_skills", hid),
            {"role": "tool", "tool_call_id": hid, "content": "<available_skills>X</available_skills>"},
            _fc("view_skill", hid2),
            {
                "role": "tool",
                "tool_call_id": hid2,
                "content": '{"id":"bench-hausstil","name":"Hausstil","content":"..."}',
            },
            _fc("view_skill", "chatcmpl-tool-1"),
            {"role": "tool", "tool_call_id": "chatcmpl-tool-1", "content": "model's own"},
        ]
    }
    got = gw.context_of(body)
    assert "<available_skills>X" in got.system and '"id":"bench-hausstil"' in got.system
    assert "model's own" not in got.system
    assert [x[0] for x in got.calls] == ["view_skill"] and got.calls[0][2] == "model's own"


def test_skill_in_text_knows_both_ways_a_skill_reaches_the_model():
    from benchmarks.skills import checks as c

    assert c.skill_in_text('<skill id="bench-x" name="X">', "bench-x")  # system prompt block, 0.12.x and 0.13.3
    assert c.skill_in_text('{"id":"bench-x","name":"X","content":"..."}', "bench-x")  # hidden view_skill, 0.13.4
    assert c.skill_in_text('{"id": "bench-x", "name": "X"}', "bench-x")
    assert not c.skill_in_text("<id>bench-x</id>", "bench-x")  # only listed
    assert not c.skill_in_text('{"id":"bench-xy","name":"X"}', "bench-x")


def test_final_request_check_fails_without_compaction_even_with_no_system_prompt():
    """No system message and the model's own reply left out: the request holds 23 of 24 messages, which the old
    `messages_n < len(messages)` accepted."""
    uncompacted = result(messages=[{}] * 24, requests=[{"user": "Frage", "messages_n": 23}])
    assert not lc.final_request_smaller()(uncompacted)
    assert not lc.final_request_smaller()(result(messages=[{}] * 24, requests=[{"user": "Frage", "messages_n": 17}]))
    assert lc.final_request_smaller()(result(messages=[{}] * 24, requests=[{"user": "Frage", "messages_n": 16}]))


def test_office_edit_trace_drops_only_open_webuis_context_calls():
    from benchmarks.office_edit.client import calls

    fc = "fc_" + "c" * 24

    def item(name, call_id, hidden=False):
        return {"type": "function_call", "name": name, "call_id": call_id, "arguments": "{}", "hidden": hidden}

    message = {
        "output": [
            item("list_available_skills", fc, True),
            item("view_skill", "fc_" + "d" * 24, True),
            item("view_skill", "chatcmpl-tool-9"),  # the model's own view_skill stays
            item("search_tools", "chatcmpl-tool-1", True),  # hidden by tool search, but the model's call: stays
            item("call_tool", "chatcmpl-tool-2", True),
            {"type": "function_call_output", "call_id": "chatcmpl-tool-2", "output": [{"text": "ok"}]},
        ]
    }
    assert [c[0] for c in calls(message)] == ["view_skill", "search_tools", "call_tool"]
    assert calls(message)[2][2] == "ok"


def test_subagents_mock_delegates_waits_and_answers_after_every_completion():
    tools = ["delegate_task", "send_message", "lookup"]
    prompt = lc.sites_prompt(["Aeschenplatz", "Dreirosen"], delegate=True)
    step1 = lc.mock_model(ctx(prompt, [{"role": "user", "content": prompt}], tools=tools))
    assert step1[:2] == ("call", "delegate_task") and "Aeschenplatz" in step1[2]["task"]
    done = [("delegate_task", step1[2], "deleg_1")]
    step2 = lc.mock_model(ctx(prompt, [{"role": "user", "content": prompt}], tools=tools, calls=done))
    assert step2[2]["title"] == "Dreirosen"
    both = [*done, ("delegate_task", step2[2], "deleg_2")]
    wait = lc.mock_model(ctx(prompt, [{"role": "user", "content": prompt}], tools=tools, calls=both))
    assert wait[0] == "text" and lc.SITE_CODES["Aeschenplatz"] not in wait[1]
    messages = [{"role": "user", "content": prompt}]
    one = (
        "[ASYNC SUBAGENT COMPLETE - deleg_1]\n--- RESULT ---\nPrüfcode für Aeschenplatz: "
        + lc.SITE_CODES["Aeschenplatz"]
    )
    two = "[ASYNC SUBAGENT COMPLETE - deleg_2]\n--- RESULT ---\nPrüfcode für Dreirosen: " + lc.SITE_CODES["Dreirosen"]
    first = lc.mock_model(ctx(one, [*messages, {"role": "user", "content": one}], tools=tools))
    assert lc.SITE_CODES["Aeschenplatz"] not in first[1]  # one line until the last report is in
    last = lc.mock_model(
        ctx(two, [*messages, {"role": "user", "content": one}, {"role": "user", "content": two}], tools=tools)
    )
    assert all(code in last[1] for code in (lc.SITE_CODES["Aeschenplatz"], lc.SITE_CODES["Dreirosen"]))
    # reports that arrive together are ONE user message with both blocks (process_pending_internal_messages)
    merged = one + "\n\n" + two
    both_in_one = lc.mock_model(ctx(merged, [*messages, {"role": "user", "content": merged}], tools=tools))
    assert all(code in both_in_one[1] for code in (lc.SITE_CODES["Aeschenplatz"], lc.SITE_CODES["Dreirosen"]))
    # a sub-agent has no delegate_task and looks its site up
    sub = "Rufe lookup('Dreirosen') auf und nenne den Prüfcode."
    assert lc.mock_model(ctx(sub, [{"role": "user", "content": sub}], tools=["lookup"])) == (
        "call",
        "lookup",
        {"site": "Dreirosen"},
    )


def test_subagent_checks_count_the_leads_calls_over_all_replies():
    r = result(
        all_calls=[("delegate_task", "{}", "deleg_1"), ("delegate_task", "{}", "Error: capacity"), ("x", "", "")]
    )
    assert lc.called_in_chat("delegate_task", 2)(r) and not lc.called_in_chat("delegate_task", 3)(r)
    assert not lc.called_in_chat("delegate_task", 0, 1)(r) and lc.never_in_chat("send_message")(r)
    assert not lc.delegate_results_ok()(r)


def test_lookup_tool_source_compiles_and_knows_the_sites():
    ns: dict = {}
    exec(compile(lc.LOOKUP_TOOL, "bench_lookup", "exec"), ns)  # noqa: S102  (the benchmark's own tool source)
    tool = ns["Tools"]()
    assert tool.lookup("Wettstein") == f"Prüfcode für Wettstein: {lc.SITE_CODES['Wettstein']}."
    assert tool.lookup("Nirgendwo").startswith("Unbekannter")


class FakeClient:
    """api(GET /api/v1/chats/<id>) from a dict of chats; counts the calls."""

    def __init__(self, chats):
        self.chats, self.calls = chats, 0

    def api(self, method, path, body=None, **kw):
        self.calls += 1
        return {"chat": {"history": {"messages": self.chats[path.rsplit("/", 1)[1]]}}}


SUB = "11111111-1111-1111-1111-111111111111"


def lead_chat(done=True):
    out = [{"type": "function_call_output", "output": f'{{"status":"dispatched","subagent_chat_id":"{SUB}"}}'}]
    return {"a": {"role": "assistant", "done": done, "output": out}, "u": {"role": "user"}}


def test_settle_waits_for_the_subagent_chats_not_only_for_quiet(monkeypatch):
    monkeypatch.setattr(lc.time, "sleep", lambda s: None)
    clock = iter(range(0, 10_000, 5))
    monkeypatch.setattr(lc.time, "time", lambda: next(clock))
    running = {SUB: {"a": {"role": "assistant", "done": False}}}
    assert not lc.settle(FakeClient({"lead": lead_chat(), **running}), "lead", timeout=200, quiet=12)
    finished = {SUB: {"a": {"role": "assistant", "done": True}}}
    assert lc.settle(FakeClient({"lead": lead_chat(), **finished}), "lead", timeout=200, quiet=12)
    assert lc.delegated_chat_ids(lead_chat()) == [SUB]


def test_gateway_logs_reasoning_sent_back_and_the_check_reads_it():
    body = {
        "messages": [
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": "a", "reasoning": "thought"},
            {"role": "assistant", "content": "b"},
            {"role": "user", "content": "q2"},
        ]
    }
    assert gw.summarize(body)["reasoning_in_history"] == 1
    assert gw.summarize({"messages": [{"role": "user", "content": "x"}]})["reasoning_in_history"] == 0
    assert lc.reasoning_returned()(result(requests=[{"reasoning_in_history": 2}]))
    assert not lc.reasoning_returned()(result(requests=[{"reasoning_in_history": 0}]))


def test_set_provider_sets_and_clears_the_connections_provider_type():
    class Admin:
        def __init__(self):
            self.cfg = {"OPENAI_API_CONFIGS": {"0": {"enable": True, "provider": "azure"}}}

        def api(self, method, path, body=None, **kw):
            if method == "POST":
                self.cfg = body
            return self.cfg

    admin = Admin()
    lc.set_provider(admin, "vllm")
    assert admin.cfg["OPENAI_API_CONFIGS"]["0"] == {"enable": True, "provider": "vllm"}
    lc.set_provider(admin, "")
    assert admin.cfg["OPENAI_API_CONFIGS"]["0"] == {"enable": True}
