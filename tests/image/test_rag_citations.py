"""Tests for rag_citations: one source per passage, excerpts in tool tags, sub-agent sources for the parent.

Source shapes as Open WebUI v0.12.3 builds them (retrieval/utils.py get_sources_from_items for files in the chat;
utils/middleware.py get_citation_source_from_tool_result for query_knowledge_files; a sub-agent chat's message).
"""

import asyncio
import json
import types

import rag_citations as rc

CHUNK_A = "#### § 24\n1 Mitarbeiterinnen und Mitarbeiter die Nachtarbeit leisten, erhalten eine Nachtarbeitszulage von Fr. 9.20 pro Stunde.\n\n#### § 25\n1 …"
CHUNK_B = "#### § 31\n1 Wird Pikett geleistet, betragen die Vergütungen: – für Pikett an Werktagen Fr. 3.80 pro Stunde"
CHUNK_C = "1 Die Mitarbeiterinnen und Mitarbeiter haben jährlich mindestens 4 Wochen Ferien."


def file_source(name: str, file_id: str, chunks: list[tuple[str, dict]], kind: str = "collection") -> dict:
    return {
        "source": {"id": "kb-1", "name": "Personalrecht", "type": kind},
        "document": [text for text, _ in chunks],
        "metadata": [{"source": name, "name": name, "file_id": file_id, **meta} for _, meta in chunks],
        "distances": [0.9 - i / 10 for i in range(len(chunks))],
    }


def numbers(sources: list) -> list[str]:
    return [label for _, label in rc.numbered(sources)]


def test_each_chunk_is_its_own_numbered_source_with_a_locator():
    sources = [
        file_source("SG_162.200.md", "f1", [(CHUNK_A, {"start_index": 0}), (CHUNK_B, {"start_index": 4000})]),
        file_source("SG_162.100.md", "f2", [(CHUNK_C, {"start_index": 900})]),
    ]
    split = rc.split_passages(sources)
    assert numbers(sources) == ["SG_162.200.md", "SG_162.100.md"]  # upstream: one number per file
    assert numbers(split) == [
        "SG_162.200.md · § 24–25",
        "SG_162.200.md · § 31",
        "SG_162.100.md · «1 Die Mitarbeiterinnen und Mitarbeiter haben …»",  # no heading: the first words
    ]
    assert [s["document"] for s in split] == [[CHUNK_A], [CHUNK_B], [CHUNK_C]]
    assert [s["source"]["name"] for s in split] == numbers(split)  # the tag's name attribute
    assert split[0]["metadata"][0]["file_id"] == "f1"  # the citation modal still opens the file
    assert [s["distances"] for s in split] == [[0.9], [0.8], [0.9]]


def test_chunks_without_start_index_stay_apart():
    # The Markdown header splitter sets start_index 0 on every chunk.
    source = file_source("SG_162.200.md", "f1", [(CHUNK_A, {"start_index": 0}), (CHUNK_B, {"start_index": 0})])
    assert len(rc.numbered(rc.split_passages([source]))) == 2


def test_the_same_chunk_found_twice_keeps_one_number():
    once = file_source("SG_162.200.md", "f1", [(CHUNK_A, {"start_index": 0})])
    again = file_source("SG_162.200.md", "f1", [(CHUNK_A, {"start_index": 0}), (CHUNK_B, {"start_index": 4000})])
    assert len(rc.numbered(rc.split_passages([once, again]))) == 2


def test_page_wins_and_counts_from_one():
    assert rc.locator(CHUNK_A, {"page": 3}) == "S. 4"
    assert rc.locator(CHUNK_A, {"page": 0}) == "S. 1"
    assert rc.locator(CHUNK_A, {"page": 3, "page_label": "iv"}) == "S. iv"
    assert rc.locator("## Einleitung\nText", {}) == "Einleitung"
    assert rc.locator("Text ohne Überschrift", {}) == "«Text ohne Überschrift …»"  # the first words
    assert rc.locator("", {}) == ""
    assert rc.locator("### Art. 5 Zweck\nText", {}) == "Art. 5"


def test_other_sources_stay_as_they_are():
    web = {
        "source": {"name": "search_web", "id": "search_web"},
        "document": ["a", "b"],
        "metadata": [{"source": "https://a", "name": "A"}, {"source": "https://b", "name": "B"}],
    }
    note = {
        "source": {"id": "n1", "name": "Notiz", "type": "note"},
        "document": ["x"],
        "metadata": [{"source": "Notiz"}],
    }
    mcp = {"source": {"id": "u", "name": "GR 23.5544", "type": "mcp"}, "document": ["y"], "metadata": [{"source": "u"}]}
    assert rc.split_passages([web, note, mcp]) == [web, note, mcp]


def test_only_subagent_sources_get_an_excerpt_in_their_tag():
    calls = []

    def original(sources, source_ids=None, include_content=True):
        calls.append((len(sources), include_content, sources[0]["document"][0] if include_content else None))
        return "<t/>"

    context = rc.wrap_source_context(original)
    passages = rc.split_passages([file_source("SG_162.200.md", "f1", [(CHUNK_A + " x" * 400, {"start_index": 0})])])
    from_subagent = rc.for_parent(passages)
    context([*passages, *from_subagent], {}, include_content=False)
    # a knowledge chunk is in the tool message already: empty tag, as upstream
    assert calls[0] == (1, False, None)
    # a sub-agent's source is not: the tag carries the start of the chunk
    assert calls[1][1] is True and len(calls[1][2]) <= rc.MAX_CONTEXT_CHARS and calls[1][2].startswith("#### § 24")
    calls.clear()
    context(passages, {}, include_content=True)  # classic RAG: the whole chunk, as upstream
    assert calls == [(1, True, passages[0]["document"][0])]


def test_tool_result_chunks_carry_the_label_of_their_tag():
    result = json.dumps([
        {"content": CHUNK_A, "source": "SG_162.200.md", "file_id": "f1", "distance": 0.8},
        {"content": "Notiz", "source": "Notiz", "note_id": "n1", "type": "note"},
    ])
    labelled = json.loads(rc.label_chunks(result))
    assert labelled[0]["citation"] == "SG_162.200.md · § 24–25"
    assert "citation" not in labelled[1]
    assert rc.label_chunks('{"error": "x"}') == '{"error": "x"}'
    # the label matches the name of the source the citation hook makes from the same result
    upstream = [file_source("SG_162.200.md", "f1", [(CHUNK_A, {})], kind="file")]
    assert rc.split_passages(upstream)[0]["source"]["name"] == labelled[0]["citation"]


def test_execute_tool_call_labels_only_knowledge_tools():
    async def original(form_data, metadata, event_caller, tool_call):
        return {}, json.dumps([{"content": CHUNK_B, "source": "a.md", "file_id": "f"}]), None, "builtin"

    hook = rc.wrap_execute_tool_call(original)
    out = asyncio.run(hook({}, {}, None, {"name": "query_knowledge_files", "call_id": "call_1", "arguments": "{}"}))
    assert json.loads(out[1])[0]["citation"] == "a.md · § 31"
    out = asyncio.run(hook({}, {}, None, {"name": "fetch_url", "call_id": "call_1", "arguments": "{}"}))
    assert "citation" not in json.loads(out[1])[0]


def test_query_knowledge_files_sources_are_split_and_delegate_takes_the_kept_ones():
    def original(tool_name, tool_params, tool_result, tool_id=""):
        return [file_source("SG_162.200.md", "f1", [(CHUNK_A, {}), (CHUNK_B, {})], kind="file")]

    hook = rc.wrap_citation_source(original)
    assert len(hook("query_knowledge_files", {}, "[...]")) == 2
    assert len(hook("fetch_url", {}, "page")) == 1
    text = "Text [SG_165.100.md · § 2]"
    assert hook("delegate_task", {}, rc.with_sources(text, ["kept"])) == ["kept"]
    # Another request's result with the same text, or one Open WebUI turned into a new string, carries nothing.
    assert hook("delegate_task", {}, text) == []
    assert hook("delegate_task", {}, str(rc.with_sources(text, ["kept"]))) == []


def test_citation_tool_names_gain_delegate_task():
    names = rc.WithSubagents(("fetch_url", "query_knowledge_files"))
    assert "delegate_task" in names and "fetch_url" in names and "search_web" not in names


SUBAGENT_SOURCES = [
    {
        "source": {"id": "f3", "name": "SG_165.100.md · § 2", "type": "file"},
        "document": ["3 Bei Arbeitsunfähigkeit aufgrund von Krankheit … Taggeld in der Höhe von 80% des Lohnes …"],
        "metadata": [{"source": "f3#0", "name": "SG_165.100.md · § 2", "file_id": "f3", rc.MARKER: True}],
    },
    {
        "source": {"id": "f2", "name": "SG_162.100.md · § 37", "type": "file"},
        "document": ["Sperrfrist von 365 Tagen"],
        "metadata": [{"source": "f2#5", "name": "SG_162.100.md · § 37", "file_id": "f2"}],
    },
]


def test_relabel_turns_the_subagents_numbers_into_labels():
    text = (
        "Taggeld 80 % während 730 Tagen [1]. Sperrfrist 365 Tage [2]. Beides [1, 2]. Falsch [7]. Link [1](https://x)."
    )
    assert rc.relabel(text, SUBAGENT_SOURCES) == (
        "Taggeld 80 % während 730 Tagen [SG_165.100.md · § 2]. Sperrfrist 365 Tage [SG_162.100.md · § 37]."
        " Beides [SG_165.100.md · § 2; SG_162.100.md · § 37]. Falsch [7]. Link [1](https://x)."
    )


def test_relabel_leaves_code_and_brackets_of_other_meaning_alone():
    text = (
        "Wert `arr[1]` und a[0] + b[9] sowie [3] und [1, 7]; Tabelle | x[5] |\n"
        "```py\nx = arr[1]\n```\nDann [1]. Offen ```\nrest[1]"
    )
    assert rc.relabel(text, SUBAGENT_SOURCES) == (
        "Wert `arr[1]` und a[0] + b[9] sowie [3] und [1, 7]; Tabelle | x[5] |\n"
        "```py\nx = arr[1]\n```\nDann [SG_165.100.md · § 2]. Offen ```\nrest[1]"
    )


def test_a_stray_fence_makes_code_only_up_to_the_next_blank_line():
    text = "Vorher ``` Rest [1]\n\nDanach [2] und [1]."
    assert rc.relabel(text, SUBAGENT_SOURCES) == (
        "Vorher ``` Rest [1]\n\nDanach [SG_162.100.md · § 37] und [SG_165.100.md · § 2]."
    )
    closed = "```\nx[1]\n\ny[2]\n```\nDann [2]."
    assert rc.relabel(closed, SUBAGENT_SOURCES) == closed.replace("Dann [2]", "Dann [SG_162.100.md · § 37]")


def is_saved_chat_id(chat_id):
    """utils/chat_id.py of v0.13.5 (verbatim)."""
    return bool(chat_id) and not chat_id.startswith(("temporary:", "local:", "channel:", "folder:"))


def _subagent_chats(sources_for=None):
    created = []

    class FakeChats:
        async def insert_new_chat(self, chat_id, *args, **kwargs):
            created.append(chat_id)
            return types.SimpleNamespace(id=chat_id)

        async def get_chat_by_id(self, chat_id):
            sources = sources_for(chat_id) if sources_for else SUBAGENT_SOURCES
            message = {"role": "assistant", "content": "…", "sources": sources}
            return types.SimpleNamespace(chat={"history": {"currentId": "m", "messages": {"m": message}}})

    chats = FakeChats()
    chats.insert_new_chat = rc.wrap_insert_new_chat(chats.insert_new_chat)
    return chats


def test_delegate_hands_sources_to_the_parent():
    chats = _subagent_chats()

    async def delegate(task, context, *, parent_chat_id, metadata, **kwargs):
        await chats.insert_new_chat(f"sub-{task}")
        return "Taggeld 730 Tage [1]."

    wrapped = rc.wrap_delegate(delegate, chats, is_saved_chat_id)
    text = asyncio.run(wrapped("a", "", parent_chat_id="temporary:s1", metadata={}))
    assert text == "Taggeld 730 Tage [SG_165.100.md · § 2]."
    kept = rc.sources_of(text)
    assert [s["source"]["name"] for s in kept] == ["SG_165.100.md · § 2", "SG_162.100.md · § 37"]
    assert all(m.get(rc.EXCERPT) for s in kept for m in s["metadata"])  # their tags get an excerpt

    async def failing(task, context, *, parent_chat_id, metadata, **kwargs):
        await chats.insert_new_chat("x")
        return "Error: sub-agent failed."

    assert (
        asyncio.run(
            rc.wrap_delegate(failing, chats, is_saved_chat_id)("a", "", parent_chat_id="temporary:s1", metadata={})
        )
        == "Error: sub-agent failed."
    )


def test_parallel_delegates_each_find_their_own_chat():
    chats = _subagent_chats(lambda cid: [{**SUBAGENT_SOURCES[0], "metadata": [{"source": cid, "name": cid}]}])

    async def delegate(task, context, *, parent_chat_id, metadata, **kwargs):
        await chats.insert_new_chat(f"chat-{task}")
        await asyncio.sleep(0.01 if task == "a" else 0)
        return f"{task} [1]"

    async def both():
        wrapped = rc.wrap_delegate(delegate, chats, is_saved_chat_id)
        return await asyncio.gather(
            wrapped("a", "", parent_chat_id="temporary:s1", metadata={}),
            wrapped("b", "", parent_chat_id="temporary:s1", metadata={}),
        )

    assert asyncio.run(both()) == ["a [chat-a]", "b [chat-b]"]


def test_knowledge_tool_reranks_top_k_candidates():
    calls = []

    async def original(request, collection_names, queries, embedding_function, k, user=None):
        calls.append(("original", k))
        return {}

    async def hybrid(**kwargs):
        calls.append(("hybrid", kwargs["k"], kwargs["k_reranker"], kwargs["queries"]))
        return {}

    async def get_config(*keys):
        return {
            "rag.enable_hybrid_search": True,
            "rag.top_k": 20,
            "rag.relevance_threshold": 0.0,
            "rag.hybrid_bm25_weight": 0.5,
            "rag.enable_hybrid_search_enriched_texts": True,
        }

    utils = types.SimpleNamespace(query_collection_with_hybrid_search=hybrid)
    request = types.SimpleNamespace(app=types.SimpleNamespace(state=types.SimpleNamespace(RERANKING_FUNCTION=None)))
    wrapped = rc.wrap_query_collection(original, utils, get_config)
    asyncio.run(wrapped(request, ["kb"], ["q", ""], None, 5))  # the tool: 5 results from 20 candidates
    asyncio.run(wrapped(request, ["kb"], ["q"], None, 20))  # the chat path: unchanged
    asyncio.run(wrapped(None, ["kb"], ["q"], None, 5))  # no request: unchanged
    assert calls == [("hybrid", 20, 5, ["q"]), ("original", 20), ("original", 5)]


def test_model_knowledge_is_retrieved_up_front_in_native_mode():
    model = {"info": {"meta": {"knowledge": [{"id": "kb-1", "name": "Personalrecht", "type": "collection"}]}}}
    form_data, metadata = {}, {"params": {"function_calling": "native"}, "files": None}
    assert rc.add_knowledge_files(form_data, metadata, model) == 1
    assert metadata["files"] == form_data["files"] == [{"id": "kb-1", "name": "Personalrecht", "type": "collection"}]
    assert rc.add_knowledge_files(form_data, metadata, model) == 0  # once
    # a knowledge base the user attached in the chat as well stays single
    chat = [{"id": "kb-1", "type": "collection", "name": "Personalrecht"}]
    assert rc.add_knowledge_files({"files": list(chat)}, {"params": {}, "files": list(chat)}, model) == 0
    # legacy mode does it itself; models without knowledge are left alone
    assert rc.add_knowledge_files({}, {"params": {"function_calling": "legacy"}}, model) == 0
    assert rc.add_knowledge_files({}, {"params": {}}, {"info": {"meta": {}}}) == 0
    legacy_kb = {"info": {"meta": {"knowledge": [{"collection_name": "c", "name": "Alt"}]}}}
    form_data, metadata = {}, {"params": {}}
    rc.add_knowledge_files(form_data, metadata, legacy_kb)
    assert metadata["files"] == [{"id": "c", "name": "Alt", "legacy": True}]


def test_process_chat_payload_wrapper_adds_before_the_original_runs():
    seen = []

    async def original(request, form_data, user, metadata, model):
        seen.append(list(metadata.get("files") or []))
        return form_data, metadata, [], False

    model = {"info": {"meta": {"knowledge": [{"id": "kb-1", "type": "collection"}]}}}
    asyncio.run(rc.wrap_process_chat_payload(original)(None, {}, None, {"params": {}}, model))
    assert seen == [[{"id": "kb-1", "type": "collection"}]]


def test_large_result_note_only_for_incomplete_lists():
    content = rc.wrap_tool_result_content(lambda r: r)
    big = json.dumps({"total": 769, "returned": 68, "offset": 0, "next_offset": 68, "items": []})
    assert "769 Treffer" in content(big) and "delegate_task" in content(big) and content(big).startswith(big)
    done = json.dumps({"total": 769, "returned": 68, "offset": 700, "next_offset": None, "items": []})
    small = json.dumps({"total": 12, "returned": 5, "next_offset": 5})
    for text in (done, small, '{"items": []}', "plain", '[{"total": 900}]'):
        assert content(text) == text


def test_wrappers_pass_new_upstream_parameters_through():
    """Upstream adds parameters between releases; the wrappers must not fail the call (AGENTS.md)."""
    seen = []

    async def files_handler(request, body, extra_params, user, new_flag=None):
        seen.append(("files", new_flag))
        return body, {"sources": []}

    async def execute(form_data, metadata, event_caller, tool_call, history=None):
        seen.append(("execute", history))
        if history is not None:
            history.append(tool_call)
        return {}, json.dumps([{"content": CHUNK_B, "source": "a.md", "file_id": "f"}]), None, "builtin"

    def citation(tool_name, tool_params, tool_result, tool_id="", new_arg=None):
        seen.append(("citation", new_arg))
        return [file_source("a.md", "f", [(CHUNK_A, {}), (CHUNK_B, {})], kind="file")]

    def context(sources, source_ids=None, include_content=True, new_arg=None):
        seen.append(("context", new_arg))
        return "<t/>"

    async def payload(request, form_data, user, metadata, model, new_arg=None):
        seen.append(("payload", new_arg))
        return form_data

    asyncio.run(rc.wrap_files_handler(files_handler)(None, {}, {}, None, new_flag=1))
    history: list = []
    call = {"name": "query_chat_files", "call_id": "call_1", "arguments": "{}"}
    wrapped_execute = rc.wrap_execute_tool_call(execute)
    out = asyncio.run(wrapped_execute({}, {}, None, call, history))
    assert seen[-1][1] is history and history == [call]
    assert json.loads(out[1])[0]["citation"] == "a.md · § 31"
    asyncio.run(wrapped_execute({}, {}, None, call, history=history))
    assert seen[-1][1] is history and len(history) == 2
    assert len(rc.wrap_citation_source(citation)("query_knowledge_files", {}, "[]", "", new_arg=3)) == 2
    sub = rc.for_parent(rc.split_passages([file_source("a.md", "f", [(CHUNK_A, {})])]))
    assert rc.wrap_source_context(context)(sub, {}, include_content=False, new_arg=4) == "<t/>"
    asyncio.run(rc.wrap_process_chat_payload(payload)(None, {}, None, {"params": {}}, {}, new_arg=5))
    assert [(k, v) for k, v in seen if k != "execute"] == [
        ("files", 1),
        ("citation", 3),
        ("context", 4),
        ("payload", 5),
    ]


def test_files_handler_returns_an_unexpected_result_unchanged():
    async def three(request, body, extra_params, user):
        return body, {"sources": []}, "new"

    async def flags_not_a_dict(request, body, extra_params, user):
        return body, None

    assert asyncio.run(rc.wrap_files_handler(three)(None, {}, {}, None)) == ({}, {"sources": []}, "new")
    assert asyncio.run(rc.wrap_files_handler(flags_not_a_dict)(None, {}, {}, None)) == ({}, None)


def test_execute_tool_call_returns_an_unexpected_result_unchanged():
    async def three(form_data, metadata, event_caller, tool_call):
        return {}, "[]", None

    hook = rc.wrap_execute_tool_call(three)
    assert asyncio.run(
        hook({}, {}, None, {"name": "query_knowledge_files", "call_id": "call_1", "arguments": "{}"})
    ) == ({}, "[]", None)


def test_mcp_and_rag_citations_installed_together_in_the_table_order(monkeypatch):
    """sitecustomize registers mcp_citations before rag_citations on open_webui.utils.middleware (Hook.after)."""
    import mcp_citations
    from tests.image.test_mcp_citations import fake_middleware, upstream_get_source_context

    monkeypatch.setenv("DCC_MCP_CITATION_SERVERS", "grossrat")
    middleware, calls = fake_middleware()

    async def passthrough(*args, **kwargs):
        return args

    middleware.chat_completion_files_handler = passthrough  # ty: ignore[unresolved-attribute]
    middleware.execute_tool_call = passthrough  # ty: ignore[unresolved-attribute]
    mcp_citations.install_mcp_citations_hook(middleware)
    rc.install_rag_citations_hook(middleware)

    names = middleware.CITATION_TOOL_NAMES
    assert "grossrat_get_geschaeft" in names and "delegate_task" in names and "query_knowledge_files" in names
    cite = middleware.get_citation_source_from_tool_result
    geschaeft = json.dumps({"signatur_ges": "23.5544", "titel_ges": "Motion", "geschaeftsart": "Motion"})
    mcp = cite(tool_name="grossrat_get_geschaeft", tool_params={}, tool_result=geschaeft)
    assert mcp[0]["metadata"][0]["source"] == "https://grosserrat.bs.ch/?gnr=23.5544"
    sub = cite(
        tool_name="delegate_task", tool_params={}, tool_result=rc.with_sources("Text", rc.for_parent(SUBAGENT_SOURCES))
    )
    assert [s["source"]["name"] for s in sub] == ["SG_165.100.md · § 2", "SG_162.100.md · § 37"]
    assert cite(tool_name="fetch_url", tool_params={}, tool_result="x") == [{"source": {"name": "fetch_url"}}]
    assert calls == ["fetch_url"]

    lines = middleware.get_source_context([*mcp, *sub], {}, include_content=False).strip().split("\n")
    assert lines[0].startswith('<source id="1" name="GR 23.5544') and not lines[0].endswith("></source>")
    assert lines[1].startswith('<source id="2"') and "Taggeld" in lines[1]  # the sub-agent's source has a body
    assert middleware.get_source_context(mcp, {}) == upstream_get_source_context(mcp, {})

    # Both CITATION_TOOL_NAMES wrappers compose via ExtraToolNames, so the reverse install order also preserves both.
    reverse, _ = fake_middleware()
    reverse.chat_completion_files_handler = passthrough  # ty: ignore[unresolved-attribute]
    reverse.execute_tool_call = passthrough  # ty: ignore[unresolved-attribute]
    rc.install_rag_citations_hook(reverse)
    mcp_citations.install_mcp_citations_hook(reverse)
    assert "delegate_task" in reverse.CITATION_TOOL_NAMES and "grossrat_get_geschaeft" in reverse.CITATION_TOOL_NAMES


def test_delegate_relabels_the_partial_output_of_a_failed_sub_agent():
    """Open WebUI 0.12.5 returns "Error: <reason>\\nPartial output:\\n<text>" when a sub-agent fails after writing."""
    chats = _subagent_chats()

    async def failing(task, context, *, parent_chat_id, metadata, **kwargs):
        await chats.insert_new_chat("x")
        return "Error: model timed out [1].\nPartial output:\nTaggeld 730 Tage [1]."

    text = asyncio.run(
        rc.wrap_delegate(failing, chats, is_saved_chat_id)("a", "", parent_chat_id="temporary:s1", metadata={})
    )
    # the error line is left alone, the sub-agent's text gets the label and its sources travel with the result
    assert text == "Error: model timed out [1].\nPartial output:\nTaggeld 730 Tage [SG_165.100.md · § 2]."
    assert [s["source"]["name"] for s in rc.sources_of(text)] == ["SG_165.100.md · § 2", "SG_162.100.md · § 37"]


GREP_RESULT = (
    "2 matching line(s) for 'weiterbildung'.\n"
    "## 'reglement.docx' (id doc-1): 2 matching line(s). Read on with read_docx(file_name='reglement.docx', "
    "start_line=<line>).\n"
    "L299- [299] Allgemeines\n"
    "L300: [300] Der Kanton zahlt höchstens CHF 6'400 an eine Weiterbildung.\n"
    "--\n"
    "L410: [410] Weiterbildung im Ausland braucht eine Bewilligung.\n"
    "## 'gebuehren.pdf' (id pdf-1): no match"
)


def upstream_citation_source(tool_name, tool_params, tool_result, tool_id=""):
    return []  # upstream knows none of the files tool's functions


def test_the_files_tool_readers_are_cited_with_one_source_per_hit():
    names = rc.WithSubagents(("fetch_url",))
    assert all(name in names for name in ("grep_files", "read_file", "read_docx", "read_pptx", "read_xlsx"))
    hook = rc.wrap_citation_source(upstream_citation_source)
    sources = hook("grep_files", {"pattern": "weiterbildung"}, GREP_RESULT)
    assert [s["document"] for s in sources] == [
        ["[300] Der Kanton zahlt höchstens CHF 6'400 an eine Weiterbildung."],
        ["[410] Weiterbildung im Ausland braucht eine Bewilligung."],
    ]
    meta = [s["metadata"][0] for s in sources]
    assert all(m["file_id"] == "doc-1" and m[rc.MARKER] for m in meta)
    assert len({m["source"] for m in meta}) == 2  # two numbers, one per passage
    assert all(m["name"].startswith("reglement.docx · ") for m in meta)


def test_a_read_page_is_one_source_and_errors_or_counts_give_none():
    hook = rc.wrap_citation_source(upstream_citation_source)
    page = (
        "Text of 'reglement.docx' (id doc-1), version abc (pass file_name and this version to edit_docx).\n"
        "[n] is the paragraph number.\n\n[1] (Title) Reglement\n[2] Die Probezeit dauert vier Monate.\n\n"
        "[Lines 1-2 of 9. This is not the whole file: read_docx(file_name='reglement.docx', start_line=3) reads on.]"
    )
    (source,) = hook("read_docx", {}, page)
    assert source["document"] == ["[1] (Title) Reglement\n[2] Die Probezeit dauert vier Monate."]
    pdf = "Text of 'tarife.pdf' (id pdf-1), as Open WebUI extracted it:\n\n1: Tarife\n2: CHF 165 pro Stunde"
    assert hook("read_file", {}, pdf)[0]["metadata"][0]["file_id"] == "pdf-1"
    counted = "3 matching line(s) for 'x'.\n## 'liste.xlsx' (id x1): 3 matching line(s)"
    assert hook("grep_files", {"count_only": True}, counted) == []
    assert hook("read_file", {}, "No file named 'x.pdf' in this chat. Files: none.") == []
    assert hook("grep_files", {}, "0 matching line(s) for 'x'.\n## 'a.pdf' (id a): no match") == []


def test_a_file_name_with_an_apostrophe_is_still_cited():
    hook = rc.wrap_citation_source(upstream_citation_source)
    name = repr("Budget 1'000.xlsx")  # the tool prints repr(name): double quotes here
    grep = f"1 matching line(s) for 'x'.\n## {name} (id x1): 1 matching line(s). Read on with read_xlsx(...).\nL3: A3: 1000"
    (source,) = hook("grep_files", {}, grep)
    assert source["metadata"][0]["file_id"] == "x1"
    page = f"Cells of {name} (id x1), version v (pass file_name and this version to edit_xlsx).\nnote\n\nA1: 5"
    assert hook("read_xlsx", {}, page)[0]["document"] == ["A1: 5"]


def test_file_reads_get_source_tags_and_one_line_not_the_rag_template():
    events = []

    async def emit(event):
        events.append(event)

    async def upstream_with_citations(name, params, result, tool, model, source_ids, user_message, event_emitter):
        return f"{result}\n\n### Task: the whole RAG template"

    middleware = types.SimpleNamespace(
        tool_result_content=lambda result: result,
        get_citation_source_from_tool_result=rc.wrap_citation_source(upstream_citation_source),
        get_source_context=lambda sources, ids, include_content=True: "\n".join(
            f'<source id="{i}" name="{s["metadata"][0]["name"]}"></source>' for i, s in enumerate(sources, 1)
        ),
    )
    wrapped = rc.wrap_tool_result_with_citations(upstream_with_citations, middleware)
    model = {"info": {"meta": {"capabilities": {"citations": True}}}}
    out = asyncio.run(wrapped("grep_files", {}, GREP_RESULT, {"tool_id": "files_tool"}, model, {}, "q", emit))
    assert "RAG template" not in out
    assert '<source id="1" name="reglement.docx · ' in out and out.endswith(rc.FILE_CITATION_NOTE)
    assert [e["type"] for e in events] == ["source", "source"]
    # other tools keep upstream's behaviour; no sources means the plain result
    assert "RAG template" in asyncio.run(wrapped("fetch_url", {}, "page", None, model, {}, "q", emit))
    nothing = "0 matching line(s) for 'x'.\n## 'a.pdf' (id a): no match"
    assert asyncio.run(wrapped("grep_files", {}, nothing, None, model, {}, "q", emit)) == nothing
    off = {"info": {"meta": {"capabilities": {"citations": False}}}}
    assert asyncio.run(wrapped("grep_files", {}, GREP_RESULT, None, off, {}, "q", emit)) == GREP_RESULT


def test_a_delegate_result_reaches_the_parent_with_the_parents_numbers():
    """Open WebUI 0.13.1+ appends the sources to each tool result (tool_result_with_citations) instead of listing
    them before the question. With the sub-agent's markers as [<label>] and the RAG template after the text, Gemma
    wrote "Quelle: SG_162.200.md, § 31" and no [n] (0.13.3 e2e: 5 of 48 facts cited). The markers become the
    numbers the parent's tags give the same sources, in the parent's numbering (here after an earlier source)."""
    chats = _subagent_chats()

    async def delegate(task, context, *, parent_chat_id, metadata, **kwargs):
        await chats.insert_new_chat("x")
        return "Error: cut off [2].\nPartial output:\nSperrfrist 365 Tage [2]. Taggeld [1, 2]. Falsch [9]."

    result = asyncio.run(
        rc.wrap_delegate(delegate, chats, is_saved_chat_id)("a", "", parent_chat_id="temporary:s1", metadata={})
    )

    def source_context(sources, ids, include_content=True):
        tags = []
        for source in sources:
            key = source["metadata"][0]["source"]
            ids.setdefault(key, len(ids) + 1)
            tags.append(f'<source id="{ids[key]}" name="{source["metadata"][0]["name"]}">…</source>')
        return "\n".join(tags)

    async def upstream_with_citations(name, params, result, tool, model, source_ids, user_message, event_emitter):
        return f"{result}\n\n### Task: the whole RAG template"

    events = []

    async def emit(event):
        events.append(event)

    middleware = types.SimpleNamespace(
        tool_result_content=str,
        get_citation_source_from_tool_result=rc.wrap_citation_source(upstream_citation_source),
        get_source_context=source_context,
    )
    wrapped = rc.wrap_tool_result_with_citations(upstream_with_citations, middleware)
    model = {"info": {"meta": {"capabilities": {"citations": True}}}}
    ids = {"web#1": 1}  # an earlier tool result of the parent has number 1
    out = asyncio.run(wrapped("delegate_task", {}, result, None, model, ids, "q", emit))
    text, _, rest = out.partition("\n\n<sources>\n")
    assert text == "Error: cut off [2].\nPartial output:\nSperrfrist 365 Tage [3]. Taggeld [2, 3]. Falsch [9]."
    assert (
        '<source id="2" name="SG_165.100.md · § 2">' in rest and '<source id="3" name="SG_162.100.md · § 37">' in rest
    )
    assert "RAG template" not in out and out.endswith(rc.SUBAGENT_CITATION_NOTE)
    assert len(events) == 2
    # a plain string (sources lost on the way) stays as upstream makes it
    plain = asyncio.run(wrapped("delegate_task", {}, "Text [1].", None, model, {}, "q", emit))
    assert plain == "Text [1].\n\n### Task: the whole RAG template"
