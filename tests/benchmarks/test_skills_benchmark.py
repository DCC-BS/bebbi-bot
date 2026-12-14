"""Unit tests for benchmarks/skills: fixtures, checks, mock scripts and the gateway helpers.

The end-to-end proof is the smoke run against a local Open WebUI (benchmarks/skills/README.md).
"""

import ast
import io
import json
import re
import zipfile

from benchmarks.skills import (
    checks as c,
    fixtures as fx,
)
from benchmarks.skills.client import asked_user, normalized_calls
from benchmarks.skills.gateway import Context, context_of, office_text, reply_chunks, with_system_suffix, without_tools
from benchmarks.skills.scenarios import SCENARIOS, mock_scripts


def test_long_skill_is_long_and_the_fact_is_past_the_preview():
    skill = fx.long_skill()
    body = skill["body"]
    assert len(body) > 40_000
    assert body.count(fx.RETENTION_CODE) == 1
    assert body.index(fx.RETENTION_CODE) > 30_000
    assert fx.RETENTION_CODE not in body[:5_000]
    assert fx.REGISTRY_CODE in body[:1_000]
    assert {f["path"] for f in skill["files"]} == {fx.TARIFF_PATH, "references/glossar.md"}
    assert fx.TARIFF_T4 in skill["files"][0]["content"]


def test_skill_payload_has_frontmatter_and_public_read_grant():
    payload = fx.skill_payload(fx.HAUSSTIL)
    assert payload["content"].startswith("---\nname: ")
    assert payload["files"][0] == {"path": "SKILL.md", "content": payload["content"]}
    assert payload["access_grants"][0]["principal_id"] == "*"


def test_lean_tools_keep_signature_and_move_the_usage_text():
    tools, skills = fx.lean_skills_and_tools()
    assert set(tools) == set(fx.LEAN_TOOLS)
    for tool_id, source in tools.items():
        ast.parse(source)
        file, methods = fx.LEAN_TOOLS[tool_id]
        original = (fx.CONTENT / "tools" / file).read_text()
        assert len(source) < len(original)
        for method, skill_id in methods.items():
            _, detail, _ = fx.split_docstring(original, method)
            if not detail:  # a one-paragraph docstring has nothing to move (create_pdf)
                continue
            assert f"references/{method}.md" in source
            assert any(f["path"] == f"references/{method}.md" for f in skills[skill_id]["files"])
            assert detail.splitlines()[0] not in source


def test_every_scenario_has_checks_and_a_script_and_prompts_are_unique_per_script():
    assert len(SCENARIOS) > 40
    for sc in SCENARIOS.values():
        assert sc.checks, sc.id
        assert sc.mock, sc.id
    prompts = [p for p, _ in mock_scripts()]
    assert len(prompts) == len(set(prompts))


def ctx(system="", tools=(), calls=()):
    return Context(system=system, user="", tools=list(tools), calls=list(calls))


def test_ideal_script_loads_the_skill_when_it_is_only_listed_and_not_when_attached():
    script = SCENARIOS["discover-implicit"].mock
    assert script(ctx(tools=["view_skill"])) == ("call", "view_skill", {"id": "bench-hausstil"})
    attached = script(ctx(system='<skill id="bench-hausstil" name="x">', tools=["view_skill"]))
    assert attached[0] == "text" and fx.HAUSSTIL_CLOSING in attached[1]
    assert fx.HAUSSTIL_CLOSING not in script(ctx(tools=[]))[1]  # skills off: it cannot know


def test_paging_script_follows_next_offset_until_the_fact():
    script = SCENARIOS["long-discover-paging"].mock
    preview = json.dumps({"content": "x", "next_offset": 5000})
    step = script(ctx(tools=["view_skill"], calls=[("view_skill", {}, preview)]))
    assert step == ("call", "read_skill_file", {"id": fx.LONG_ID, "path": "SKILL.md", "offset": 5000})
    done = script(ctx(calls=[("read_skill_file", {}, f"... {fx.RETENTION_CODE} ...")]))
    assert done[0] == "text"


def test_tool_search_script_goes_through_search_tools_and_call_tool():
    script = SCENARIOS["ts-on-create-docx"].mock
    assert script(ctx(tools=["search_tools", "call_tool"]))[1] == "search_tools"
    step = script(ctx(tools=["search_tools", "call_tool"], calls=[("search_tools", {}, "{}")]))
    assert step[1] == "call_tool" and json.loads(step[2]["params"])["title"] == "Sitzungsnotiz"
    assert script(ctx(tools=["create_docx"]))[1] == "create_docx"


def run_of(calls, answer="", requests=None, extras=None):
    return c.Run(calls=calls, answer=answer, requests=requests or [], extras=extras or {}, raw_calls=calls)


def test_call_tool_is_unwrapped_for_the_checks():
    raw = [("call_tool", json.dumps({"tool_name": "create_docx", "params": json.dumps({"title": "T"})}), "ok")]
    run = run_of(normalized_calls(raw))
    assert c.called("create_docx", title="T")(run)


def test_skill_checks():
    view = ("view_skill", json.dumps({"id": "bench-hausstil"}), "{}")
    assert c.skill_loaded("bench-hausstil")(run_of([view]))
    assert not c.skill_loaded("bench-hausstil")(run_of([]))
    assert not c.skills_not_loaded("bench-hausstil")(run_of([view]))
    assert c.not_called(*c.SKILL_TOOLS)(run_of([]))
    paged = ("read_skill_file", json.dumps({"id": "a", "path": "SKILL.md", "offset": 5000}), "...AF-2291...")
    assert c.paged_past_preview()(run_of([paged]))
    assert c.reached_text("AF-2291")(run_of([paged]))
    assert not c.paged_past_preview()(run_of([("view_skill", "{}", "")]))


def test_request_checks():
    system = '<skill id="a" name="A">\nx\nSkill instructions truncated.\nnext_offset: 5000\n</skill>'
    run = run_of([], requests=[{"system": system, "tools": ["view_skill"], "user": "hi"}])
    assert c.injected("a")(run) and c.preview_truncated()(run) and c.no_skill_list()(run)
    assert c.offers("view_skill")(run) and c.not_offered("create_skill")(run)
    assert not c.mention_stripped()(run_of([], requests=[{"system": "", "tools": [], "user": "<$a|A> hi"}]))


def test_answer_checks():
    assert c.answer_starts("MM:")(run_of([], "**MM: Titel**\n\nText"))
    assert not c.answer_starts("MM:")(run_of([], "Hier ist die Mitteilung\nMM: x"))
    assert c.answer_has("13 Jahre")(run_of([], "Es sind 13 Jahre."))
    assert c.answer_lacks("MK-7431")(run_of([], "kein Kürzel"))


def test_markdown_checks_for_the_create_tools():
    from benchmarks.skills.scenarios import DOCX_ARGS, PPTX_ARGS, XLSX_ARGS

    assert c.docx_markdown_ok()(run_of([("create_docx", json.dumps(DOCX_ARGS), "")]))
    bad = {**DOCX_ARGS, "content": "# 1. Titel\n\nText"}
    assert not c.docx_markdown_ok()(run_of([("create_docx", json.dumps(bad), "")]))
    assert c.pptx_markdown_ok()(run_of([("create_pptx", json.dumps(PPTX_ARGS), "")]))
    text_numbers = {**XLSX_ARGS, "rows": [["Januar", "1'200", "21 %"]] * 3}
    assert c.string_numbers_in_args()(run_of([("create_xlsx", json.dumps(text_numbers), "")]))
    assert not c.string_numbers_in_args()(run_of([("create_xlsx", json.dumps(XLSX_ARGS), "")]))


def test_edit_check_scores_the_last_call_not_the_first():
    read = ("read_docx", "{}", "Text of 'a.docx', version abc123def (pass ...)")
    edit = (
        "edit_docx",
        json.dumps({"version": "abc123def", "edits": [{"action": "replace", "find": "a", "replace": "b"}]}),
        "",
    )
    assert c.edit_uses_read_version("read_docx", "edit_docx")(run_of([read, edit]))
    wrong = ("edit_docx", json.dumps({"version": "zzz", "edits": [{"action": "replace"}]}), "")
    assert not c.edit_uses_read_version("read_docx", "edit_docx")(run_of([read, wrong]))
    # a wrong first call followed by a correct retry is a recovered path, and as strings too
    as_strings = ("edit_docx", json.dumps({"version": "abc123def", "edits": ['{"action": "rewrite"}']}), "")
    assert c.edit_uses_read_version("read_docx", "edit_docx")(run_of([read, wrong, as_strings]))


def test_context_of_pairs_tool_calls_with_results_after_the_last_user_message():
    body = {
        "messages": [
            {"role": "system", "content": "S"},
            {"role": "user", "content": "old"},
            {"role": "user", "content": [{"type": "text", "text": "frage"}]},
            {
                "role": "assistant",
                "tool_calls": [{"id": "1", "function": {"name": "view_skill", "arguments": '{"id": "x"}'}}],
            },
            {"role": "tool", "tool_call_id": "1", "content": "ergebnis"},
        ],
        "tools": [{"type": "function", "function": {"name": "view_skill"}}],
    }
    got = context_of(body)
    assert (got.system, got.user, got.tools) == ("S", "frage", ["view_skill"])
    assert got.calls == [("view_skill", {"id": "x"}, "ergebnis")]


def test_reply_chunks_are_openai_streaming_chunks():
    call = reply_chunks("m", ("call", "view_skill", {"id": "x"}))
    assert call[0]["choices"][0]["delta"]["tool_calls"][0]["function"]["name"] == "view_skill"
    assert call[1]["choices"][0]["finish_reason"] == "tool_calls"
    text = reply_chunks("m", ("text", "hallo"))
    assert text[0]["choices"][0]["delta"]["content"] == "hallo" and text[1]["choices"][0]["finish_reason"] == "stop"


def test_office_text_reads_word_paragraphs():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "word/document.xml",
            "<w:document><w:p><w:r><w:t>Frist </w:t></w:r><w:r><w:t>10 Tage</w:t></w:r></w:p><w:p><w:r><w:t>Zweiter</w:t></w:r></w:p></w:document>",
        )
    assert office_text(buf.getvalue()) == "Frist 10 Tage\nZweiter"


# --- end state and sloppy paths -----------------------------------------------------------------


def make_xlsx(path, rows):
    import openpyxl

    wb = openpyxl.Workbook()
    for row in rows:
        wb.active.append(row)
    wb.save(path)
    return path


def make_docx(path, body_xml):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f"<w:document><w:body>{body_xml}</w:body></w:document>")
    return path


def scored(sid, run):
    return all(check(run) for check in SCENARIOS[sid].checks)


def test_xlsx_is_scored_on_the_produced_cells_not_on_the_arguments(tmp_path):
    from benchmarks.skills.scenarios import XLSX_ARGS

    sloppy_args = {**XLSX_ARGS, "rows": [[r[0], str(r[1]), str(r[2])] for r in XLSX_ARGS["rows"]]}
    created = [("create_xlsx", json.dumps(sloppy_args), 'Created the Excel file "a.xlsx".')]
    good = make_xlsx(
        tmp_path / "good.xlsx",
        [["Monat", "Fahrten", "Anteil"], ["Januar", 1200, 0.2], ["Februar", 1300, 0.3], ["März", 1400, 0.4]],
    )
    text = make_xlsx(
        tmp_path / "text.xlsx",
        [
            ["Monat", "Fahrten", "Anteil"],
            ["Januar", "1200", "0.2"],
            ["Februar", "1300", "0.3"],
            ["März", "1400", "0.4"],
        ],
    )
    sid = "conv-cur-attached-create-xlsx"
    # numbers sent as text, tool wrote real numbers: passes; info still records the text
    run = run_of(created)
    run.files = [good]
    assert scored(sid, run) and c.string_numbers_in_args()(run)
    # the file really holds text: fails
    bad = run_of(created)
    bad.files = [text]
    assert not scored(sid, bad)


def test_docx_text_reads_accepted_tracked_changes(tmp_path):
    body = (
        '<w:p><w:r><w:t>kann innert </w:t></w:r><w:del w:id="1"><w:r><w:delText>10</w:delText></w:r></w:del>'
        '<w:ins w:id="2"><w:r><w:t>30</w:t></w:r></w:ins><w:r><w:t> Tagen Rekurs</w:t></w:r></w:p>'
    )
    path = make_docx(tmp_path / "a.docx", body)
    assert re.sub(r"\s+", " ", c.docx_text(path)).strip() == "kann innert 30 Tagen Rekurs"
    run = run_of([])
    run.files = [path]
    assert c.docx_text_has("innert 30 Tagen", absent=("innert 10 Tagen",))(run)


def test_recovered_path_passes_but_is_not_first_try(tmp_path):
    docx = make_docx(tmp_path / "s.docx", "<w:p><w:r><w:t>Sitzungsnotiz</w:t></w:r></w:p>")
    bad = (
        "create_docx",
        json.dumps({"title": "Sitzungsnotiz", "text": "x"}),
        "Error: unexpected keyword argument 'text'",
    )
    good = (
        "create_docx",
        json.dumps({"title": "Sitzungsnotiz", "content": "x"}),
        'Created the Word document "s.docx".',
    )
    run = run_of([bad, good])
    run.files = [docx]
    assert scored("ts-off-create-docx", run)
    assert not c.first_try("create_docx")(run)
    only_bad = run_of([bad])
    only_bad.files = [docx]
    assert not scored("ts-off-create-docx", only_bad)  # a file came back, but the last call failed


def test_wrong_version_fails_even_when_the_answer_claims_success(tmp_path):
    docx = make_docx(tmp_path / "f.docx", "<w:p><w:r><w:t>innert 10 Tagen</w:t></w:r></w:p>")
    read = ("read_docx", "{}", "Text of 'frist.docx', version abc123def (pass ...)")
    stale = (
        "edit_docx",
        json.dumps({"version": "deadbeef00", "edits": [{"action": "replace"}]}),
        "No file was created: wrong version",
    )
    run = run_of([read, stale], answer="Die Frist ist auf 30 Tage geändert.")
    run.files = [docx]
    assert not scored("ts-off-edit-docx", run)


def test_grep_without_path_counts_only_when_it_hit_the_file():
    hit = (
        "grep_skill_files",
        json.dumps({"id": fx.LONG_ID, "pattern": "T4"}),
        '{"matches":[{"path":"references/tarife.md","excerpt":"T4"}]}',
    )
    miss = (
        "grep_skill_files",
        json.dumps({"id": fx.LONG_ID, "pattern": "Aktenführung"}),
        '{"matches":[{"path":"SKILL.md","excerpt":"x"}]}',
    )
    check = c.read_file(fx.LONG_ID, fx.TARIFF_PATH)
    assert check(run_of([hit])) and not check(run_of([miss]))


def test_loading_every_skill_fails_the_discovery_scenarios():
    views = [
        ("view_skill", json.dumps({"id": i}), "{}")
        for i in ("bench-hausstil", "bench-reisekosten", "bench-kostengutsprache")
    ]
    run = run_of(views, answer=fx.HAUSSTIL_CLOSING + " MM:")
    assert not scored("discover-implicit", run)
    assert not c.not_called(*c.SKILL_TOOLS)(run_of(views, answer="Bern"))


def test_sloppy_expectations_are_declared():
    failing = {sid for sid, sc in SCENARIOS.items() if not sc.sloppy_pass}
    assert {"discover-explicit", "long-supporting-file", "ts-on-edit-docx", "conv-lean-discover-edit-docx"} <= failing
    # recovered or lenient paths must pass under the sloppy mock
    assert SCENARIOS["ts-on-create-docx"].sloppy_pass and SCENARIOS["conv-cur-attached-create-xlsx"].sloppy_pass
    scripts = dict(mock_scripts("sloppy"))
    assert scripts[SCENARIOS["ts-off-create-docx"].prompt] is SCENARIOS["ts-off-create-docx"].sloppy


def test_sloppy_create_script_fails_once_then_retries():
    script = SCENARIOS["ts-off-create-docx"].sloppy
    first = script(ctx(tools=["create_docx"]))
    assert first[1] == "create_docx" and "text" in first[2] and "content" not in first[2]
    retry = script(ctx(tools=["create_docx"], calls=[("create_docx", first[2], "Error: unexpected keyword")]))
    assert "content" in retry[2]
    done = script(ctx(tools=["create_docx"], calls=[("create_docx", retry[2], 'Created the Word document "x"')]))
    assert done[0] == "text"


def _status_server(status_for):
    import http.server
    import json
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            arguments = body["messages"][1]["tool_calls"][0]["function"]["arguments"]
            code = status_for(arguments)
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/v1"


def test_malformed_arguments_probe_reports_the_status_of_each_request():
    from benchmarks.skills.xlsx import MALFORMED_ARGUMENTS, malformed_arguments_probe

    old_vllm, url = _status_server(lambda arguments: 400 if arguments == '{"rows": [[1,2]' else 200)
    result = malformed_arguments_probe(url, "m")
    old_vllm.shutdown()
    assert set(result) == set(MALFORMED_ARGUMENTS) and result['{"rows": [[1,2]'] == 400
    assert sum(status != 200 for status in result.values()) == 1

    new_vllm, url = _status_server(lambda arguments: 200)
    assert set(malformed_arguments_probe(url, "m").values()) == {200}
    new_vllm.shutdown()


def answered(answer="", calls=()):
    return c.Run(calls=list(calls), answer=answer, requests=[], raw_calls=list(calls))


def test_numbers_in_reads_swiss_german_and_english_formats():
    assert c.numbers_in("CHF 1'234.50 und 1 234,50 und 1,234.50 und 1234.5.") == [1234.5] * 4
    assert c.numbers_in("12'430.50, 9'875.25") == [12430.5, 9875.25]
    assert c.numbers_in("Es sind 391.") == [391]


def test_calc_checks_need_the_tool_and_the_number():
    sc = SCENARIOS["calc-02"]
    right = answered("Die MWST beträgt CHF 96.20.", [("execute_code", "{}", "96.2115")])
    assert all(check(right) for check in sc.checks)
    no_tool = answered("Die MWST beträgt CHF 96.20.")
    assert [check(no_tool) for check in sc.checks] == [False, True]
    wrong = answered("Die MWST beträgt CHF 96.21.", [("execute_code", "{}", "96.2115")])
    assert [check(wrong) for check in sc.checks] == [True, False]
    not_offered = answered(
        "Die MWST beträgt CHF 96.20.", [("execute_code", "{}", 'Error: Tool "execute_code" not found.')]
    )
    assert [check(not_offered) for check in sc.checks] == [False, True]


def test_clarify_and_clear_checks():
    asked = answered("", [("ask_user", "{}", "")])
    failed_ask = answered("", [("ask_user", "{}", "Error: Each question requires a non-empty id.")])
    assert not c.asked_first()(failed_ask) and c.not_asked()(failed_ask)
    assert c.asked_first()(asked) and not c.not_asked()(asked)
    text_question = answered("Worum soll es im Bericht gehen? Für wen schreibst du ihn?")
    assert c.asked_first()(text_question)
    assert c.asked_first()(answered("Bitte sende mir den Text zu und nenne die Zielsprache."))
    long_guess = answered("# Bericht\n" + "Text. " * 300 + "\nSoll ich etwas ändern?")
    assert not c.asked_first()(long_guess) and c.not_asked()(long_guess)
    document = answered("Ich habe das Dokument erstellt. Soll es anders aussehen?", [("create_docx", "{}", "ok")])
    assert not c.asked_first()(document)


def test_guidance_groups_have_the_planned_size():
    groups = [sc.group for sc in SCENARIOS.values()]
    assert (groups.count("clarify"), groups.count("clear"), groups.count("calc")) == (15, 15, 15)


def test_a_pending_ask_user_ends_the_wait():
    pending = {"output": [{"type": "function_call", "name": "ask_user", "arguments": "{}", "status": "pending"}]}
    assert asked_user(pending)
    failed = {"output": [{"type": "function_call", "name": "ask_user", "arguments": "{}", "status": "completed"}]}
    assert not asked_user(failed)  # failed validation: the model retries
    assert not asked_user({"output": [{"type": "function_call", "name": "execute_code"}]})
    assert not asked_user({})


def _display(path, exists=True, page=None):
    args = {"path": path, **({"page": page} if page else {})}
    result = {"exists": exists, "displayed": exists, "name": f"{path}.docx", "path": path}
    return ("display_file", json.dumps(args), json.dumps(result))


def test_display_checks():
    shown = run_of([_display("homeoffice")])
    assert c.displayed("homeoffice")(shown)
    assert not c.displayed("parkkarte")(shown)
    assert not c.displayed("homeoffice")(run_of([_display("homeoffice", exists=False)]))
    assert not c.displayed()(run_of([]))
    assert not c.not_called("display_file")(shown)
    assert c.displayed_once()(shown)
    assert not c.displayed_once()(run_of([_display("homeoffice"), _display("homeoffice")]))
    assert c.displayed_page(2)(run_of([_display("tarife", page=2)]))
    assert not c.displayed_page(2)(shown)
    failed = _display("x", exists=False)
    assert c.display_errors_at_most(1)(run_of([failed]))
    assert not c.display_errors_at_most(1)(run_of([failed, failed]))


def test_no_loop_and_alternative_needles():
    answer = "Es sind höchstens drei Tage pro Woche, CHF 4,60 pro Tag."
    query = ("query_knowledge_files", "{}", "")
    assert c.no_loop()(run_of([query], answer))
    assert not c.no_loop()(run_of([query, query], answer))
    assert not c.no_loop()(run_of([query], ""))
    assert c.answer_has_alt("3 Tage|drei Tage", "4.60|4,60")(run_of([], answer))
    assert not c.answer_has_alt("3 Tage|drei Tage")(run_of([], "Es gibt 3 Varianten."))
    assert c.answer_has_alt("18'500")(run_of([], "Bis CHF 18’500 freihändig."))


def test_gateway_drops_only_the_named_tools():
    body = {"tools": [{"function": {"name": "display_file"}}, {"function": {"name": "query_knowledge_files"}}]}
    assert [t["function"]["name"] for t in without_tools(body, {"display_file"})["tools"]] == ["query_knowledge_files"]
    assert len(body["tools"]) == 2  # the original body is left alone
    assert without_tools(body, set()) is body


def test_first_chat_skips_the_query_generation_task():
    task = {"system": "", "tools": [], "user": "### Aufgabe: Suchanfragen erzeugen"}
    chat = {"system": '<skill id="a"', "tools": ["display_file"], "user": "Zeig mir das Reglement."}
    run = run_of([], requests=[task, chat])
    assert run.first_chat is chat and run.offered == {"display_file"} and c.injected("a")(run)
    assert run_of([], requests=[task]).first_chat is task


def test_gateway_appends_pyodide_prompt_only_with_execute_code():
    tool = {"type": "function", "function": {"name": "execute_code"}}
    body = {"messages": [{"role": "system", "content": "Du bist Bebbi Bot."}, {"role": "user", "content": "Hallo"}]}
    assert with_system_suffix(body, "PYODIDE") is body
    offered = {**body, "tools": [tool]}
    out = with_system_suffix(offered, "PYODIDE")
    assert out["messages"][0]["content"] == "Du bist Bebbi Bot.\nPYODIDE"
    assert body["messages"][0]["content"] == "Du bist Bebbi Bot."  # the input is not changed
    no_system = {"messages": [{"role": "user", "content": "Hallo"}], "tools": [tool]}
    assert with_system_suffix(no_system, "PYODIDE")["messages"][0] == {"role": "system", "content": "PYODIDE"}
    assert with_system_suffix(offered, "") is offered


def test_pyodide_prompt_is_the_image_prompt():
    from benchmarks.skills import pyodide_prompt

    text = pyodide_prompt.prompt()
    assert "##### File System" in text
    assert "create_xlsx" in text
    assert all(s.pyodide_prompt for s in SCENARIOS.values() if s.group == "files")


def test_merged_office_skill_is_the_seeded_one_and_the_two_skills_are_rebuilt_from_its_files():
    skill = fx.merged_office_skill()
    payload = fx.skill_payload(skill)
    paths = [f["path"] for f in payload["files"]]
    assert paths == ["SKILL.md", "bearbeiten.md", "erzeugen.md"]
    assert len(skill["body"]) < 5000  # the whole router fits in Open WebUI's preview
    for path in ("erzeugen.md", "bearbeiten.md"):
        assert f"`{path}`" in skill["body"]
    files = {f["path"]: f["content"] for f in skill["files"]}
    assert "dokumente-" not in files["erzeugen.md"] + files["bearbeiten.md"]  # the sub-files point to each other
    two = {s["id"]: s for s in fx.two_office_skills()}
    assert set(two) == {"dokumente-erstellen", "dokumente-bearbeiten"}
    assert all(s["is_active"] is False for s in two.values())  # only the variants that compare them switch them on
    assert "gilt der Skill `dokumente-bearbeiten`" in two["dokumente-erstellen"]["body"]
    assert "gilt der Skill `dokumente-erstellen`" in two["dokumente-bearbeiten"]["body"]
    assert all(link not in s["body"] for s in two.values() for link in fx.TWO_SKILL_LINKS)


def test_office_variants_name_their_active_skills_and_merged_ones_check_the_sub_file():
    from benchmarks.skills.scenarios import ACTIVE, OFFICE_VARIANTS

    assert ACTIVE["merged"] == {fx.MERGED_ID}
    assert {v[2] for v in OFFICE_VARIANTS.values()} == {"cur", "merged"}
    edit = SCENARIOS["o-merged-eager-edit-docx"]
    assert edit.active == "merged"
    assert any(f"bearbeiten.md of {fx.MERGED_ID} read" in getattr(i, "__name__", "") for i in edit.info)
    assert SCENARIOS["o-merged-lazy-edit-docx-picked"].skill_ids == [fx.MERGED_ID]
    assert SCENARIOS["o-attached-lazy-edit-docx-picked"].skill_ids == ["dokumente-bearbeiten"]
