"""Tests for the MCP citation hook (mcp_citations.py).

The fixtures in tests/data/mcp_citations/ are real JSON-RPC responses of the four MCP servers (captured 2026-10-19).
``owui_tool_result`` turns them into the string Open WebUI v0.12.4 hands to ``get_citation_source_from_tool_result``:
``MCPClient.call_tool`` (utils/mcp/client.py, ``mcp_call_tool`` below) appends structuredContent as an extra text block
when it differs from the text, and ``process_tool_result`` (utils/middleware.py) parses JSON text blocks and dumps the result again.
"""

import json
import types
from pathlib import Path

import pytest

import mcp_citations as hook

DATA = Path(__file__).parents[1] / "data" / "mcp_citations"


def mcp_call_tool(result: dict) -> list[dict]:
    """MCPClient.call_tool of v0.12.4 (utils/mcp/client.py), after the result is dumped by alias."""
    content = list(result["content"])
    structured = result.get("structuredContent")
    if structured is None:
        return content
    structured_json = json.dumps(structured, sort_keys=True)
    texts = [block["text"] for block in content if block["type"] == "text"]
    text_jsons = []
    for text in texts:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = text
        text_json = json.dumps(parsed, sort_keys=True)
        if text_json == structured_json:
            return content
        text_jsons.append(text_json)
    values = structured.get("result")
    # The standalone fastmcp package sends the whole list as one text block (new in 0.12.4).
    if structured.keys() == {"result"} and text_jsons == [json.dumps(values, sort_keys=True)]:
        return content
    values = values if isinstance(values, list) else [values]
    if (
        structured.keys() == {"result"}
        and texts
        and len(texts) == len(values)
        and all(
            t == v or tj == json.dumps(v, sort_keys=True) for t, tj, v in zip(texts, text_jsons, values, strict=True)
        )
    ):
        return content
    return [*content, {"type": "text", "text": structured_json}]


def owui_tool_result(rpc: dict) -> str:
    content = mcp_call_tool(rpc["result"])
    response = []
    for block in content:
        if block["type"] == "text":
            try:
                response.append(json.loads(block["text"]))
            except json.JSONDecodeError:
                response.append(block["text"])
    value = response[0] if len(response) == 1 else {"results": response}
    return value if isinstance(value, str) else json.dumps(value, indent=2, ensure_ascii=False)


def sources(fixture: str, server: str) -> list[dict]:
    return hook.sources_from_result(owui_tool_result(json.loads((DATA / f"{fixture}.json").read_text())), server)


def names_and_urls(result: list[dict]) -> list[tuple[str, str]]:
    return [(s["metadata"][0]["name"], s["metadata"][0]["source"]) for s in result]


# --- one source per result item, with the public URL and a label the model can match -------------------------------


def test_grossrat_find_geschaefte_builds_the_geschaeft_url_from_the_number():
    result = sources("grossrat_find_geschaefte", "grossrat")
    assert len(result) == 5
    assert ("GR 23.5544 · Motion Tobias Christ und Konsorten betreffend ein gesundes Stadtklima",
            "https://grosserrat.bs.ch/?gnr=23.5544") in names_and_urls(result)  # fmt: skip
    assert all(url.startswith("https://grosserrat.bs.ch/?gnr=") for _, url in names_and_urls(result))


def test_grossrat_get_geschaeft_is_one_source_with_the_same_url_as_the_list_item():
    (only,) = sources("grossrat_get_geschaeft", "grossrat")
    listed = {url: name for name, url in names_and_urls(sources("grossrat_find_geschaefte", "grossrat"))}
    assert only["metadata"][0]["source"] == "https://grosserrat.bs.ch/?gnr=23.5544"
    assert only["metadata"][0]["name"] == listed["https://grosserrat.bs.ch/?gnr=23.5544"]


def test_grossrat_search_documents_cites_the_page_of_the_document():
    result = sources("grossrat_search_documents", "grossrat")
    name, url = names_and_urls(result)[0]
    assert (
        name
        == "GR 19.5364.01 Text Interpellation · Interpellation Nr. 83 Barbara Wegmann betreffend Gesundheitszustand der Stadtbäume"
    )
    assert url == "https://grosserrat.bs.ch/?dnr=19.5364.01#page=1&search=%22Stadtb%C3%A4ume%22"
    assert "Leitbilds Strassenbäume" in result[0]["document"][0]  # the snippet is the citation preview
    assert result[0]["metadata"][0]["date"] == "2019-08-12"


def test_grossrat_get_document():
    assert names_and_urls(sources("grossrat_get_document", "grossrat")) == [
        ("GR 23.5544.02 Stellungnahme des RR", "https://grosserrat.bs.ch/?dnr=23.5544.02")
    ]


WEBER = ("GR · Weber, Eric", "https://grosserrat.bs.ch/mitglieder/15003908")


def test_grossrat_list_members_one_source_per_member():
    result = names_and_urls(sources("grossrat_list_members", "grossrat"))
    assert len(result) == 100
    assert result[0] == ("GR · Albietz, Daniel", "https://grosserrat.bs.ch/mitglieder/15004028")
    assert WEBER in result


def test_grossrat_search_entities_reads_the_entities_of_each_query():
    result = names_and_urls(sources("grossrat_search_entities", "grossrat"))
    assert result[0] == WEBER
    assert ("GR Vollprotokoll 2013-03-13", result[1][1]) == result[1]


def test_grossrat_explore_entity_cites_the_entity_first_then_its_edges():
    result = names_and_urls(sources("grossrat_explore_entity", "grossrat"))
    assert result[0] == WEBER
    assert len(result) > 5
    assert any(name.startswith("data.bs.ch 100307") for name, _url in result)


def test_grossrat_connect_entities_cites_every_step_of_the_path():
    result = names_and_urls(sources("grossrat_connect_entities", "grossrat"))
    assert [name for name, _url in result] == ["GR · Weber, Eric", "data.bs.ch 100307 · Ratsmitgliedschaften"]


def test_nested_items_need_a_citation_label():
    # Without the server's own label a nested URL is not taken for a citable item.
    nested = {"path": [{"name": "x", "url": "https://example.org/x"}]}
    assert hook.sources_from_result(json.dumps(nested), "grossrat") == []


def test_data_bs_records_with_a_url_column_still_cite_the_dataset():
    # 100307 has a `url` per row (the member page) but no label for it: the dataset stays the source.
    assert names_and_urls(sources("data_bs_get_records_url_column", "data-bs")) == [
        ("data.bs.ch · Grosser Rat: Ratsmitgliedschaften", "https://data.bs.ch/explore/dataset/100307/")
    ]


def test_statistik_get_table_cites_the_download():
    assert names_and_urls(sources("statistik_get_table", "statistik")) == [
        (
            "statistik.bs.ch · Hochbauten im Kanton Basel-Stadt nach Erstellungsjahr und Bauhöhe",
            "https://statistik.bs.ch/files/webtabellen/t09-1-01.xlsx",
        )
    ]


def test_opencaselaw_get_legislation_markdown_is_one_source_like_the_search_hit():
    assert names_and_urls(sources("opencaselaw_get_legislation", "opencaselaw")) == [
        ("BS 111.100 · Verfassung des Kantons Basel-Stadt", "https://www.gesetzessammlung.bs.ch/data/111.100/de")
    ]


def test_opencaselaw_erwaegung_is_labelled_with_its_citation():
    erwaegung = {
        "decision_id": "bge_142 III 442",
        "e_number": "3.1",
        "court": "bge",
        "_citation_format": "BGE 142 III 442, E. 3.1",
        "canonical_url": "https://mcp.opencaselaw.ch/entscheid/bge_142%20III%20442#e-3-1",
        "text": "Das Gesetz muss in erster Linie aus sich selbst heraus ausgelegt werden.",
    }
    (only,) = hook.sources_from_result(json.dumps(erwaegung), "opencaselaw")
    assert only["metadata"][0]["name"] == "BGE 142 III 442, E. 3.1"
    assert only["metadata"][0]["source"] == "https://mcp.opencaselaw.ch/entscheid/bge_142%20III%20442"


def test_opencaselaw_search_decisions_uses_the_structured_block_not_the_markdown():
    result = sources("opencaselaw_search_decisions", "opencaselaw")
    assert len(result) == 5  # five decisions, not one per Markdown link of the text block
    assert names_and_urls(result)[0] == (
        "BS Appellationsgericht ZB.2019.6 vom 2019-09-24 · Anfechtung des Anfangsmietzinses",
        "https://mcp.opencaselaw.ch/entscheid/bs_appellationsgericht_AG.2019.700",
    )
    # BGE ids contain spaces: the URL is encoded like opencaselaw's own links.
    assert "https://mcp.opencaselaw.ch/entscheid/bge_125%20III%20231" in [url for _, url in names_and_urls(result)]


def test_opencaselaw_decision_has_one_url_for_search_hit_and_get_decision():
    (decision,) = sources("opencaselaw_get_decision", "opencaselaw")
    hit = sources("opencaselaw_search_decisions", "opencaselaw")[0]
    assert decision["metadata"][0]["source"] == hit["metadata"][0]["source"]


def test_opencaselaw_laws_are_labelled_by_article():
    assert names_and_urls(sources("opencaselaw_get_law", "opencaselaw")) == [
        ("Art. 271 OR", "https://www.fedlex.admin.ch/eli/cc/27/317_321_377/de#art_271")
    ]
    laws = names_and_urls(sources("opencaselaw_search_laws", "opencaselaw"))
    assert laws[0] == ("Art. 270a OR", "https://www.fedlex.admin.ch/eli/cc/27/317_321_377/de#art_270a")
    assert names_and_urls(sources("opencaselaw_search_legislation", "opencaselaw")) == [
        ("BS 861.500 · Gesetz über die Wohnraumförderung", "https://www.gesetzessammlung.bs.ch/data/861.500/de")
    ]


def test_opencaselaw_law_without_abbreviation_is_named_by_short_title():
    laws = dict(names_and_urls(sources("opencaselaw_search_laws_unnamed", "opencaselaw")))
    assert "Art. 9 ?" not in laws
    assert "Art. 9 Sterilisationsgesetz (SR 211.111.1)" in laws
    assert "Art. 270 OR" in laws


def test_opencaselaw_cantonal_articles_are_sources_without_a_link():
    result = sources("opencaselaw_search_laws_cantonal", "opencaselaw")
    assert len(result) == 10  # the cantonal hits have no source_url: before, only the 5 federal ones
    by_name = {s["metadata"][0]["name"]: s for s in result}
    cantonal = by_name["§ 43a AG 411.211"]
    assert cantonal["metadata"][0]["source"] == "opencaselaw:AG:411.211:43a"
    assert "url" not in cantonal["metadata"][0] and "url" not in cantonal["source"]  # no link, no dead LexFind page
    assert "Urlaub" in cantonal["document"][0]  # the article text is the preview
    assert by_name["Art. 329g OR"]["metadata"][0]["url"].startswith("https://www.fedlex.admin.ch/")
    assert not [name for name in by_name if "*" in name or "<" in name]


def test_opencaselaw_text_only_leading_cases_one_source_per_decision():
    result = names_and_urls(sources("opencaselaw_find_leading_cases", "opencaselaw"))
    names = [name for name, _ in result]
    assert names[:3] == ["4A_121/2023", "4A 183/2020", "BGE 142 III 442"]
    # Erwägung links ("📍 [E. 3.1.1](…?highlight=…#e-3-1-1)") are part of their decision, not sources of their own.
    assert not [n for n in names if n.startswith("E. ")]
    assert all("?" not in url and "#" not in url for _, url in result)
    # the same URL as a structured search hit for the same decision (one badge number)
    assert ("BGE 142 III 442", "https://mcp.opencaselaw.ch/entscheid/bge_142%20III%20442") in result


def test_data_bs_datasets_and_records():
    datasets = names_and_urls(sources("data_bs_get_datasets", "data-bs"))
    assert datasets[0] == ("data.bs · Leerstehende Wohnungen", "https://data.bs.ch/explore/dataset/100010/")
    assert len(datasets) == 5
    # get_records rows have no URL of their own: the dataset is the source.
    assert names_and_urls(sources("data_bs_get_records", "data-bs")) == [
        ("data.bs · Leerstehende Wohnungen", "https://data.bs.ch/explore/dataset/100010/")
    ]
    (dataset,) = sources("data_bs_get_dataset", "data-bs")
    assert "<p>" not in dataset["document"][0]  # HTML of the description is stripped


def test_data_bs_facets_read_generically():
    # Fixtures from DCC-BS/mcp-data-bs#9 against the live portal (2026-10-21): every value carries url and
    # citation_label, the server sorts by count. No data.bs rule in the hook: "values" is a generic item list.
    publishers = sources("data_bs_get_facets_publisher", "data-bs")
    first = publishers[0]["metadata"][0]
    assert (first["name"], first["source"]) == (
        "data.bs.ch · publisher: Statistisches Amt",
        "https://data.bs.ch/explore/?refine.publisher=Statistisches%20Amt",
    )
    assert "Anzahl: 94" in publishers[0]["document"][0]  # the count reaches the model as the source's text
    assert len(publishers) == 45
    # every facet at once: each facet links the catalog (one URL, so one source)
    (catalog,) = sources("data_bs_get_facets_all", "data-bs")
    assert catalog["metadata"][0]["source"] == "https://data.bs.ch/explore/"


def test_facet_values_without_url_give_no_source():
    # The shape before DCC-BS/mcp-data-bs#9 (and Statistikportal get_facets today): counts without a page.
    old = {"facet": "publisher", "total_values": 2, "values": [{"name": "A", "count": 3}, {"name": "B", "count": 1}]}
    assert hook.sources_from_result(json.dumps(old), "data-bs") == []


def test_data_bs_export_cites_the_dataset_page():
    assert names_and_urls(sources("data_bs_export_dataset_url", "data-bs")) == [
        ("data.bs · Leerstehende Wohnungen", "https://data.bs.ch/explore/dataset/100010/")
    ]


def test_alva_search_cites_the_bs_ch_pages():
    # Alva (BaselCityGPT, Liip): `links` items with url and a breadcrumb title; the label names the page itself.
    result = names_and_urls(sources("alva_search", "alva"))
    assert result[0] == (
        "bs.ch · Anwohnerparkkarte",
        "https://www.bs.ch/themen/mobilitaet/fahren-und-parkieren/parkkarten/anwohnerparkkarte",
    )
    assert len(result) == 3 and all(name.startswith("bs.ch · ") and " > " not in name for name, _ in result)
    assert "alva" in hook.configured_servers()


def test_statistik_indicators():
    result = names_and_urls(sources("statistik_search_indicators", "statistik"))
    assert result[0] == (
        "Statistik BS · Leerwohnungsquote, in Prozent, Basel-Stadt",
        "https://statistik.bs.ch/indikatorenportal/5813",
    )
    assert names_and_urls(sources("statistik_get_indicator_data", "statistik")) == [result[0]]


@pytest.mark.parametrize("fixture", sorted(p.stem for p in DATA.glob("*.json")))
def test_every_sample_gives_well_formed_sources(fixture):
    server = {"data": "data-bs"}.get(fixture.split("_")[0], fixture.split("_")[0])
    result = sources(fixture, server)
    assert result
    urls = [s["metadata"][0]["source"] for s in result]
    assert len(urls) == len(set(urls))
    for source in result:
        # One document per metadata entry: Open WebUI numbers sources per (document, metadata) pair.
        assert len(source["document"]) == len(source["metadata"]) == 1
        meta = source["metadata"][0]
        assert meta["source"].startswith(("https://", "opencaselaw:"))
        assert meta["external"] is True  # the citation list shows the label, not the URL
        assert meta["name"] == source["source"]["name"]
        assert 0 < len(meta["name"]) <= hook.MAX_LABEL_CHARS
        assert len(source["document"][0]) <= hook.MAX_LABEL_CHARS + 20 + hook.MAX_SNIPPET_CHARS


# --- other result shapes ---------------------------------------------------------------------------------------------


def test_citation_label_of_the_server_wins():
    # The convention for our servers (docs/mcp.md): url, title, date and citation_label per item.
    result = hook.sources_from_result(
        json.dumps({
            "items": [
                {"url": "https://x.bs.ch/a", "title": "Lang", "citation_label": "GR 1.2 · Kurz", "date": "2026-10-21"}
            ]
        }),
        "any-new-server",
    )
    assert names_and_urls(result) == [("GR 1.2 · Kurz", "https://x.bs.ch/a")]
    assert result[0]["metadata"][0]["date"] == "2026-10-21"


def test_text_only_result_falls_back_to_markdown_links():
    text = (
        "**1.** [ZB.2019.6](https://mcp.opencaselaw.ch/entscheid/bs_x) (2019-09-24)\n"
        "ℹ️ Connect directly: [OpenCaseLaw](https://mcp.opencaselaw.ch)"
    )
    assert names_and_urls(hook.sources_from_result(text, "opencaselaw")) == [
        ("ZB.2019.6", "https://mcp.opencaselaw.ch/entscheid/bs_x")
    ]


def test_result_without_urls_or_with_error_gives_no_source():
    assert hook.sources_from_result(json.dumps({"total": 0, "items": []}), "grossrat") == []
    assert hook.sources_from_result(json.dumps({"error": "index busy"}), "grossrat") == []
    assert hook.sources_from_result("plain text without links", "grossrat") == []


def test_many_items_are_capped():
    items = [{"signatur_ges": f"26.{i:04d}", "titel_ges": f"Anzug {i}"} for i in range(150)]
    assert len(hook.sources_from_result(json.dumps({"items": items}), "grossrat")) == hook.MAX_SOURCES_PER_CALL


# --- installation into Open WebUI's middleware -----------------------------------------------------------------------


def fake_middleware():
    calls = []

    def get_citation_source_from_tool_result(tool_name, tool_params, tool_result, tool_id=""):
        calls.append(tool_name)
        return [{"source": {"name": tool_name}}]

    module = types.ModuleType("open_webui.utils.middleware")
    module.CITATION_TOOL_NAMES = (
        "fetch_url",
        "view_file",
        "view_knowledge_file",
        "query_knowledge_files",
        "query_chat_files",
    )  # ty: ignore[unresolved-attribute]
    module.get_citation_source_from_tool_result = get_citation_source_from_tool_result  # ty: ignore[unresolved-attribute]
    module.get_source_context = upstream_get_source_context  # ty: ignore[unresolved-attribute]
    # what rag_citations needs for the reply to a background sub-agent's report (it raises without them)
    module.Chats = types.SimpleNamespace()  # ty: ignore[unresolved-attribute]
    module.is_saved_chat_id = lambda chat_id: True  # ty: ignore[unresolved-attribute]
    module.get_citation_ids = lambda source, source_ids: get_citation_ids(source, source_ids)  # ty: ignore[unresolved-attribute]

    async def process_chat_payload(request, form_data, user, metadata, model):
        return form_data, metadata, [], False

    module.process_chat_payload = process_chat_payload  # ty: ignore[unresolved-attribute]
    return module, calls


def get_citation_ids(source, source_ids):
    """utils/middleware.py get_citation_ids of v0.13.5 (verbatim): the chat's numbers, saved on the source."""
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


def upstream_get_source_context(sources, source_ids=None, include_content=True):
    """utils/middleware.py get_source_context of v0.13.5, without the ``filter_source_metadata`` attributes (the variable
    behind them, RAG_SOURCE_METADATA_KEYS, is unset for us). Since 0.13.5 the numbers are the chat's (``source_ids``
    carries them over turns) and are saved on each source as ``citation_ids``."""
    context_string = ""
    if source_ids is None:
        source_ids = {}
    for source in sources:
        citation_ids = get_citation_ids(source, source_ids)
        for doc, _meta, citation_id in zip(
            source.get("document", []), source.get("metadata", []), citation_ids, strict=False
        ):
            src_name = source.get("source", {}).get("name")
            src_type = source.get("source", {}).get("type")
            src_rid = source.get("source", {}).get("id") if src_type != "text" else None
            body = doc if include_content else ""
            context_string += (
                f'<source id="{citation_id}"'
                + (f' name="{src_name}"' if src_name else "")
                + (f' resource-type="{src_type}"' if src_type else "")
                + (f' resource-id="{src_rid}"' if src_rid else "")
                + f">{body}</source>\n"
            )
    return context_string


def test_install_extends_the_citation_tools(monkeypatch):
    monkeypatch.setenv("DCC_MCP_CITATION_SERVERS", "opencaselaw, grossrat")
    middleware, calls = fake_middleware()
    hook.install_mcp_citations_hook(middleware)

    names = middleware.CITATION_TOOL_NAMES
    assert "fetch_url" in names
    assert "grossrat_find_geschaefte" in names
    assert "opencaselaw_search_decisions" in names
    # Open WebUI shortens names over 64 characters to name[:55] + "_" + hash: the server prefix survives.
    assert "grossrat_a_tool_with_a_very_long_name_that_open_webui_s_1a2b3c4d" in names
    assert "data-bs_get_records" not in names  # not configured
    assert "grossratx_tool" not in names
    assert "web_search" not in names

    result = middleware.get_citation_source_from_tool_result(
        tool_name="grossrat_get_geschaeft",
        tool_params={},
        tool_result=owui_tool_result(json.loads((DATA / "grossrat_get_geschaeft.json").read_text())),
    )
    assert result[0]["metadata"][0]["source"] == "https://grosserrat.bs.ch/?gnr=23.5544"
    assert calls == []

    assert middleware.get_citation_source_from_tool_result(
        tool_name="fetch_url", tool_params={"url": "https://x"}, tool_result="x"
    ) == [{"source": {"name": "fetch_url"}}]
    assert calls == ["fetch_url"]


def test_install_survives_a_parser_error(monkeypatch):
    monkeypatch.setenv("DCC_MCP_CITATION_SERVERS", "grossrat")
    middleware, _ = fake_middleware()
    hook.install_mcp_citations_hook(middleware)
    wrapped = middleware.get_citation_source_from_tool_result

    def boom(*_args, **_kwargs):
        raise ValueError("bad")

    monkeypatch.setattr(hook, "sources_from_result", boom)
    # Never upstream's fallback (a badge named after the tool with the raw JSON): no source at all.
    assert wrapped(tool_name="grossrat_x", tool_params={}, tool_result="{}") == []


def test_install_without_servers_changes_nothing(monkeypatch):
    monkeypatch.setenv("DCC_MCP_CITATION_SERVERS", " ")
    middleware, _ = fake_middleware()
    before = middleware.get_citation_source_from_tool_result
    hook.install_mcp_citations_hook(middleware)
    assert middleware.get_citation_source_from_tool_result is before
    assert type(middleware.CITATION_TOOL_NAMES) is tuple


def test_install_does_nothing_when_upstream_renamed_one_of_the_internals(monkeypatch):
    middleware, _ = fake_middleware()
    del middleware.get_source_context
    before = middleware.get_citation_source_from_tool_result
    hook.install_mcp_citations_hook(middleware)
    assert middleware.get_citation_source_from_tool_result is before
    assert type(middleware.CITATION_TOOL_NAMES) is tuple


# --- the <source> tags the model reads -------------------------------------------------------------------------------


def test_mcp_tags_get_a_body_and_keep_the_shared_numbering(monkeypatch):
    monkeypatch.setenv("DCC_MCP_CITATION_SERVERS", "grossrat")
    middleware, _ = fake_middleware()
    hook.install_mcp_citations_hook(middleware)

    file_source = {
        "source": {"id": "f1", "name": "bericht.pdf", "type": "file"},
        "document": ["Volltext"],
        "metadata": [{"source": "bericht.pdf"}],
    }
    fetched = {
        "source": {"id": "https://x.ch", "name": "https://x.ch"},
        "document": ["Seite"],
        "metadata": [{"source": "https://x.ch"}],
    }
    geschaefte = sources("grossrat_find_geschaefte", "grossrat")[:2]
    dossier = sources("grossrat_get_geschaeft", "grossrat")  # same URL as one list item: same number

    ids: dict = {}
    files = middleware.get_source_context([file_source], ids)
    tools = middleware.get_source_context([fetched, *geschaefte, *dossier], ids, include_content=False)

    assert files == '<source id="1" name="bericht.pdf" resource-type="file" resource-id="f1">Volltext</source>\n'
    lines = tools.strip().split("\n")
    assert lines[0] == '<source id="2" name="https://x.ch" resource-id="https://x.ch"></source>'  # upstream: empty
    assert lines[1].startswith('<source id="3" name="GR 26.5308 · Schriftliche Anfrage Silvia Schweizer')
    assert lines[1].endswith(">2026-09-09 · Schriftliche Anfrage · In Bearbeitung · Schweizer, Silvia · FDP</source>")
    assert lines[2].startswith('<source id="4" name="GR 23.5544 · Motion Tobias Christ')
    assert lines[3].startswith('<source id="4" name="GR 23.5544 · Motion Tobias Christ')
    assert ids == {
        "bericht.pdf": 1,
        "https://x.ch": 2,
        "https://grosserrat.bs.ch/?gnr=26.5308": 3,
        "https://grosserrat.bs.ch/?gnr=23.5544": 4,
    }


def test_tag_bodies_are_short(monkeypatch):
    for fixture, server in (
        ("grossrat_get_document", "grossrat"),
        ("opencaselaw_search_decisions", "opencaselaw"),
        ("data_bs_get_dataset", "data-bs"),
    ):
        for source in sources(fixture, server):
            body = hook.context_body(source)
            assert 0 < len(body) <= hook.MAX_CONTEXT_CHARS
            assert source["metadata"][0]["name"] not in body  # the label is the tag's name already


def test_context_without_mcp_sources_is_upstreams(monkeypatch):
    monkeypatch.setenv("DCC_MCP_CITATION_SERVERS", "grossrat")
    middleware, _ = fake_middleware()
    hook.install_mcp_citations_hook(middleware)
    fetched = [{"source": {"id": "u", "name": "u"}, "document": ["d"], "metadata": [{"source": "u"}]}]
    for include in (True, False):
        assert middleware.get_source_context(fetched, {}, include_content=include) == upstream_get_source_context(
            fetched, {}, include_content=include
        )
