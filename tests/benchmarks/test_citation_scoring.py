"""Conversation-wide citation numbers and background delegation in tests/e2e/rag_citations/e2e.py (Open WebUI 0.13.5)."""

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("httpx")
SPEC = importlib.util.spec_from_file_location(
    "ragcit_e2e", Path(__file__).resolve().parents[1] / "e2e" / "rag_citations" / "e2e.py"
)
e2e = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(e2e)


def src(name, ids, docs):
    return {
        "source": {"id": name, "name": name},
        "document": docs,
        "metadata": [{"source": name, "name": name}] * len(docs),
        "citation_ids": ids,
    }


def messages(third_content):
    return {
        "u1": {"id": "u1", "role": "user", "parentId": None, "content": "q1"},
        "a1": {
            "id": "a1",
            "role": "assistant",
            "parentId": "u1",
            "content": "",
            "sources": [src("A.md", [1], ["text ALPHA"])],
        },
        "u2": {"id": "u2", "role": "user", "parentId": "a1", "content": "q2"},
        "a2": {
            "id": "a2",
            "role": "assistant",
            "parentId": "u2",
            "content": "",
            "sources": [src("B.md", [2], ["text BETA"])],
        },
        "u3": {"id": "u3", "role": "user", "parentId": "a2", "content": "q3"},
        "a3": {
            "id": "a3",
            "role": "assistant",
            "parentId": "u3",
            "content": third_content,
            "sources": [src("C.md", [3], ["text GAMMA"])],
        },
    }


def fact(word, where):
    return {"answer": [word], "where": [("f", where)]}


FACTS = [fact("ALPHA", "text ALPHA"), fact("BETA", "text BETA"), fact("GAMMA", "text GAMMA")]


def run(content):
    chat = {"history": {"messages": messages(content), "currentId": "a3"}}
    return e2e.score({"facts": FACTS}, e2e.chat_message(chat))["facts"]


def test_markers_resolve_through_citation_ids_across_turns():
    assert run("ALPHA [1]\nBETA [2]\nGAMMA [3]") == ["right", "right", "right"]
    assert run("ALPHA\nBETA\nGAMMA") == ["uncited", "uncited", "uncited"]
    assert run("ALPHA [3]\nBETA [1]\nGAMMA [2]") == ["wrong", "wrong", "wrong"]
    assert run("ALPHA [4]\nBETA [9]\nGAMMA [3]") == ["wrong", "wrong", "right"]
    # the numbering of 0.13.4 (the n-th source of this message) would call every [1] a hit on the third message's file
    assert run("ALPHA [1]\nBETA [1]\nGAMMA [1]") == ["right", "wrong", "wrong"]


def test_numbered_sources_without_citation_ids_keeps_the_old_order():
    old = {
        "sources": [{"source": {"id": "x", "name": "X"}, "document": ["d"], "metadata": [{"source": "x", "name": "X"}]}]
    }
    assert [s["name"] for s in e2e.numbered_sources(old)] == ["X"]
    assert e2e.numbered_sources({"sources": [src("C.md", [3], ["d"])]})[2]["name"] == "C.md"
    assert e2e.numbered_sources({"sources": [src("C.md", [3], ["d"])]})[0]["documents"] == []


SUB = "22222222-2222-2222-2222-222222222222"


def lead(done_text, with_delegate=True):
    out = [{"type": "function_call_output", "output": f'{{"status":"dispatched","subagent_chat_id":"{SUB}"}}'}]
    return {
        "u": {"id": "u", "role": "user", "content": "q"},
        "a": {
            "id": "a",
            "role": "assistant",
            "done": True,
            "content": done_text,
            "output": out if with_delegate else [],
        },
    }


def test_delegated_chat_ids_reads_the_dispatch_result():
    assert e2e.delegated_chat_ids(lead("x")) == [SUB]
    assert e2e.delegated_chat_ids(lead("x", with_delegate=False)) == []


class Page:
    """page.request.get(url).json() from a table; chats change after `flip` calls."""

    def __init__(self, lead_chat, sub_done_after):
        self.lead_chat, self.sub_done_after, self.n = lead_chat, sub_done_after, 0
        self.request = self

    def get(self, url, headers=None):
        cid = url.rsplit("/", 1)[1]
        self.n += 1
        if cid == SUB:
            done = self.n > self.sub_done_after
            msgs = {"a": {"role": "assistant", "done": done}}
        else:
            msgs = self.lead_chat

        class R:
            def json(self_inner):
                return {"chat": {"history": {"messages": msgs, "currentId": "a"}}}

        return R()


def test_wait_for_answer_waits_for_background_subagents(monkeypatch):
    monkeypatch.setattr(e2e, "handle_dialogs", lambda page, seen: None)
    monkeypatch.setattr(e2e.time, "sleep", lambda s: None)
    monkeypatch.setattr(e2e, "SETTLE", 0)
    page = Page(lead("Ich warte"), sub_done_after=6)
    e2e.wait_for_answer(page, "lead", {}, {})
    assert page.n > 6  # did not return at the lead's first `done` reply while the sub-agent chat was running
    plain = Page(lead("Antwort", with_delegate=False), sub_done_after=0)
    e2e.wait_for_answer(plain, "lead", {}, {})
    assert plain.n == 1
