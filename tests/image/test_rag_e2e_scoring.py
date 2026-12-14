"""The scoring of tests/e2e/rag_citations/e2e.py for 0.13.5's background sub-agents: the delegation is in an earlier
reply than the answer, so the delegated count has to come from the whole branch."""

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "rag_e2e", Path(__file__).resolve().parents[1] / "e2e" / "rag_citations" / "e2e.py"
)
assert spec and spec.loader
e2e = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e2e)

CALL = {"type": "function_call", "name": "delegate_task"}


def chat():
    messages = {
        "u1": {"id": "u1", "role": "user", "parentId": None, "content": "Frage"},
        "a1": {"id": "a1", "role": "assistant", "parentId": "u1", "content": "Ich warte.", "output": [CALL, CALL]},
        "u2": {"id": "u2", "role": "user", "parentId": "a1", "content": "[ASYNC SUBAGENT COMPLETE]"},
        "a2": {"id": "a2", "role": "assistant", "parentId": "u2", "content": "Antwort", "output": []},
    }
    return {"history": {"currentId": "a2", "messages": messages}}


def test_delegations_of_an_earlier_reply_of_the_branch_are_counted():
    message = e2e.chat_message(chat())
    assert message["output"] == [] and e2e.tool_calls(message) == ["delegate_task", "delegate_task"]
    row = e2e.score({"facts": []}, message)
    assert row["delegated"] == 2


def test_the_summary_scores_the_delegated_runs_on_their_own():
    base = {"facts": ["right"], "retrieved": 1, "markers_right": 1, "markers_wrong": 0, "chunks_shown": [1]}
    rows = [
        {"id": "m-01", **base, "removed_markers": 0, "delegated": 2, "ask_user": 0},
        {"id": "m-02", **{**base, "facts": ["uncited"]}, "removed_markers": 0, "delegated": 0, "ask_user": 0},
    ]
    lines = e2e.summarize(rows, "t").split("\n")
    assert lines[-1].startswith("| all delegated | 1 |") and "| 1 (100 %) |" in lines[-1]
    assert lines[-2].startswith("| all | 2 |")
