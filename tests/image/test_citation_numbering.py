"""Citation numbers shared over a chat (Open WebUI 0.13.5) against our hooks.

Since 0.13.5 ``get_source_context`` gives a source the number it has in the whole chat (``source_ids`` is kept in
``metadata["citation_source_ids"]`` and filled from the saved messages) and saves it on the source as ``citation_ids``;
the badge in a message shows that number (``utils/citations.ts`` ``getCitations``) and the position only for a source
without one. ``tool_result_with_citations`` numbers first and emits after, so the emitted source has its number. Our
hooks that emit sources or hand them to ``get_source_context`` must keep that: copies and early emits lose it, and
the badge then shows 1 where the model was told 3. The upstream functions in the fakes are copied from v0.13.5.
"""

import asyncio
import copy
import json
import types

import pytest

import kdkp_web_utils as web
import rag_citations as rc
import rag_subagents
from tests.image.test_rag_citations import GREP_RESULT, SUBAGENT_SOURCES, _subagent_chats, is_saved_chat_id
from tests.image.test_tool_result_flow import KNOWLEDGE_RESULT, middleware_with_hooks


def run(middleware, name, result, source_ids):
    """(content, [source as emitted: copied when the event is sent, as the socket serialises it])."""
    emitted = []

    async def emit(event):
        emitted.append(copy.deepcopy(event["data"]))

    content = asyncio.run(
        middleware.tool_result_with_citations(name, {}, result, {}, {}, source_ids, "Wie hoch ist die Zulage?", emit)
    )
    return content, emitted


def tag_ids(content):
    return [int(line.split('id="')[1].split('"')[0]) for line in content.splitlines() if line.startswith("<source id=")]


def test_passage_sources_are_emitted_with_the_numbers_the_model_is_told(monkeypatch):
    """Turn 2 of a chat: number 1 is an earlier source, so the two passages are 2 and 3, not 1 and 2."""
    middleware = middleware_with_hooks(monkeypatch, [])
    source_ids = {"earlier.md#0": 1}
    call = {"name": "query_knowledge_files", "call_id": "c", "arguments": "{}"}
    _, labelled, *_ = asyncio.run(middleware.execute_tool_call({}, {}, None, call, []))
    content, emitted = run(middleware, "query_knowledge_files", labelled, source_ids)
    assert tag_ids(content) == [2, 3]
    assert [s.get("citation_ids") for s in emitted] == [[2], [3]], "the emitted source has no number: wrapped copy"


def test_mcp_sources_are_emitted_with_the_numbers_the_model_is_told(monkeypatch):
    middleware = middleware_with_hooks(monkeypatch, [])
    source_ids = {"earlier.md#0": 1, "earlier.md#1": 2}
    geschaeft = json.dumps({"signatur_ges": "23.5544", "titel_ges": "Motion Stadtklima", "geschaeftsart": "Motion"})
    content, emitted = run(middleware, "grossrat_get_geschaeft", geschaeft, source_ids)
    assert tag_ids(content) == [3]
    assert [s.get("citation_ids") for s in emitted] == [[3]]


def test_a_number_saved_earlier_wins_and_a_repeated_source_keeps_its_number(monkeypatch):
    middleware = middleware_with_hooks(monkeypatch, [])
    source_ids = {}
    first, _ = run(middleware, "query_knowledge_files", KNOWLEDGE_RESULT, source_ids)
    again, emitted = run(middleware, "query_knowledge_files", KNOWLEDGE_RESULT, source_ids)
    assert tag_ids(first) == tag_ids(again) == [1, 2]
    assert [s["citation_ids"] for s in emitted] == [[1], [2]]


def test_files_tool_sources_are_emitted_with_their_numbers(monkeypatch):
    middleware = middleware_with_hooks(monkeypatch, [])
    source_ids = {"earlier.md#0": 1}
    content, emitted = run(middleware, "grep_files", GREP_RESULT, source_ids)
    assert tag_ids(content) == [2, 3]
    assert [s.get("citation_ids") for s in emitted] == [[2], [3]], "emitted before it was numbered"


def test_subagent_markers_follow_the_childs_saved_numbers_not_the_positions(monkeypatch):
    """The sub-agent chat numbered its sources 2 and 5 (an earlier turn used 1, 3, 4). Its text cites [2] and [5]; the
    parent has number 1 already, so they become 2 and 3, and the child's saved numbers must not reach the parent."""
    child = [
        {**rc_source, "citation_ids": [number]}
        for rc_source, number in zip(
            [
                {
                    "source": {"id": "f1", "name": "A.md · § 1", "type": "file"},
                    "document": ["Text A"],
                    "metadata": [{"source": "f1#0", "name": "A.md · § 1"}],
                },
                {
                    "source": {"id": "f2", "name": "B.md · § 2", "type": "file"},
                    "document": ["Text B"],
                    "metadata": [{"source": "f2#0", "name": "B.md · § 2"}],
                },
            ],
            (2, 5),
            strict=True,
        )
    ]
    chats = _subagent_chats(lambda _chat_id: copy.deepcopy(child))

    async def delegate(task, context, *, parent_chat_id, metadata, **kwargs):
        await chats.insert_new_chat("sub")
        return "A [2]. B [5]. Beides [2, 5]."

    text = asyncio.run(
        rc.wrap_delegate(delegate, chats, is_saved_chat_id)("t", "", parent_chat_id="temporary:s", metadata={})
    )
    assert text == "A [A.md · § 1]. B [B.md · § 2]. Beides [A.md · § 1; B.md · § 2]."
    assert all("citation_ids" not in s for s in rc.sources_of(text)), "the child's numbers would win over the parent's"

    middleware = middleware_with_hooks(monkeypatch, [])
    content, emitted = run(middleware, "delegate_task", text, {"earlier.md#0": 1})
    assert content.startswith("A [2]. B [3]. Beides [2, 3].")
    assert [s["citation_ids"] for s in emitted] == [[2], [3]]


def test_source_numbers_follow_the_saved_numbers_with_gaps():
    sources = [
        {"source": {"id": "a"}, "document": ["x", "y"], "metadata": [{"source": "a1", "name": "A"}, {"source": "a2"}]},
        {"source": {"id": "b"}, "document": ["z"], "metadata": [{"name": "B"}], "citation_ids": [7]},
    ]
    assert web.source_numbers(sources) == {1: ("a1", "A"), 2: ("a2", "a2"), 7: ("b", "B")}
    sources[0]["citation_ids"] = [4, 5]
    assert web.source_numbers(sources) == {4: ("a1", "A"), 5: ("a2", "a2"), 7: ("b", "B")}
    entries = web.source_entries(sources)
    assert len(entries) == 7 and entries[3] == ("a1", "A") and entries[0] == ("", "")
    # without saved numbers (messages from before 0.13.5, tools that emit their own sources): the position
    assert [k for k, _ in web.source_entries([{**sources[0], "citation_ids": None}])] == ["a1", "a2"]


def test_a_tool_takes_the_chats_next_number():
    metadata = {"citation_source_ids": {"a": 1, "b": 4}}
    assert web.chat_citation_number(metadata, "b") == 4
    assert web.chat_citation_number(metadata, "c") == 5
    assert web.chat_citation_number(metadata, "c") == 5
    assert metadata["citation_source_ids"]["c"] == 5
    assert web.chat_citation_number({}, "x") == 1


# --- sub-agents since 0.13.5: no `background` parameter, a saved chat always runs them in the background ------------


def test_foreground_follows_the_chat_not_a_parameter():
    foreground = rag_subagents.is_foreground
    assert foreground({"parent_chat_id": "temporary:s1", "metadata": {}}, is_saved_chat_id) is True
    assert foreground({"parent_chat_id": "channel:c1", "metadata": {}}, is_saved_chat_id) is True
    assert foreground({"parent_chat_id": "9c1d", "metadata": {}}, is_saved_chat_id) is False
    assert foreground({"parent_chat_id": "9c1d", "metadata": {"automation_id": "a1"}}, is_saved_chat_id) is True
    assert foreground({}, is_saved_chat_id) is None


def test_a_background_delegation_result_is_left_alone():
    chats = _subagent_chats()

    async def delegate(task, context, *, parent_chat_id, metadata, **kwargs):
        await chats.insert_new_chat("sub")
        return '{"status": "dispatched"}'

    wrapped = rc.wrap_delegate(delegate, chats, is_saved_chat_id)
    result = asyncio.run(wrapped("t", "", parent_chat_id="9c1d", metadata={}))
    assert result == '{"status": "dispatched"}' and rc.sources_of(result) == []


HEADER = (
    "[ASYNC SUBAGENT COMPLETE - d1]\nOriginal task: Taggeld [1]\n"
    "Subagent chat: sub\nStatus: completed   Duration: 1.0s\n--- RESULT ---\n"
)


def test_the_report_of_a_background_sub_agent_names_its_sources():
    """run_background -> insert_internal_message(request, user, chat_id, parent_id, content, meta, run) puts the report
    into the parent as a message: its [k] are the sub-agent chat's numbers and point at the parent's own sources."""
    chats = _subagent_chats()
    seen = []

    async def insert_internal_message(request, user, chat_id, parent_id, content, meta, run):
        seen.append(content)

    wrapped = rc.wrap_insert_internal_message(insert_internal_message, chats)
    report = HEADER + "Taggeld 730 Tage [1]."
    meta = {"type": "subagent", "delegation_id": "d1", "subagent_chat_id": "sub"}
    asyncio.run(wrapped(None, None, "9c1d", "m1", report, meta, {}))
    assert seen[-1] == report.replace("Tage [1].", "Tage [SG_165.100.md · § 2].")
    asyncio.run(wrapped(None, None, "9c1d", "m1", report, {"type": "other"}, {}))  # not a sub-agent report
    assert seen[-1] == report
    asyncio.run(wrapped(request=None, user=None, chat_id="9c1d", parent_id="m1", content=report, meta=meta, run={}))
    assert seen[-1].endswith("[SG_165.100.md · § 2].")


def fake_subagents(delegate_parameters="task, context, *, parent_chat_id, metadata, **kwargs", saved=True):
    module = types.ModuleType("open_webui.utils.subagents")
    exec(f"async def delegate({delegate_parameters}):\n    return ''", module.__dict__)  # noqa: S102
    exec(  # noqa: S102
        "async def insert_internal_message(request, user, chat_id, parent_id, content, meta, run):\n    pass",
        module.__dict__,
    )
    module.Chats = _subagent_chats()  # ty: ignore[unresolved-attribute]
    if saved:
        module.is_saved_chat_id = is_saved_chat_id  # ty: ignore[unresolved-attribute]
    return module


def test_the_sub_agent_hook_installs_on_the_0_13_5_shape_and_refuses_another():
    module = fake_subagents()
    rag_subagents.install_subagent_sources_hook(module)
    assert getattr(module.delegate, "__wrapped__", None) is not None
    assert getattr(module.insert_internal_message, "__wrapped__", None) is not None

    for broken in (fake_subagents("task, context, background, **kwargs"), fake_subagents(saved=False)):
        original = broken.delegate
        rag_subagents.install_subagent_sources_hook(broken)
        assert broken.delegate is original, "a delegate the hook does not understand must not be wrapped half-way"


# --- the reply to a background sub-agent's report ------------------------------------------------------------------


def get_citation_ids(source, source_ids):
    """utils/middleware.py of v0.13.5 (verbatim)."""
    saved_ids = source.get("citation_ids")
    saved_ids = saved_ids if isinstance(saved_ids, list) else []
    citation_ids = []
    for index, (_, meta) in enumerate(zip(source.get("document", []), source.get("metadata", []), strict=False)):
        source_id = meta.get("source") or source.get("source", {}).get("id") or "N/A"
        saved_id = saved_ids[index] if index < len(saved_ids) else None
        if type(saved_id) is int and saved_id > 0:
            source_ids[source_id] = saved_id
        elif source_id not in source_ids:
            source_ids[source_id] = max(source_ids.values(), default=0) + 1
        citation_ids.append(source_ids[source_id])
    source["citation_ids"] = citation_ids
    return citation_ids


REPORT = (
    HEADER + "Taggeld 730 Tage [SG_165.100.md · § 2]. Sperrfrist [SG_162.100.md · § 37]. Beides "
    "[SG_165.100.md · § 2; SG_162.100.md · § 37]. Unbekannt [Foo; SG_162.100.md · § 37]. Link [x](https://x)."
)


def report_and_tags(form_data):
    """The report as the model reads it, and the block (tags and citation rule) added after it."""
    report, _, block = form_data["messages"][-1]["content"].partition("\n\n<sources>\n")
    return report, block


def background_reply(message_meta, user_content=REPORT, source_ids=None, early=False, per_chat=None, events=None):
    """What process_chat_payload returns for the reply to an internal message, run through the hook."""
    stored = {"u1": {"id": "u1", "role": "user", "meta": message_meta}}

    class Chats:
        get_chat_by_id = _subagent_chats(per_chat).get_chat_by_id

        @staticmethod
        async def get_message_by_id_and_message_id(chat_id, message_id):
            return stored.get(message_id)

    from tests.image.test_mcp_citations import upstream_get_source_context

    middleware = types.SimpleNamespace(
        Chats=Chats,
        is_saved_chat_id=is_saved_chat_id,
        get_citation_ids=get_citation_ids,
        get_source_context=upstream_get_source_context,
    )
    metadata = {"chat_id": "9c1d", "user_message_id": "u1", "citation_source_ids": dict(source_ids or {})}
    form_data = {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": user_content}]}
    events = [] if events is None else events

    async def process_chat_payload(request, form_data, user, metadata, model):
        return form_data, metadata, events, early

    wrapped = rag_subagents.wrap_process_chat_payload(process_chat_payload, middleware)
    asyncio.run(wrapped(None, form_data, None, metadata, {}))
    return form_data, metadata, events


SUBAGENT_META = {"internal": True, "type": "subagent", "delegation_id": "d1", "subagent_chat_id": "sub"}


def test_the_reply_to_a_background_report_carries_its_sources_in_the_chats_numbers():
    form_data, metadata, events = background_reply(SUBAGENT_META, source_ids={"earlier": 1, "f2#5": 2})
    assert len(events) == 1
    sources = events[0]["sources"]
    # f2#5 was cited before (2): it keeps its number; f3#0 is new and takes the next one
    assert [s["citation_ids"] for s in sources] == [[3], [2]]
    assert [s["source"]["name"] for s in sources] == ["SG_165.100.md · § 2", "SG_162.100.md · § 37"]
    assert metadata["citation_source_ids"] == {"earlier": 1, "f2#5": 2, "f3#0": 3}
    # the model reads the numbers the badges will show; a bracket with an unknown label and a link stay
    report, block = report_and_tags(form_data)
    assert report == REPORT.replace("[SG_165.100.md · § 2]", "[3]").replace("[SG_162.100.md · § 37]", "[2]").replace(
        "[SG_165.100.md · § 2; SG_162.100.md · § 37]", "[2, 3]"
    )
    assert "[Foo; SG_162.100.md · § 37]" in report
    # what a foreground result carried: the <source> tags of these numbers and the rule to cite with them
    assert (
        '<source id="3" name="SG_165.100.md · § 2"' in block and '<source id="2" name="SG_162.100.md · § 37"' in block
    )
    assert block.endswith(rag_subagents.BACKGROUND_CITATION_NOTE) and "Quelle: <file>" in block
    # the badge the frontend draws is the number of the model's marker: getCitations gives the same keys
    assert {n: label for n, (_, label) in web.source_numbers(sources).items()} == {
        3: "SG_165.100.md · § 2",
        2: "SG_162.100.md · § 37",
    }


def test_sources_of_several_background_reports_are_all_attached():
    other = [
        {
            "source": {"id": "f9", "name": "Taggeld.pdf · S. 4", "type": "file"},
            "document": ["x"],
            "metadata": [{"source": "f9#1", "name": "Taggeld.pdf · S. 4", "file_id": "f9"}],
        }
    ]
    meta = {**SUBAGENT_META, "subagent_chat_ids": ["sub", "sub2"]}
    content = (
        REPORT + "\n\n" + HEADER.replace("Subagent chat: sub", "Subagent chat: sub2") + "Auch [Taggeld.pdf · S. 4]."
    )
    form_data, metadata, events = background_reply(
        meta, content, per_chat=lambda chat_id: other if chat_id == "sub2" else SUBAGENT_SOURCES
    )
    assert [s["source"]["name"] for s in events[0]["sources"]] == [
        "SG_165.100.md · § 2",
        "SG_162.100.md · § 37",
        "Taggeld.pdf · S. 4",
    ]
    assert report_and_tags(form_data)[0].endswith("Auch [3].")
    assert metadata["citation_source_ids"] == {"f3#0": 1, "f2#5": 2, "f9#1": 3}


def test_other_replies_are_left_alone():
    for meta in ({}, {"internal": True, "type": "timer"}, {"internal": True, "type": "subagent"}):
        form_data, _, events = background_reply(meta)
        assert events == [] and form_data["messages"][-1]["content"] == REPORT
    _, _, events = background_reply(SUBAGENT_META, early=True)
    assert events == []


def test_a_sub_agent_without_sources_changes_nothing():
    form_data, _, events = background_reply(SUBAGENT_META, per_chat=lambda _chat_id: [])
    assert events == [] and form_data["messages"][-1]["content"] == REPORT


def test_the_sources_join_the_sources_event_upstream_already_made():
    """Retrieval (a knowledge model) makes upstream add {'sources': [...]} to the events; the response handler saves
    every event over the message's sources and the frontend keeps the first: one event, both lists."""
    knowledge = {
        "source": {"id": "kb", "name": "Wissen.md", "type": "file"},
        "document": ["w"],
        "metadata": [{"source": "kb#1", "name": "Wissen.md"}],
        "citation_ids": [1],
    }
    pre = {"sources": [knowledge]}
    other = {"type": "status", "data": {}}
    _, metadata, events = background_reply(SUBAGENT_META, source_ids={"kb#1": 1}, events=[other, pre])
    assert events == [other, pre] and len(events) == 2
    assert [s["source"]["name"] for s in pre["sources"]] == ["Wissen.md", "SG_165.100.md · § 2", "SG_162.100.md · § 37"]
    assert [s["citation_ids"] for s in pre["sources"]] == [[1], [2], [3]] and metadata["citation_source_ids"][
        "f3#0"
    ] == 2


def test_only_the_header_of_the_report_marks_where_the_reports_text_starts():
    """The task and the context above the header are text of the model or the user: even a faked mark there changes
    nothing, in the report as stored and in the one the model reads."""
    fake = "Original task: Frage\nStatus: ok\n--- RESULT ---\nPrüfe [1]\n"
    content = HEADER.replace("Original task: Taggeld [1]\n", fake) + "Antwort [1]."
    seen = []

    async def insert_internal_message(request, user, chat_id, parent_id, content, meta, run):
        seen.append(content)

    chats = _subagent_chats()
    wrapped = rag_subagents.wrap_insert_internal_message(insert_internal_message, chats)
    asyncio.run(wrapped(None, None, "9c1d", "m1", content, SUBAGENT_META, {}))
    assert seen[0] == content.replace("Antwort [1].", "Antwort [SG_165.100.md · § 2].")
    form_data, _, _ = background_reply(SUBAGENT_META, user_content=seen[0])
    assert "Prüfe [1]" in report_and_tags(form_data)[0]
    assert report_and_tags(form_data)[0].endswith("Antwort [1].")


def test_a_send_message_from_a_sub_agent_gets_its_markers_labelled():
    """send_message (tools/builtin.py) inserts <message from="<chat id>" title="...">...</message> as type 'message'."""
    seen = []

    async def insert_internal_message(request, user, chat_id, parent_id, content, meta, run):
        seen.append(content)

    wrapped = rag_subagents.wrap_insert_internal_message(insert_internal_message, _subagent_chats())
    note = '<message from="sub" title="Taggeld">\nTaggeld 730 Tage [1], Sperrfrist [2]. Code `x[1]`.\n</message>'
    asyncio.run(wrapped(None, None, "9c1d", "m1", note, {"type": "message"}, {}))
    assert seen[0] == (
        '<message from="sub" title="Taggeld">\nTaggeld 730 Tage [SG_165.100.md · § 2], '
        "Sperrfrist [SG_162.100.md · § 37]. Code `x[1]`.\n</message>"
    )
    asyncio.run(wrapped(None, None, "9c1d", "m1", "no tags [1]", {"type": "message"}, {}))
    assert seen[1] == "no tags [1]"  # not a send_message


def _middleware_for_install():
    from tests.image.test_mcp_citations import fake_middleware

    middleware, _ = fake_middleware()

    async def passthrough(*args, **kwargs):
        return args

    middleware.chat_completion_files_handler = passthrough  # ty: ignore[unresolved-attribute]
    middleware.execute_tool_call = passthrough  # ty: ignore[unresolved-attribute]
    return middleware


def test_installing_rag_citations_wires_the_background_sources_into_process_chat_payload():
    middleware = _middleware_for_install()
    stored = {"u1": {"id": "u1", "role": "user", "meta": SUBAGENT_META}}

    class Chats:
        get_chat_by_id = _subagent_chats().get_chat_by_id

        @staticmethod
        async def get_message_by_id_and_message_id(chat_id, message_id):
            return stored.get(message_id)

    middleware.Chats = Chats  # ty: ignore[unresolved-attribute]
    middleware.get_citation_ids = get_citation_ids  # ty: ignore[unresolved-attribute]
    middleware.is_saved_chat_id = is_saved_chat_id  # ty: ignore[unresolved-attribute]
    rc.install_rag_citations_hook(middleware)
    form_data = {"messages": [{"role": "user", "content": REPORT}]}
    metadata = {"chat_id": "9c1d", "user_message_id": "u1"}
    _, _, events, _ = asyncio.run(middleware.process_chat_payload(None, form_data, None, metadata, {}))
    assert [s["citation_ids"] for s in events[0]["sources"]] == [[1], [2]]
    assert form_data["messages"][-1]["content"].count("[1, 2]") == 1


def test_a_middleware_without_what_the_background_sources_need_stops_the_install():
    """post_import_hooks turns the error into a stopped server under DCC_HOOKS_STRICT, and into a log line otherwise."""
    for name in ("Chats", "is_saved_chat_id", "get_citation_ids", "process_chat_payload"):
        middleware = _middleware_for_install()
        delattr(middleware, name)
        with pytest.raises(RuntimeError, match=name):
            rc.install_rag_citations_hook(middleware)


def test_a_merged_message_of_three_reports_gets_every_report_renumbered_and_all_sources():
    """process_pending_internal_messages joins reports that are pending together into one user message (blank line
    between them) with meta.delegation_ids and meta.subagent_chat_ids."""
    per_chat = {
        "s1": SUBAGENT_SOURCES[:1],
        "s2": SUBAGENT_SOURCES[1:],
        "s3": [
            {
                "source": {"id": "f9", "name": "Taggeld.pdf · S. 4", "type": "file"},
                "document": ["x"],
                "metadata": [{"source": "f9#1", "name": "Taggeld.pdf · S. 4", "file_id": "f9"}],
            }
        ],
    }
    texts = {"s1": "A [SG_165.100.md · § 2].", "s2": "B [SG_162.100.md · § 37].", "s3": "C [Taggeld.pdf · S. 4]."}

    def report(chat_id, number):
        header = HEADER.replace("d1", f"d{number}").replace("Subagent chat: sub", f"Subagent chat: {chat_id}")
        return header + texts[chat_id]

    content = "\\n\\n".join(report(c, i) for i, c in enumerate(("s1", "s2", "s3"), 1))
    meta = {
        "internal": True,
        "type": "subagent",
        "delegation_ids": ["d1", "d2", "d3"],
        "subagent_chat_ids": ["s1", "s2", "s3"],
    }
    form_data, metadata, events = background_reply(meta, content, per_chat=per_chat.get)
    text, block = report_and_tags(form_data)
    assert [s["source"]["name"] for s in events[0]["sources"]] == [
        "SG_165.100.md · § 2",
        "SG_162.100.md · § 37",
        "Taggeld.pdf · S. 4",
    ]
    assert text.count("A [1].") == text.count("B [2].") == text.count("C [3].") == 1
    assert block.count("<source id=") == 3 and metadata["citation_source_ids"] == {"f3#0": 1, "f2#5": 2, "f9#1": 3}


def test_the_reply_that_answers_a_later_report_also_renumbers_and_carries_the_earlier_one():
    """The lead answers the first report with one line and the second with the answer: that answer cites both, and the
    first report is in the history with its labels."""
    first = (
        HEADER.replace("d1", "d0").replace("Subagent chat: sub", "Subagent chat: s1") + "Erstens [SG_165.100.md · § 2]."
    )
    second = HEADER.replace("Subagent chat: sub", "Subagent chat: s2") + "Zweitens [SG_162.100.md · § 37]."
    per_chat = {"s1": SUBAGENT_SOURCES[:1], "s2": SUBAGENT_SOURCES[1:]}
    stored = {
        "u0": {"id": "u0", "role": "user", "parentId": None, "meta": {**SUBAGENT_META, "subagent_chat_id": "s1"}},
        "a0": {"id": "a0", "role": "assistant", "parentId": "u0", "meta": {}},
        "u1": {"id": "u1", "role": "user", "parentId": "a0", "meta": {**SUBAGENT_META, "subagent_chat_id": "s2"}},
    }

    class Chats:
        get_chat_by_id = _subagent_chats(per_chat.get).get_chat_by_id

        @staticmethod
        async def get_message_by_id_and_message_id(chat_id, message_id):
            return stored.get(message_id)

        @staticmethod
        async def get_messages_map_by_chat_id(chat_id):
            return stored

    def get_message_list(messages, message_id):
        out = []
        while message_id:
            out.append(messages[message_id])
            message_id = messages[message_id].get("parentId")
        return out[::-1]

    from tests.image.test_mcp_citations import upstream_get_source_context

    middleware = types.SimpleNamespace(
        Chats=Chats,
        is_saved_chat_id=is_saved_chat_id,
        get_citation_ids=get_citation_ids,
        get_source_context=upstream_get_source_context,
        get_message_list=get_message_list,
    )
    form_data = {
        "messages": [
            {"role": "user", "content": first},
            {"role": "assistant", "content": "Eine Zeile."},
            {"role": "user", "content": second},
        ]
    }
    metadata = {"chat_id": "9c1d", "user_message_id": "u1", "citation_source_ids": {"f3#0": 1}}

    async def process_chat_payload(request, form_data, user, metadata, model):
        return form_data, metadata, [], False

    wrapped = rag_subagents.wrap_process_chat_payload(process_chat_payload, middleware)
    _, _, events, _ = asyncio.run(wrapped(None, form_data, None, metadata, {}))
    assert [s["citation_ids"] for s in events[0]["sources"]] == [[1], [2]]
    assert form_data["messages"][0]["content"].endswith("Erstens [1].")
    report, block = form_data["messages"][2]["content"].partition("\n\n<sources>\n")[::2]
    assert report.endswith("Zweitens [2].")
    assert block.count("<source id=") == 1 and 'id="2"' in block  # tags only for this turn's report


def _branch_middleware(stored, per_chat):
    class Chats:
        get_chat_by_id = _subagent_chats(per_chat.get).get_chat_by_id

        @staticmethod
        async def get_message_by_id_and_message_id(chat_id, message_id):
            return stored.get(message_id)

        @staticmethod
        async def get_messages_map_by_chat_id(chat_id):
            return stored

    def get_message_list(messages, message_id):
        out = []
        while message_id:
            out.append(messages[message_id])
            message_id = messages[message_id].get("parentId")
        return out[::-1]

    from tests.image.test_mcp_citations import upstream_get_source_context

    return types.SimpleNamespace(
        Chats=Chats,
        is_saved_chat_id=is_saved_chat_id,
        get_citation_ids=get_citation_ids,
        get_source_context=upstream_get_source_context,
        get_message_list=get_message_list,
    )


def test_an_earlier_question_in_the_chat_keeps_its_sub_agents_out_of_the_answer():
    """Only the reports after the user's last own message belong to this answer; those of the first question stay with
    the first question's replies (a second question must not show them, nor read their chats)."""

    def user(i, parent, meta=None):
        return {"id": i, "role": "user", "parentId": parent, "meta": meta or {}}

    stored = {
        "q1": user("q1", None),
        "r1": user("r1", "q1", {**SUBAGENT_META, "subagent_chat_id": "s1"}),
        "q2": user("q2", "r1"),
        "r2": user("r2", "q2", {**SUBAGENT_META, "subagent_chat_id": "s2"}),
        "r3": user("r3", "r2", {**SUBAGENT_META, "subagent_chat_id": "s3"}),
    }
    stored["q2"]["parentId"] = "r1"
    reads = []
    per_chat = {"s1": SUBAGENT_SOURCES[:1], "s2": SUBAGENT_SOURCES[1:], "s3": SUBAGENT_SOURCES[:1]}
    middleware = _branch_middleware(stored, per_chat)
    real = middleware.Chats.get_chat_by_id

    async def counted(chat_id):
        reads.append(chat_id)
        return await real(chat_id)

    middleware.Chats.get_chat_by_id = staticmethod(counted)
    form_data = {"messages": [{"role": "user", "content": "x"}]}
    metadata = {"chat_id": "9c1d", "user_message_id": "r3", "citation_source_ids": {}}

    async def process_chat_payload(request, form_data, user, metadata, model):
        return form_data, metadata, [], False

    wrapped = rag_subagents.wrap_process_chat_payload(process_chat_payload, middleware)
    _, _, events, _ = asyncio.run(wrapped(None, form_data, None, metadata, {}))
    assert sorted(reads) == ["s2", "s3"], "the first question's sub-agent chat s1 is not read"
    assert [s["source"]["name"] for s in events[0]["sources"]] == ["SG_162.100.md · § 37", "SG_165.100.md · § 2"]


def test_a_sub_agent_chat_is_read_through_the_message_column_not_the_rebuilt_history():
    async def meta(chat_id):
        return types.SimpleNamespace(current_message_id="m9")

    async def column(chat_id, message_id, key):
        assert (chat_id, message_id, key) == ("sub", "m9", "sources")
        return SUBAGENT_SOURCES

    async def never(chat_id):
        raise AssertionError("the whole chat was read")

    chats = types.SimpleNamespace(get_chat_metadata_by_id=meta, get_message_metadata=column, get_chat_by_id=never)
    assert asyncio.run(rag_subagents.child_sources(chats, "sub")) == SUBAGENT_SOURCES

    async def none(chat_id):
        return None

    chats.get_message_metadata = lambda *a: none(None)  # ty: ignore[invalid-assignment]
    assert asyncio.run(rag_subagents.child_sources(chats, "sub")) == []


def test_a_label_the_sub_agent_wrote_itself_takes_the_one_source_of_its_file():
    numbers = {"SG_162.100.md · § 12-15": [4], "SG_162.200.md · § 1": [5], "SG_162.200.md · § 9": [6]}
    text = "A [SG_162.100.md · § 13]. B [SG_162.200.md · § 3]. C [SG_162.100.md · § 13; SG_162.200.md · § 9]. D [x]."
    assert rag_subagents.renumber_labels(text, numbers) == (
        "A [4]. B [SG_162.200.md · § 3]. C [4, 6]. D [x]."  # two sources of SG_162.200.md: B stays
    )
