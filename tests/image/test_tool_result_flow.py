"""Our citation hooks on the tool-result flow of Open WebUI v0.13.1+ (utils/middleware.py).

Since 0.13.1 the context of a tool call is built per result, in ``tool_result_with_citations``: it extracts the sources,
numbers them with one shared ``source_ids``, and appends the RAG template with the ``<source>`` tags to the tool message
(before, the loop collected the sources of all calls and added one context after them). ``execute_tool_call`` gained
``history=None``. The function below is copied from v0.13.5 and runs with the hooks installed in its module namespace, as
Open WebUI looks the names up at call time. Without a hook the check on its effect fails (see the asserts' messages).
"""

import asyncio
import json
import types

import mcp_citations
import rag_citations as rc
from tests.image.test_mcp_citations import fake_middleware

# utils/middleware.py of v0.13.5, tool_result_with_citations (verbatim).
TOOL_RESULT_WITH_CITATIONS = """
async def tool_result_with_citations(name, params, result, tool, model, source_ids, user_message, event_emitter) -> str:
    content = tool_result_content(result)
    capabilities = model.get('info', {}).get('meta', {}).get('capabilities') or {}
    if not capabilities.get('citations', True) or name not in CITATION_TOOL_NAMES or not result:
        return content
    try:
        sources = get_citation_source_from_tool_result(name, params, result, (tool or {}).get('tool_id', ''))
    except Exception as e:
        log.exception(f'Error extracting citation source: {e}')
        return content
    if sources:
        # Number the sources before they are emitted, so the saved message keeps the numbers.
        context = get_source_context(sources, source_ids, include_content=False).strip()
        if event_emitter:
            for source in sources:
                await event_emitter({'type': 'source', 'data': source})
        if context:
            citation_context = await rag_template(await Config.get('rag.template'), context, user_message or '')
            # Save markers with this result so later requests replay the same prefix.
            content = f'{content}\\n\\n{citation_context}'
    return content
"""

CHUNK_A = (
    "#### § 24\n1 Mitarbeitende, die Nachtarbeit leisten, erhalten eine Nachtarbeitszulage von Fr. 9.20 pro Stunde."
)
CHUNK_B = "#### § 31\n1 Wird Pikett geleistet, betragen die Vergütungen Fr. 3.80 pro Stunde."
KNOWLEDGE_RESULT = json.dumps([
    {"content": CHUNK_A, "source": "SG_162.200.md", "file_id": "f1"},
    {"content": CHUNK_B, "source": "SG_162.200.md", "file_id": "f1"},
])


class FakeConfig:
    @staticmethod
    async def get(key):
        return "TEMPLATE"


async def rag_template(template, context, query):
    return f"<context>\n{context}\n</context>\n{query}"


def upstream_knowledge_source(tool_name, tool_params, tool_result, tool_id=""):
    """What upstream's get_citation_source_from_tool_result makes of query_knowledge_files: one source per file."""
    if tool_name not in ("query_knowledge_files", "query_chat_files"):
        return [{"source": {"name": tool_name}}]
    chunks = json.loads(tool_result)
    return [
        {
            "source": {"id": "f1", "name": "SG_162.200.md", "type": "file"},
            "document": [c["content"] for c in chunks],
            "metadata": [{"source": "SG_162.200.md", "name": "SG_162.200.md", "file_id": c["file_id"]} for c in chunks],
        }
    ]


def middleware_with_hooks(monkeypatch, calls_to_execute):
    monkeypatch.setenv("DCC_MCP_CITATION_SERVERS", "grossrat")
    middleware, _ = fake_middleware()
    base_source = middleware.get_citation_source_from_tool_result

    def source(tool_name, tool_params, tool_result, tool_id=""):
        if tool_name in ("query_knowledge_files", "query_chat_files"):
            return upstream_knowledge_source(tool_name, tool_params, tool_result, tool_id)
        return base_source(tool_name, tool_params, tool_result, tool_id)

    middleware.get_citation_source_from_tool_result = source

    async def files_handler(request, body, extra_params, user):
        return body, {"sources": []}

    # execute_tool_call of v0.13.3: the saved function_call item, history as a fifth parameter
    async def execute_tool_call(form_data, metadata, event_caller, tool_call, history=None):
        calls_to_execute.append((tool_call, history))
        if history is not None:
            history.append(tool_call)
        return {}, KNOWLEDGE_RESULT, None, "builtin"

    async def process_chat_payload(request, form_data, user, metadata, model):
        return form_data

    middleware.chat_completion_files_handler = files_handler
    middleware.process_chat_payload = process_chat_payload
    middleware.execute_tool_call = execute_tool_call
    middleware.tool_result_content = lambda result: result if isinstance(result, str) else json.dumps(result)
    middleware.Config = FakeConfig
    middleware.rag_template = rag_template
    middleware.log = types.SimpleNamespace(exception=lambda *a, **k: None)
    exec(TOOL_RESULT_WITH_CITATIONS, middleware.__dict__)  # noqa: S102 - upstream's function in its module namespace
    mcp_citations.install_mcp_citations_hook(middleware)
    rc.install_rag_citations_hook(middleware)
    return middleware


def run_tool_result(middleware, name, result, source_ids, emitted):
    async def emit(event):
        emitted.append(event["data"])

    return asyncio.run(
        middleware.tool_result_with_citations(name, {}, result, {}, {}, source_ids, "Wie hoch ist die Zulage?", emit)
    )


def test_execute_tool_call_hands_history_to_upstream_and_still_labels(monkeypatch):
    """0.13.1 passes ``history`` (loop detection) as 5th positional or keyword; the wrapper must not drop or copy it."""
    seen = []
    middleware = middleware_with_hooks(monkeypatch, seen)
    history: list = []
    call = {"name": "query_knowledge_files", "call_id": "call_1", "arguments": "{}"}
    out = asyncio.run(middleware.execute_tool_call({}, {}, None, call, history))
    assert seen[-1][1] is history and history == [call], "history must reach upstream as the same list"
    assert json.loads(out[1])[0]["citation"] == "SG_162.200.md · § 24"
    out = asyncio.run(middleware.execute_tool_call({}, {}, None, call, history=history))
    assert seen[-1][1] is history and len(history) == 2
    assert json.loads(out[1])[1]["citation"] == "SG_162.200.md · § 31"
    asyncio.run(middleware.execute_tool_call({}, {}, None, call))  # no history: loop detection off (resume, subagents)
    assert seen[-1][1] is None


def test_knowledge_tool_result_gets_one_numbered_empty_tag_per_chunk_and_a_label(monkeypatch):
    middleware = middleware_with_hooks(monkeypatch, [])
    call = {"name": "query_knowledge_files", "call_id": "c", "arguments": "{}"}
    _, labelled, *_ = asyncio.run(middleware.execute_tool_call({}, {}, None, call, []))
    source_ids, emitted = {}, []
    content = run_tool_result(middleware, "query_knowledge_files", labelled, source_ids, emitted)
    # one source per passage (upstream: one per file), keyed by file#chunk
    assert len(emitted) == 2 and len(source_ids) == 2, "rag_citations did not split the sources into passages"
    tags = [line for line in content.splitlines() if line.startswith("<source")]
    assert tags == [
        '<source id="1" name="SG_162.200.md · § 24" resource-type="file" resource-id="f1"></source>',
        '<source id="2" name="SG_162.200.md · § 31" resource-type="file" resource-id="f1"></source>',
    ]
    # the tool message carries the label next to each chunk, and the tag name is that label
    assert content.startswith(labelled) and '"citation": "SG_162.200.md · § 24"' in content


def test_mcp_tool_result_tag_carries_an_excerpt_and_numbers_continue(monkeypatch):
    middleware = middleware_with_hooks(monkeypatch, [])
    source_ids, emitted = {}, []
    run_tool_result(middleware, "query_knowledge_files", KNOWLEDGE_RESULT, source_ids, emitted)
    geschaeft = json.dumps({
        "signatur_ges": "23.5544",
        "titel_ges": "Motion Stadtklima",
        "geschaeftsart": "Motion",
        "datum": "2023-11-01",
    })
    content = run_tool_result(middleware, "grossrat_get_geschaeft", geschaeft, source_ids, emitted)
    tag = next(line for line in content.splitlines() if line.startswith("<source"))
    assert tag.startswith('<source id="3" name="GR 23.5544'), "numbering must continue over the shared source_ids"
    assert not tag.endswith("></source>"), "mcp_citations must put an excerpt into the tag (upstream: empty)"
    assert emitted[-1]["metadata"][0]["source"] == "https://grosserrat.bs.ch/?gnr=23.5544"


def test_subagent_result_hands_its_sources_to_the_parent_tags(monkeypatch):
    middleware = middleware_with_hooks(monkeypatch, [])
    sources = [
        {
            "source": {"id": "f3", "name": "SG_165.100.md · § 2", "type": "file"},
            "document": ["Taggeld in der Höhe von 80% des Lohnes"],
            "metadata": [{"source": "f3#0", "name": "SG_165.100.md · § 2", "file_id": "f3", rc.MARKER: True}],
        }
    ]
    text = rc.with_sources("Taggeld 80% [SG_165.100.md · § 2]", rc.for_parent(sources))
    emitted: list = []
    content = run_tool_result(middleware, "delegate_task", text, {}, emitted)
    assert [e["source"]["name"] for e in emitted] == ["SG_165.100.md · § 2"]
    assert "Taggeld in der Höhe" in content, "the sub-agent's tag needs its excerpt: delegate_task is a citation tool"
