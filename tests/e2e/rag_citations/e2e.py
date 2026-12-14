"""End-to-end citation evals: does each [n] point to the source, and the passage, the statement comes from?

    docker compose -p owui-ragcit -f tests/e2e/rag_citations/compose.yml up -d
    uv run python tests/e2e/rag_citations/e2e.py setup
    uv run --group e2e python tests/e2e/rag_citations/e2e.py ask kb-model "Wie hoch ist die Nachtarbeitszulage?"
    uv run --group e2e python tests/e2e/rag_citations/e2e.py suite tests/e2e/rag_citations/cases_knowledge.json \\
        --mode kb-chat --runs 3 --workers 3 --tag kbchat-base
    uv run python tests/e2e/rag_citations/e2e.py suite tests/e2e/rag_citations/cases_knowledge.json \\
        --mode kb-chat --runs 3 --workers 3 --tag kbchat-multi --earlier-turns 2   # 3-turn chats, last answer scored
    uv run python tests/e2e/rag_citations/e2e.py summary kbchat-base kbmodel-base
    docker compose -p owui-ragcit -f tests/e2e/rag_citations/compose.yml down -v

Corpus: nine Basel-Stadt staff and data protection laws (corpus/, fetch_corpus.py), uploaded once as the knowledge
base "Personalrecht BS (Test)" and served by the fake web (fakeweb.py). Each case names facts: the words the answer
uses for it (`answer`) and the file and exact text that hold it (`where`). Modes, i.e. how the question reaches the
sources (Feedback#356: knowledge; Feedback#347: sub-agents; web search):

* `kb-chat`: the knowledge base attached in the chat with "#" (classic RAG: Open WebUI retrieves before the model
  runs and puts the chunks into <source> tags);
* `kb-model`: a workspace model with the knowledge base attached (native function calling: the model calls
  query_knowledge_files, kb_exec, ...);
* `subagent`: like kb-model, and the question asks for parallel sub-agents (delegate_task);
* `web`: the seeded web search tool (web_search_rewrite_tool) against the fake web;
* `gr`, `gr-subagent`: Bebbi Bot with the Grosser Rat MCP server (the real one) for questions over many Geschäfte
  (cases_grossrat.json, Feedback#347), the second asking for sub-agents. Scored per marker: right when the Geschäft
  number in the source's label is in the same line.

`ask` drives the real UI (headless Chromium): types the question, confirms the search dialog of the web tool, answers
ask_user with the recommended option, waits for the answer, reloads, and reads the saved message. Scoring per fact:
the lines of the answer that contain one of its `answer` words; the fact is "right" when a [n] in such a line points
to a source whose documents contain the fact's text, "wrong" when its lines carry only other numbers, "uncited" when
they carry none, "missing" when the answer does not state it. Per marker in a fact line: right or wrong the same way,
plus how many chunks the cited source shows (1 = the user sees exactly the passage).

Needs the vLLM of ~/code/deep-research-evaluation (gemma-4-31b and qwen3-embedding on network dr-eval). Test account
only: generated on the first `setup`, kept in results/creds.json (gitignored).
"""

import argparse
import contextlib
import json
import os
import re
import secrets
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
RESULTS = HERE / "results"
CORPUS = HERE / "corpus"
BASE = os.environ.get("OWUI_BASE_URL", "http://localhost:18370")
KB_NAME = "Personalrecht BS (Test)"
MODELS = {
    "kb-chat": "ragcit-chat",
    "kb-model": "ragcit-kb",
    "subagent": "ragcit-kb",
    "web": "ragcit-web",
    "web-two": "ragcit-web",
    "gr": "ragcit-gr",
    "gr-subagent": "ragcit-gr",
    "gr-hint": "ragcit-gr",
    "gr-hint-block": "ragcit-gr",
}
# GROSSRAT_MCP_URL: e.g. a local ghcr.io/dcc-bs/grossrat-bs-mcp (the corpus is inside the image) while the public
# host is down: docker run --name ragcit-grossrat --network owui-ragcit_default -e PORT=8000 \
#   -e MCP_ALLOWED_HOSTS=ragcit-grossrat,ragcit-grossrat:8000 ghcr.io/dcc-bs/grossrat-bs-mcp:latest
GROSSRAT = (
    "grossrat",
    os.environ.get("GROSSRAT_MCP_URL", "https://mcp-grosserrat.statistik.bs.ch/mcp"),
    "Grosser Rat Geschäfte",
)
WEB_TOOL = "web_search_rewrite_tool"


def creds() -> dict:
    path = RESULTS / "creds.json"
    if not path.exists():
        RESULTS.mkdir(exist_ok=True)
        path.write_text(
            json.dumps({"email": "admin@ragcit.test", "password": secrets.token_urlsafe(18), "name": "E2E Admin"})
        )
    return json.loads(path.read_text())


def client() -> httpx.Client:
    c = httpx.Client(base_url=BASE, timeout=300)
    account = creds()
    r = c.post("/api/v1/auths/signin", json={"email": account["email"], "password": account["password"]})
    for _ in range(8):  # rate limited (15 sign-ins per 3 minutes): wait for the window
        if r.status_code != 429:
            break
        time.sleep(30)
        r = c.post("/api/v1/auths/signin", json={"email": account["email"], "password": account["password"]})
    if r.status_code not in (200, 429):
        r = c.post("/api/v1/auths/signup", json=account)  # the first signup is the admin
    r.raise_for_status()
    c.headers["Authorization"] = f"Bearer {r.json()['token']}"
    return c


def token() -> str:
    """One sign-in for a whole suite: Open WebUI allows 15 sign-ins per 3 minutes and account."""
    return str(client().headers["Authorization"]).removeprefix("Bearer ")


# --- setup -------------------------------------------------------------------------------------------------------


def knowledge_base(c: httpx.Client) -> dict:
    """The test knowledge base with the corpus files, created and filled once."""
    found = c.get("/api/v1/knowledge/search", params={"query": KB_NAME}).json()
    for item in found.get("items", []):
        if item["name"] == KB_NAME:
            return item
    kb = c.post("/api/v1/knowledge/create", json={"name": KB_NAME, "description": "e2e", "access_grants": []})
    kb.raise_for_status()
    kb = kb.json()
    for path in sorted(CORPUS.glob("*.md")):
        r = c.post(
            "/api/v1/files/",
            params={"process": "true", "process_in_background": "false"},
            files={"file": (path.name, path.read_bytes(), "text/markdown")},
        )
        r.raise_for_status()
        c.post(f"/api/v1/knowledge/{kb['id']}/file/add", json={"file_id": r.json()["id"]}).raise_for_status()
        print(f"  {path.name} in {KB_NAME}", flush=True)
    return kb


def install_function(c: httpx.Client, fid: str, name: str) -> None:
    """A seeded filter (seeder/content/functions/), active and global, as production has it."""
    content = (REPO / "seeder/content/functions" / f"{fid}.py").read_text()
    form = {"id": fid, "name": name, "content": content, "meta": {"description": "e2e"}}
    if c.get(f"/api/v1/functions/id/{fid}").status_code == 200:
        c.post(f"/api/v1/functions/id/{fid}/update", json=form).raise_for_status()
    else:
        c.post("/api/v1/functions/create", json=form).raise_for_status()
    current = c.get(f"/api/v1/functions/id/{fid}").json()
    if not current.get("is_active"):
        c.post(f"/api/v1/functions/id/{fid}/toggle").raise_for_status()
    if not current.get("is_global"):
        c.post(f"/api/v1/functions/id/{fid}/toggle/global").raise_for_status()


def install_tool(c: httpx.Client, tid: str) -> None:
    content = (REPO / "seeder/content/tools" / f"{tid}.py").read_text()
    form = {
        "id": tid,
        "name": tid,
        "content": content,
        "meta": {"description": "e2e"},
        "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}],
    }
    if c.get(f"/api/v1/tools/id/{tid}").status_code == 200:
        c.post(f"/api/v1/tools/id/{tid}/update", json=form).raise_for_status()
    else:
        c.post("/api/v1/tools/create", json=form).raise_for_status()


def seeded(name: str) -> dict:
    doc = json.loads((REPO / "seeder/content/models" / f"{name}.json").read_text())
    return doc if isinstance(doc, dict) else doc[0]


def put_model(c: httpx.Client, model: dict) -> None:
    if c.post("/api/v1/models/create", json=model).status_code >= 400:
        c.post(f"/api/v1/models/model/update?id={model['id']}", json=model).raise_for_status()


def apply_seeded_configs(c: httpx.Client) -> None:
    """The seeded sub-agent prompt (seeder/content/configs/subagents.json), read-overlay-write like the seeder."""
    want = json.loads((REPO / "seeder/content/configs/subagents.json").read_text())
    current = c.get("/api/v1/configs/subagents").json()
    c.post("/api/v1/configs/subagents", json={**current, **want}).raise_for_status()
    print("seeded: configs/subagents.json")


def setup(seeded_configs: bool = False) -> None:
    c = client()
    if seeded_configs:
        apply_seeded_configs(c)
    kb = knowledge_base(c)
    install_function(c, "citation_cleanup", "Quellennummern bereinigen")
    install_function(c, "subagent_hint", "Grosse Übersichten mit Sub-Agents")
    install_tool(c, WEB_TOOL)
    grants = [{"principal_type": "user", "principal_id": "*", "permission": "read"}]
    bebbi, web = seeded("default"), seeded("websuche")

    def clone(source: dict, model_id: str, name: str, **meta) -> dict:
        return {
            "id": model_id,
            "name": name,
            "base_model_id": "gemma-4-31b",
            "params": {
                k: source["params"][k] for k in ("system", "function_calling", "custom_params") if k in source["params"]
            },
            "meta": {
                "description": f"e2e: {name}",
                "capabilities": source["meta"]["capabilities"],
                "builtinTools": source["meta"].get("builtinTools"),
                "toolIds": [],
                **meta,
            },
            "access_grants": grants,
            "is_active": True,
        }

    # kb-chat: Bebbi Bot as seeded; the test attaches the knowledge base in the chat.
    put_model(c, clone(bebbi, MODELS["kb-chat"], "RAG-Citations Chat"))
    # kb-model: what a knowledge admin builds in the workspace: Bebbi Bot's prompt and tools with the knowledge base
    # attached. The seeded builtinTools switch "knowledge" off; a model with attached knowledge needs it on.
    put_model(
        c,
        clone(
            bebbi,
            MODELS["kb-model"],
            "RAG-Citations Wissensmodell",
            knowledge=[{"id": kb["id"], "name": KB_NAME, "type": "collection"}],
            builtinTools={**bebbi["meta"]["builtinTools"], "knowledge": True},
        ),
    )
    # gr: Bebbi Bot with the Grosser Rat MCP server, as seeded (seeder/content/tool-servers/grossrat.json).
    sid, url, name = GROSSRAT
    connections = c.get("/api/v1/configs/tool_servers").json().get("TOOL_SERVER_CONNECTIONS") or []
    connections = [conn for conn in connections if (conn.get("info") or {}).get("id") != sid] + [
        {
            "type": "mcp",
            "url": url,
            "path": "openapi.json",
            "spec_type": "url",
            "spec": "",
            "auth_type": "none",
            "key": "",
            "info": {"id": sid, "name": name, "description": name},
            "config": {"enable": True, "access_grants": grants},
        }
    ]
    c.post("/api/v1/configs/tool_servers", json={"TOOL_SERVER_CONNECTIONS": connections}).raise_for_status()
    put_model(c, clone(bebbi, MODELS["gr"], "RAG-Citations Grosser Rat", toolIds=[f"server:mcp:{sid}"]))
    # web: the seeded Websuche model with its search tool (the office tools are left out).
    put_model(c, clone(web, MODELS["web"], "RAG-Citations Websuche", toolIds=[WEB_TOOL]))
    print(
        f"seeded: knowledge base {kb['id']}; models {', '.join(sorted(set(MODELS.values())))}; filters citation_cleanup, subagent_hint"
    )


# --- asking ------------------------------------------------------------------------------------------------------


def attach_knowledge(page) -> None:
    """Attach the knowledge base to the chat the way a user does: "#", filter, pick."""
    page.locator("#chat-input").click()
    page.keyboard.type("#Personalrecht")
    page.get_by_text(KB_NAME).first.click(timeout=20_000)
    page.wait_for_timeout(500)


def handle_dialogs(page, seen: dict) -> None:
    """Confirm the web tool's search dialog; answer ask_user with the recommended option."""
    with contextlib.suppress(Exception):
        confirm = page.get_by_role("button", name=re.compile(r"^(Confirm|Bestätigen)$"))
        if confirm.count() and confirm.first.is_visible():
            confirm.first.click(timeout=2000)
            seen["search_dialogs"] += 1
            return
    with contextlib.suppress(Exception):
        recommended = page.get_by_text("Recommended", exact=True)
        if recommended.count() and recommended.first.is_visible():
            recommended.first.click(timeout=2000)
            for _ in range(3):
                nxt = page.get_by_role("button", name="Next")
                if nxt.count() and nxt.first.is_visible() and nxt.first.is_enabled():
                    nxt.first.click(timeout=2000)
                    page.get_by_text("Recommended", exact=True).first.click(timeout=2000)
            page.get_by_role("button", name="Submit answers").first.click(timeout=2000)
            seen["ask_user_answered"] += 1


def type_message(page, text: str) -> None:
    page.locator("#chat-input").click()
    for i, line in enumerate(text.split("\n")):  # Enter would send the message
        if i:
            page.keyboard.press("Shift+Enter")
        page.keyboard.type(line)
    page.keyboard.press("Enter")


def saved_messages(page, chat_id: str, api: dict) -> int:
    chat = page.request.get(f"{BASE}/api/v1/chats/{chat_id}", headers=api).json()["chat"]
    return len(chat["history"]["messages"])


def delegated_chat_ids(messages: dict) -> list[str]:
    """Chats of the sub-agents `delegate_task` dispatched (its result is JSON with `subagent_chat_id`)."""
    ids = []
    for message in messages.values():
        for o in message.get("output") or []:
            if o.get("type") == "function_call_output":
                ids += re.findall(r'"subagent_chat_id":\s*"([0-9a-f-]{36})"', str(o.get("output")))
    return ids


SETTLE = 20  # seconds without a new reply after the last sub-agent finished


def chat_finished(page, chat_id: str, api: dict) -> bool:
    messages = page.request.get(f"{BASE}/api/v1/chats/{chat_id}", headers=api).json()["chat"]["history"]["messages"]
    return all(m.get("done") for m in messages.values() if m.get("role") == "assistant")


def wait_for_answer(page, chat_id: str, api: dict, seen: dict, min_messages: int = 0) -> None:
    """Until the current message is a finished assistant reply and the chat holds at least `min_messages` messages
    (a later turn: the new user message and its reply, not the finished reply of the turn before).

    Open WebUI 0.13.5 runs `delegate_task` in the background in a saved chat: the lead's reply is `done` with "I wait
    for the results", each finished sub-agent adds a `[ASYNC SUBAGENT COMPLETE ...]` message (or is read by a reply
    that is still running) and the lead answers in a new reply. So after a delegation the answer is the last reply
    once every sub-agent chat is finished and the lead chat has not changed for `SETTLE` seconds."""
    deadline = time.time() + 900
    state, changed = None, time.time()
    while True:
        handle_dialogs(page, seen)
        chat = page.request.get(f"{BASE}/api/v1/chats/{chat_id}", headers=api).json()["chat"]
        messages = chat["history"]["messages"]
        last = messages[chat["history"]["currentId"]]
        if last.get("role") == "assistant" and last.get("done") and len(messages) >= min_messages:
            subs = delegated_chat_ids(messages)
            if not subs:
                return
            if (len(messages), last["id"]) != state:
                state, changed = (len(messages), last["id"]), time.time()
            if not all(chat_finished(page, c, api) for c in subs):
                changed = time.time()
            elif time.time() - changed >= SETTLE:
                return
        else:
            state = None
        if time.time() > deadline:
            raise TimeoutError(f"no answer after 15 minutes (chat {chat_id})")
        time.sleep(2)


def ask(
    question: str,
    mode: str,
    screenshot: Path,
    auth_token: str | None = None,
    model: str | None = None,
    earlier: tuple = (),
) -> dict:
    """Ask `question` in a new chat and score its answer. `earlier` are questions asked first in the same chat
    (Open WebUI 0.13.4 sends the skills list, the attached knowledge and memories only when they changed, so
    citations are also checked in a later turn of a chat)."""
    from playwright.sync_api import sync_playwright

    auth_token = auth_token or token()
    model = model or MODELS[mode]
    seen = {"search_dialogs": 0, "ask_user_answered": 0}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 1600})
        page.add_init_script(f"window.localStorage.setItem('token', {json.dumps(auth_token)})")
        api = {"Authorization": f"Bearer {auth_token}"}

        page.goto(f"{BASE}/?model={model}")
        page.wait_for_selector("#chat-input")
        with contextlib.suppress(Exception):  # the changelog dialog of a fresh account covers the input
            page.get_by_text("Okay, Let's Go!").first.click(timeout=5000)
        if mode == "kb-chat":
            attach_knowledge(page)
        type_message(page, (earlier or (question,))[0])
        page.wait_for_url(re.compile(r".*/c/.+"), timeout=60_000)
        chat_id = page.url.rsplit("/c/", 1)[1]
        wait_for_answer(page, chat_id, api, seen)
        for text in [*earlier[1:], question] if earlier else []:
            expected = saved_messages(page, chat_id, api) + 2
            type_message(page, text)
            wait_for_answer(page, chat_id, api, seen, expected)

        page.reload()
        page.wait_for_timeout(4000)  # the outlet filters run after "done"; the frontend saves their text a moment later
        chat = page.request.get(f"{BASE}/api/v1/chats/{chat_id}", headers=api).json()["chat"]
        messages = chat["history"]["messages"]
        last = chat_message(chat)
        user_message = messages.get(last.get("parentId") or "", {})
        page.screenshot(path=str(screenshot), full_page=True)
        browser.close()
    return {"chat_id": chat_id, "message": last, "user_files": len(user_message.get("files") or []), **seen}


# --- scoring -----------------------------------------------------------------------------------------------------


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def numbered_sources(message: dict) -> list[dict]:
    """Sources in the order the UI numbers them, each with all its documents. Up to 0.13.4 that is the order of the
    unique `metadata.source` of this message. Since 0.13.5 a source keeps its number through the whole chat and the
    message saves it as `citation_ids` (one per document): the list is then indexed by that number minus one, with
    empty entries for numbers that belong to sources of earlier replies (see `chat_message`)."""
    out: dict[str, dict] = {}
    by_id: dict[int, dict] = {}
    for source in message.get("sources") or []:
        documents = source.get("document") or []
        metadata = source.get("metadata") or []
        ids = source.get("citation_ids") or []
        for i, document in enumerate(documents):
            meta = metadata[i] if i < len(metadata) and isinstance(metadata[i], dict) else {}
            key = str(meta.get("source") or (source.get("source") or {}).get("id") or "N/A")
            entry = out.setdefault(
                key,
                {
                    "key": key,
                    "name": meta.get("name") or (source.get("source") or {}).get("name") or key,
                    "documents": [],
                },
            )
            entry["documents"].append(document or "")
            if i < len(ids):
                by_id[int(ids[i])] = entry
    if not by_id:
        return list(out.values())
    return [by_id.get(n) or {"key": "", "name": "", "documents": []} for n in range(1, max(by_id) + 1)]


def chat_message(chat: dict) -> dict:
    """The current message of a saved chat with the sources of every reply on its branch (0.13.5: numbers are
    chat-wide, so a `[6]` in the third answer can be a source the second reply found)."""
    history, node, branch = chat["history"], chat["history"]["currentId"], []
    while node:
        branch.append(history["messages"][node])
        node = history["messages"][node].get("parentId")
    last = dict(branch[0])
    sources = []
    last["branch_calls"] = []
    for message in reversed(branch):
        if message.get("role") == "assistant":
            sources += message.get("sources") or []
            last["branch_calls"] += tool_calls(message)
    if any(s.get("citation_ids") for s in sources):
        last["sources"] = sources
    return last


MARKER = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\](?!\()")


def line_markers(line: str) -> list[int]:
    return [int(n) for group in MARKER.findall(line) for n in re.split(r"\s*,\s*", group)]


def tool_calls(message: dict) -> list[str]:
    """The tools the answer's chat called. `chat_message` adds `branch_calls`: since 0.13.5 the delegation is in an
    earlier reply than the answer (the lead says it waits, the report starts a new reply), so the answer's own
    `output` holds no `delegate_task`."""
    if "branch_calls" in message:
        return message["branch_calls"]
    return [o.get("name") for o in message.get("output") or [] if o.get("type") == "function_call"]


GR_NUMBER = re.compile(r"\b\d{2}\.\d{4}(?:\.\d{2})?\b")


def score_markers_by_number(message: dict) -> dict:
    """Without known facts (Grosser Rat): a marker is right when the Geschäft number of its source is in its line."""
    sources = numbered_sources(message)
    right = wrong = unverified = 0
    lines = (message.get("content") or "").split("\n")
    for line in lines:
        for n in line_markers(line):
            source = sources[n - 1] if 1 <= n <= len(sources) else None
            keys = GR_NUMBER.findall(source["name"]) if source else []
            if not keys:
                unverified += 1
            elif any(k.rsplit(".", 1)[0] in line or k in line for k in keys):
                right += 1
            else:
                wrong += 1
    items = [line for line in lines if GR_NUMBER.search(line)]
    outputs = []
    for o in message.get("output") or []:
        if o.get("type") == "function_call_output":
            out = o.get("output")
            outputs.append(
                "".join(p.get("text", "") for p in out if isinstance(p, dict)) if isinstance(out, list) else str(out)
            )
    totals = [int(t) for text in outputs for t in re.findall(r'"total":\s*(\d+)', text)]
    content = message.get("content") or ""
    return {
        "parent_tool_chars": sum(len(t) for t in outputs),
        "total_reported": max(totals) if totals else 0,
        "unique_items": len(set(GR_NUMBER.findall(content))),
        # asked back in plain text instead of ask_user: a short answer that ends with a question
        "asked_text": len(content) < 1500 and "?" in content[-400:],
        "says_incomplete": bool(
            re.search(
                r"\b(weitere|insgesamt|Auswahl|nicht vollständig|unvollständig|\d{2,4} (Treffer|Geschäfte))\b", content
            )
        ),
        "markers_right": right,
        "markers_wrong": wrong,
        "markers_unverified": unverified,
        "item_lines": len(items),
        "item_lines_cited": sum(bool(line_markers(line)) for line in items),
    }


def score(case: dict, message: dict) -> dict:
    if not case.get("facts"):
        calls = tool_calls(message)
        return {
            **score_markers_by_number(message),
            "facts": [],
            "retrieved": 0,
            "chunks_shown": [],
            "markers_total": len(line_markers(message.get("content") or "")),
            "removed_markers": len(line_markers(message.get("originalContent") or ""))
            - len(line_markers(message.get("content") or ""))
            if message.get("originalContent")
            else 0,
            "sources": len(numbered_sources(message)),
            "tools": calls,
            "delegated": calls.count("delegate_task"),
            "ask_user": calls.count("ask_user"),
            "answer_chars": len(message.get("content") or ""),
        }
    sources = numbered_sources(message)
    answer = message.get("content") or ""
    lines = answer.split("\n")
    facts = []
    markers_right = markers_wrong = 0
    chunks_shown = []
    for fact in case["facts"]:
        needles = [(file, norm(text)) for file, text in fact["where"]]
        retrieved = any(n in norm(d) for s in sources for d in s["documents"] for _, n in needles)
        fact_lines = [i for i, line in enumerate(lines) if any(a.lower() in line.lower() for a in fact["answer"])]
        cited, right = [], False
        for i in fact_lines:
            for n in line_markers(lines[i]):
                cited.append(n)
                source = sources[n - 1] if 1 <= n <= len(sources) else None
                hit = bool(source) and any(nd in norm(d) for d in source["documents"] for _, nd in needles)
                if hit:
                    right = True
                    markers_right += 1
                    chunks_shown.append(len(source["documents"]))
                else:
                    markers_wrong += 1
        status = "missing" if not fact_lines else "right" if right else "wrong" if cited else "uncited"
        facts.append({"status": status, "retrieved": retrieved, "cited": cited})
    calls = tool_calls(message)
    return {
        "facts": [f["status"] for f in facts],
        "retrieved": sum(1 for f in facts if f["retrieved"]),
        "markers_right": markers_right,
        "markers_wrong": markers_wrong,
        "chunks_shown": chunks_shown,
        "markers_total": len(line_markers(answer)),
        "removed_markers": len(line_markers(message.get("originalContent") or "")) - len(line_markers(answer))
        if message.get("originalContent")
        else 0,
        "sources": len(sources),
        "tools": calls,
        "delegated": calls.count("delegate_task"),
        "ask_user": calls.count("ask_user"),
    }


# --- suites ------------------------------------------------------------------------------------------------------


def _suite_job(job: dict) -> dict:
    head = {"id": job["id"], "run": job["run"], "mode": job["mode"]}
    try:
        result = ask(
            job.get("prefix", "") + job["question"] + job.get("suffix", ""),
            job["mode"],
            RESULTS / f"{job['tag']}-{job['id']}-{job['run']}.png",
            job["token"],
            job.get("model"),
            tuple(job.get("prefix", "") + q + job.get("suffix", "") for q in job.get("earlier", ())),
        )
    except Exception as e:  # a timeout or a page error is a result of the run, not a crash of the suite
        return {**head, "error": f"{type(e).__name__}: {e}"[:300]}
    return {
        **head,
        **score(job, result["message"]),
        "user_files": result["user_files"],
        "search_dialogs": result["search_dialogs"],
        "chat": result["chat_id"],
    }


# What an inlet filter would put before the message, in the shape of Open WebUI's RAG template.
PREFIX = {
    "gr-hint-block": "### Arbeitsweise\nVerlangt die Anfrage unten eine Übersicht über viele Einträge oder über mehrere"
    " Jahre, verteile die Recherche mit delegate_task auf Sub-Agents, einen pro Jahr, und fasse ihre Listen mit"
    " Quellenangaben zusammen. Sonst bearbeite sie wie gewohnt mit den Werkzeugen. Gehe auf diesen Abschnitt nicht"
    " ein.\n\n### Anfrage\n",
}

SUFFIX = {
    "subagent": " Teile die Recherche mit delegate_task auf Sub-Agents auf, je einen pro Teilfrage, und fasse dann"
    " mit Quellenangaben zusammen.",
    # What an inlet filter would add to every message (conditional: the model decides whether it applies).
    "gr-hint": "\n\n(Hinweis für den Assistenten: Verlangt diese Frage eine Übersicht über viele Geschäfte oder über"
    " mehrere Jahre, recherchiere nicht alles selbst, sondern verteile es mit delegate_task auf Sub-Agents, einen pro"
    " Jahr, und fasse ihre Listen mit Quellenangaben zusammen. Sonst gehe wie gewohnt vor.)",
    "gr-subagent": " Verteile die Recherche mit delegate_task auf Sub-Agents, je einen pro Jahr, und fasse dann mit"
    " Quellenangaben zusammen.",
    "web": " Suche dazu im Web.",
    "web-two": "",  # cases_web.json asks for two searches itself
}


def earlier_questions(cases: list[dict], case: dict, n: int) -> list[str]:
    """The questions of the `n` cases before this one (wrapping around): the turns asked first in a multi-turn chat."""
    if not n:
        return []
    at = next(i for i, c in enumerate(cases) if c["id"] == case["id"])
    return [cases[(at - k) % len(cases)]["question"] for k in range(n, 0, -1)]


def suite(
    cases_file: Path,
    mode: str,
    runs: int,
    workers: int,
    tag: str,
    only: str | None,
    model: str | None,
    earlier_turns: int = 0,
) -> None:
    from concurrent.futures import ProcessPoolExecutor

    all_cases = json.loads(cases_file.read_text())
    cases = [c for c in all_cases if re.match(only, c["id"])] if only else all_cases
    auth_token = token()
    jobs = [
        {
            **case,
            "earlier": earlier_questions(all_cases, case, earlier_turns),
            "run": r,
            "mode": mode,
            "tag": tag,
            "token": auth_token,
            "suffix": SUFFIX.get(mode, ""),
            "prefix": PREFIX.get(mode, ""),
            "model": model,
        }
        for r in range(runs)
        for case in cases
    ]
    out = RESULTS / f"{tag}.jsonl"
    rows = []
    with ProcessPoolExecutor(max_workers=workers) as pool, out.open("a") as f:
        for row in pool.map(_suite_job, jobs):
            rows.append(row)
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            print(json.dumps({k: v for k, v in row.items() if k != "tools"}, ensure_ascii=False), flush=True)
    print(summarize(rows, tag))


def summarize(rows: list[dict], tag: str) -> str:
    if rows and all("item_lines" in r for r in rows if "error" not in r) and any("error" not in r for r in rows):
        return summarize_items(rows, tag)
    lines = [
        f"## {tag}",
        "| group | runs | errors | facts | right | wrong | uncited | missing | retrieved | markers right / wrong"
        " | chunks per cited source | removed | delegated | ask_user |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(row["id"].split("-")[0], []).append(row)
    delegated = [r for r in rows if r.get("delegated")]
    extra = [("all delegated", delegated)] if delegated and len(delegated) < len(rows) else []
    for name, group in [*sorted(groups.items()), ("all", rows), *extra]:
        ok = [r for r in group if "error" not in r]
        facts = [f for r in ok for f in r["facts"]]
        shown = [n for r in ok for n in r["chunks_shown"]]

        def pct(k: str, facts: list = facts) -> str:
            return f"{facts.count(k)} ({100 * facts.count(k) // max(len(facts), 1)} %)"

        lines.append(
            f"| {name} | {len(group)} | {len(group) - len(ok)} | {len(facts)} | {pct('right')} | {pct('wrong')}"
            f" | {pct('uncited')} | {pct('missing')} | {sum(r['retrieved'] for r in ok)}/{len(facts)}"
            f" | {sum(r['markers_right'] for r in ok)} / {sum(r['markers_wrong'] for r in ok)}"
            f" | {sum(shown) / len(shown) if shown else 0:.1f} | {sum(r['removed_markers'] for r in ok)}"
            f" | {sum(bool(r['delegated']) for r in ok)}/{len(ok)} | {sum(bool(r['ask_user']) for r in ok)} |"
        )
    return "\n".join(lines)


def summarize_items(rows: list[dict], tag: str) -> str:
    ok = [r for r in rows if "error" not in r]

    def total(k: str) -> int:
        return sum(int(r.get(k, 0) or 0) for r in ok)

    def median(k: str) -> int:
        values = sorted(int(r.get(k, 0) or 0) for r in ok)
        return values[len(values) // 2] if values else 0

    return "\n".join([
        f"## {tag}",
        "| runs | errors | delegated | ask_user | Geschäfte in answer (median) | total reported (median) |"
        " says incomplete | item lines cited | markers right / wrong | main-context tool chars (median) |",
        "|---|---|---|---|---|---|---|---|---|---|",
        f"| {len(rows)} | {len(rows) - len(ok)} | {sum(bool(r['delegated']) for r in ok)} |"
        f" {sum(bool(r['ask_user']) for r in ok)} | {median('unique_items')} | {median('total_reported')} |"
        f" {sum(bool(r.get('says_incomplete')) for r in ok)} | {total('item_lines_cited')}/{total('item_lines')} |"
        f" {total('markers_right')} / {total('markers_wrong')} | {median('parent_tool_chars'):,} |",
    ])


def rescore(cases_file: Path, tags: list[str]) -> None:
    """Score finished runs again from the stored chats (after a scorer or case change)."""
    c = client()
    cases = {case["id"]: case for case in json.loads(cases_file.read_text())}
    for tag in tags:
        path = RESULTS / f"{tag}.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        for row in rows:
            if "error" in row:
                continue
            chat = c.get(f"/api/v1/chats/{row['chat']}").json()["chat"]
            row.update(score(cases[row["id"]], chat_message(chat)))
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
        print(summarize(rows, tag) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_setup = sub.add_parser("setup")
    p_setup.add_argument("--seeded-configs", action="store_true", help="also apply seeder configs/subagents.json")
    p_ask = sub.add_parser("ask")
    p_ask.add_argument("mode", choices=sorted(MODELS))
    p_ask.add_argument("question")
    p_suite = sub.add_parser("suite")
    p_suite.add_argument("cases", type=Path)
    p_suite.add_argument("--mode", choices=sorted(MODELS), required=True)
    p_suite.add_argument("--runs", type=int, default=3)
    p_suite.add_argument("--workers", type=int, default=3)
    p_suite.add_argument("--tag", required=True)
    p_suite.add_argument("--only", help="regex on case ids, e.g. 'm-'")
    p_suite.add_argument("--model", help="another model id than the mode's default")
    p_suite.add_argument(
        "--earlier-turns",
        type=int,
        default=0,
        help="ask the questions of the N cases before each case first, in the same chat; only the last answer is scored",
    )
    p_sum = sub.add_parser("summary")
    p_sum.add_argument("tags", nargs="+")
    p_re = sub.add_parser("rescore")
    p_re.add_argument("cases", type=Path)
    p_re.add_argument("tags", nargs="+")
    args = parser.parse_args()

    RESULTS.mkdir(exist_ok=True)
    if args.cmd == "setup":
        setup(args.seeded_configs)
    elif args.cmd == "ask":
        result = ask(args.question, args.mode, RESULTS / "ask.png")
        message = result.pop("message")
        print(
            json.dumps(
                {
                    **result,
                    "tools": tool_calls(message),
                    "answer": message.get("content"),
                    "sources": [(s["name"], len(s["documents"])) for s in numbered_sources(message)],
                },
                ensure_ascii=False,
                indent=1,
            )
        )
    elif args.cmd == "suite":
        suite(args.cases, args.mode, args.runs, args.workers, args.tag, args.only, args.model, args.earlier_turns)
    elif args.cmd == "summary":
        for tag in args.tags:
            rows = [json.loads(line) for line in (RESULTS / f"{tag}.jsonl").read_text().splitlines() if line.strip()]
            print(summarize(rows, tag) + "\n")
    elif args.cmd == "rescore":
        rescore(args.cases, args.tags)


if __name__ == "__main__":
    main()
