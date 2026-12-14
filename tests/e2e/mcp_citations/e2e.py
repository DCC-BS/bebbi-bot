"""End-to-end check of the MCP citation hook in the real Open WebUI UI (headless Chromium).

    docker compose -p owui-mcpcit -f tests/e2e/mcp_citations/compose.yml up -d
    uv run python tests/e2e/mcp_citations/e2e.py setup              # admin, the four MCP servers, model mcp-citations-test
    uv run --group e2e python tests/e2e/mcp_citations/e2e.py ask "Welche Vorstösse …"      # one chat, prints the result
    uv run --group e2e python tests/e2e/mcp_citations/e2e.py run --runs 3                   # three questions x runs, scored
    uv run python tests/e2e/mcp_citations/e2e.py setup --model-id mcp-citations-test-data-bs --servers data-bs
    uv run --group e2e python tests/e2e/mcp_citations/e2e.py suite tests/e2e/mcp_citations/cases_data_bs.json \\
        --runs 3 --workers 3 --tag databs-sysTrue        # 50 cases x 3 on the model with only that server, table
    uv run python tests/e2e/mcp_citations/e2e.py summary databs-sysTrue databs-sysFalse
    docker compose -p owui-mcpcit -f tests/e2e/mcp_citations/compose.yml down -v

`ask` types the question into the chat input like a user, waits for the answer, reloads the chat and saves a
screenshot. It prints the tool calls, the sources numbered the way the UI numbers them (unique `metadata.source`), the
`[n]` markers in the answer and the citation buttons the page shows. `run` asks one question per server (Grosser Rat,
opencaselaw, Statistikportal) `--runs` times and scores each `[n]`: right if the number, docket or article in the
source's label appears in the same line of the answer (or the line before). Indicator and dataset labels carry no
number, so those markers count as "unverified" and need a look at the answer.

Needs the vLLM of ~/code/deep-research-evaluation (`docker compose --profile llm up -d`, network dr-eval) and network
access to the MCP servers. Test account only: generated on the first `setup`, kept in results/creds.json (gitignored).
Compare RAG_SYSTEM_CONTEXT=True (production) with False by recreating open-webui with that variable.
"""

import argparse
import contextlib
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
RESULTS = HERE / "results"
BASE = os.environ.get("OWUI_BASE_URL", "http://localhost:18360")
MODEL = "mcp-citations-test"

SERVERS = {
    "opencaselaw": ("https://mcp.opencaselaw.ch", "OpenCaseLaw"),
    "data-bs": ("https://mcp.data.bs.ch/mcp", "OGD Datenportal"),
    "grossrat": ("https://mcp-grosserrat.statistik.bs.ch/mcp", "Grosser Rat Geschäfte"),
    "statistik": ("https://mcp.statistik.bs.ch/mcp", "Statistikportal BS"),
}

QUESTIONS = {
    "grossrat": "Welche Vorstösse zum Stadtklima gab es im Grossen Rat Basel-Stadt seit 2023? "
    "Nenne die fünf wichtigsten mit Nummer und Status.",
    "recht": "Kann ein Mieter in Basel-Stadt den Anfangsmietzins anfechten? "
    "Welche Gesetzesartikel und Gerichtsentscheide sind massgebend?",
    "statistik": "Wie hat sich die Leerwohnungsquote in Basel-Stadt in den letzten Jahren entwickelt? "
    "Welche Daten gibt es dazu?",
}


def creds() -> dict:
    path = RESULTS / "creds.json"
    if not path.exists():
        RESULTS.mkdir(exist_ok=True)
        path.write_text(
            json.dumps({"email": "admin@mcpcit.test", "password": secrets.token_urlsafe(18), "name": "E2E Admin"})
        )
    return json.loads(path.read_text())


def client() -> httpx.Client:
    c = httpx.Client(base_url=BASE, timeout=60)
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


def seeded_tool_filter(server_id: str) -> dict:
    """The tool filter of the seeded connection (seeder/content/tool-servers/<id>.json), as production has it."""
    for path in (REPO / "seeder/content/tool-servers").glob("*.json"):
        doc = json.loads(path.read_text())
        for conn in doc if isinstance(doc, list) else [doc]:
            if (conn.get("info") or {}).get("id") == server_id:
                value = (conn.get("config") or {}).get("function_name_filter_list")
                return {"function_name_filter_list": value} if value else {}
    return {}


def setup(base_model: str, model_id: str = MODEL, servers: list[str] | None = None) -> None:
    c = client()
    connections = [
        {
            "type": "mcp",
            "url": url,
            "path": "openapi.json",
            "spec_type": "url",
            "spec": "",
            "auth_type": "none",
            "key": "",
            "info": {"id": sid, "name": name, "description": name},
            "config": {
                "enable": True,
                "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}],
                **seeded_tool_filter(sid),
            },
        }
        for sid, (url, name) in SERVERS.items()
    ]
    c.post("/api/v1/configs/tool_servers", json={"TOOL_SERVER_CONNECTIONS": connections}).raise_for_status()

    # The seeded Bebbi Bot (system prompt, native function calling, thinking switch), with the MCP servers as tools.
    seeded = json.loads((REPO / "seeder/content/models" / f"{base_model}.json").read_text())
    seeded = seeded if isinstance(seeded, dict) else seeded[0]
    servers = servers or list(SERVERS)
    model = {
        "id": model_id,
        "name": f"MCP Citations Test ({', '.join(servers)})",
        "base_model_id": "gemma-4-31b",
        "params": {
            k: seeded["params"][k] for k in ("system", "function_calling", "custom_params") if k in seeded["params"]
        },
        "meta": {
            "description": f"{seeded['name']} + MCP: {', '.join(servers)}",
            "capabilities": {**seeded["meta"]["capabilities"], "builtin_tools": False, "code_interpreter": False},
            "toolIds": [f"server:mcp:{sid}" for sid in servers],
        },
        "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}],
        "is_active": True,
    }
    if c.post("/api/v1/models/create", json=model).status_code >= 400:
        c.post(f"/api/v1/models/model/update?id={model_id}", json=model).raise_for_status()
    install_cleanup_filter(c)
    print(
        f"seeded: tool servers {', '.join(SERVERS)}; model {model_id} (MCP {', '.join(servers)}) from {base_model};"
        " filter citation_cleanup"
    )


def install_cleanup_filter(c: httpx.Client) -> None:
    """The seeded citation_cleanup filter (seeder/content/functions/), active and global, as production has it."""
    fid = "citation_cleanup"
    content = (REPO / "seeder/content/functions" / f"{fid}.py").read_text()
    form = {"id": fid, "name": "Quellennummern bereinigen", "content": content, "meta": {"description": "e2e"}}
    if c.get(f"/api/v1/functions/id/{fid}").status_code == 200:
        c.post(f"/api/v1/functions/id/{fid}/update", json=form).raise_for_status()
    else:
        c.post("/api/v1/functions/create", json=form).raise_for_status()
    current = c.get(f"/api/v1/functions/id/{fid}").json()
    if not current.get("is_active"):
        c.post(f"/api/v1/functions/id/{fid}/toggle").raise_for_status()
    if not current.get("is_global"):
        c.post(f"/api/v1/functions/id/{fid}/toggle/global").raise_for_status()


def numbered_sources(message: dict) -> list[tuple[str, str]]:
    """(url, name) in the order the UI numbers them: unique metadata.source over all sources."""
    out: list[tuple[str, str]] = []
    for source in message.get("sources", []):
        for meta in source.get("metadata", []):
            key = meta.get("source") or (source.get("source") or {}).get("id")
            if key not in [u for u, _ in out]:
                out.append((str(key), meta.get("name") or ""))
    return out


def markers(text: str) -> list[tuple[int, int]]:
    """(line index, n) for every [n] and [n, m] in the text."""
    found = []
    for i, line in enumerate(text.split("\n")):
        for group in re.findall(r"\[([\d,\s]+)\]", line):
            found.extend((i, int(n)) for n in re.split(r"[,\s]+", group) if n)
    return found


def token() -> str:
    """One sign-in for a whole suite: Open WebUI allows 15 sign-ins per 3 minutes and account (routers/auths.py)."""
    return str(client().headers["Authorization"]).removeprefix("Bearer ")


def ask(question: str, screenshot: Path, model: str = MODEL, auth_token: str | None = None) -> dict:
    from playwright.sync_api import sync_playwright

    auth_token = auth_token or token()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 1600})
        # The UI reads its session from localStorage.token: set it before the app starts, no sign-in form.
        page.add_init_script(f"window.localStorage.setItem('token', {json.dumps(auth_token)})")
        api = {"Authorization": f"Bearer {auth_token}"}

        page.goto(f"{BASE}/?model={model}")
        page.wait_for_selector("#chat-input")
        with contextlib.suppress(Exception):  # the changelog dialog of a fresh account covers the input
            page.get_by_text("Okay, Let's Go!").first.click(timeout=5000)
        page.locator("#chat-input").click()
        page.keyboard.type(question)
        page.keyboard.press("Enter")
        page.wait_for_url(re.compile(r".*/c/.+"), timeout=60_000)
        chat_id = page.url.rsplit("/c/", 1)[1]

        deadline = time.time() + 600
        while True:
            chat = page.request.get(f"{BASE}/api/v1/chats/{chat_id}", headers=api).json()["chat"]
            last = chat["history"]["messages"][chat["history"]["currentId"]]
            if last.get("role") == "assistant" and last.get("done"):
                break
            if time.time() > deadline:
                raise TimeoutError(f"no answer after 10 minutes (chat {chat_id})")
            time.sleep(3)

        page.reload()
        page.wait_for_timeout(4000)
        # The outlet filters (citation_cleanup) run after "done"; the frontend saves their text a moment later.
        chat = page.request.get(f"{BASE}/api/v1/chats/{chat_id}", headers=api).json()["chat"]
        last = chat["history"]["messages"][chat["history"]["currentId"]]
        page.screenshot(path=str(screenshot), full_page=True)
        buttons = page.evaluate(
            """() => [...document.querySelectorAll('#response-content-container button, .chat-assistant button')]
                .map(b => b.innerText.trim()).filter(t => t && t.length < 160)"""
        )
        browser.close()

    sources = numbered_sources(last)
    content = last.get("content", "")
    return {
        "chat_id": chat_id,
        "tool_calls": [o.get("name") for o in last.get("output") or [] if o.get("type") == "function_call"],
        "sources": [f"[{n}] {name} | {url}" for n, (url, name) in enumerate(sources, 1)],
        "cited": sorted({n for _, n in markers(content)}),
        # citation_cleanup changed the answer: the frontend keeps the model's text as originalContent
        "removed_markers": len(markers(last.get("originalContent") or "")) - len(markers(content))
        if last.get("originalContent")
        else 0,
        "buttons": buttons[:60],
        "answer": content,
        "screenshot": str(screenshot),
    }


KEY_PATTERNS = (
    r"(\d{2}\.\d{4}(?:\.\d{2})?)",  # Grosser Rat: Geschäft 23.5544, document 23.5544.02
    r"(\d+[A-Z][_ ]\d+/\d{4}|[A-Z]{1,3}\.\d{4}\.\d+)",  # dockets 4A_183/2020, ZB.2019.6
    r"((?:BGE )?\d{2,3} (?:Ia|Ib|II|III|IV|V|I) \d+)",  # BGE 142 III 442
    r"(Art\. \d+[a-z]* [A-ZÄÖÜ][A-Za-zÄÖÜäöü]+)",  # Art. 271 OR
)


def label_key(name: str) -> tuple[int, str] | None:
    """(pattern, key): the part of a label an answer repeats (GR number, docket, BGE, article); None for titles."""
    for k, pattern in enumerate(KEY_PATTERNS):
        m = re.search(pattern, name)
        if m:
            return k, m.group(1).removeprefix("BGE ")
    return None


def title_words(name: str) -> set[str]:
    """Distinctive words of a label without a number (datasets, indicators, facet values)."""
    title = name.split(" · ", 1)[-1]
    return {w.lower() for w in re.findall(r"[\wÄÖÜäöüß-]{6,}", title)} - {"basel-stadt", "katalog", "datensatz"}


def score(result: dict) -> dict:
    """Each [n], by what the answer line says next to it:

    right: the cited source's number (GR number, docket, BGE, article) is in the line or the line before;
    wrong: the line names another number of the same kind and not the source's (or [n] has no source);
    plausible: the source has no number, but a word of its title is there;
    unverified: nothing to compare: content cited to its document (a Stellungnahme, a dataset) without its name.
    """
    names = [s.split("] ", 1)[1].rsplit(" | ", 1)[0] for s in result["sources"]]
    lines = result["answer"].split("\n")
    counts = {"right": 0, "plausible": 0, "wrong": 0, "unverified": 0}
    for i, n in markers(result["answer"]):
        if not 0 < n <= len(names):
            counts["wrong"] += 1
            continue
        near = lines[i] + " " + (lines[i - 1] if i else "")
        key = label_key(names[n - 1])
        if key is not None:
            pattern, value = key
            in_line = {m.removeprefix("BGE ") for m in re.findall(KEY_PATTERNS[pattern], near)}
            # 23.5544 also matches the document 23.5544.02 of the same business item, and vice versa
            if any(v == value or v.startswith(value + ".") or value.startswith(v + ".") for v in in_line):
                counts["right"] += 1
            elif in_line:
                counts["wrong"] += 1
            else:
                counts["unverified"] += 1
        elif any(w[:7] in near.lower() for w in title_words(names[n - 1])):  # stem: "Statistisches"/"Statistische"
            counts["plausible"] += 1
        else:
            counts["unverified"] += 1
    return counts


def expected(case: dict) -> list[list[str]]:
    """The tools a case needs: each entry is a list of alternatives (one of them must be called)."""
    raw = case.get("expect") or [case["tool"]]
    return [entry if isinstance(entry, list) else [entry] for entry in raw]


def _suite_job(job: dict) -> dict:
    """One case, one run (runs in a worker process: each has its own browser)."""
    head = {"id": job["id"], "group": job.get("group") or job.get("tool"), "run": job["run"]}
    try:
        result = ask(
            job["question"], RESULTS / f"{job['tag']}-{job['id']}-{job['run']}.png", job["model"], job["token"]
        )
    except Exception as e:  # a timeout or a page error is a result of the run, not a crash of the suite
        return {**head, "error": f"{type(e).__name__}: {e}"[:300]}
    # Tool names come as "<server id>_<tool>"; compare the tool part.
    called = {
        t.split("_", 1)[1] if job["server"] and t.startswith(f"{job['server']}_") else t for t in result["tool_calls"]
    }
    needed = expected(job)
    return {
        **head,
        "tools": result["tool_calls"],
        "no_tool_call": not result["tool_calls"],  # usually the MCP server was down (Open WebUI then offers no tools)
        "expected_called": sum(any(t in called for t in alternatives) for alternatives in needed),
        "expected_total": len(needed),
        "sources": len(result["sources"]),
        "cited": result["cited"],
        "removed_markers": result["removed_markers"],
        **score(result),
        "chat": result["chat_id"],
    }


def suite(cases_file: Path, runs: int, workers: int, model: str | None, tag: str) -> None:
    from concurrent.futures import ProcessPoolExecutor

    spec = json.loads(cases_file.read_text())
    server = spec.get("server", "")
    model = model or f"{MODEL}-{server}"  # e2e.py setup --model-id mcp-citations-test-<server> --servers <server>
    auth_token = token()
    jobs = [
        {**case, "run": r, "model": model, "tag": tag, "token": auth_token, "server": server}
        for r in range(runs)
        for case in spec["cases"]
    ]
    out = RESULTS / f"{tag}.jsonl"
    rows = []
    with ProcessPoolExecutor(max_workers=workers) as pool, out.open("a") as f:
        for row in pool.map(_suite_job, jobs):
            rows.append(row)
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            print(json.dumps(row, ensure_ascii=False), flush=True)
    print(summarize(rows, tag))


def summarize(rows: list[dict], tag: str) -> str:
    """Per group: needed tools called, answers with sources, answers with [n], marker checks."""
    lines = [
        f"## {tag}",
        "| group | runs | errors | no tool call | all needed tools called | answers with sources"
        " | with [n] (of those with sources) | markers right | plausible | unverified | wrong |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(row.get("group") or row.get("tool") or "?", []).append(row)
    for name, group in [*groups.items(), ("all", rows)]:
        ok = [r for r in group if "error" not in r]
        all_needed = sum(
            r.get("expected_called", r.get("expected_tool_called", 0)) == r.get("expected_total", 1) for r in ok
        )
        with_sources = [r for r in ok if r["sources"]]
        cited_with_sources = [r for r in with_sources if r["cited"]]
        lines.append(
            f"| {name} | {len(group)} | {len(group) - len(ok)} | {sum(not r.get('tools') for r in ok)} | {all_needed}/{len(ok)}"
            f" | {len(with_sources)}/{len(ok)} | {len(cited_with_sources)}/{len(with_sources)}"
            f" | {sum(r['right'] for r in ok)} | {sum(r['plausible'] for r in ok)} | {sum(r['unverified'] for r in ok)}"
            f" | {sum(r['wrong'] for r in ok)} |"
        )
    return "\n".join(lines)


def rescore(tags: list[str]) -> None:
    """Score finished runs again from the stored chats (the chats stay in the stack's database)."""
    c = client()
    for tag in tags:
        path = RESULTS / f"{tag}.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        for row in rows:
            if "error" in row:
                continue
            chat = c.get(f"/api/v1/chats/{row['chat']}").json()["chat"]
            last = chat["history"]["messages"][chat["history"]["currentId"]]
            sources = numbered_sources(last)
            result = {
                "sources": [f"[{n}] {name} | {url}" for n, (url, name) in enumerate(sources, 1)],
                "answer": last.get("content", ""),
            }
            row.update(score(result))
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
        print(summarize(rows, tag) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_setup = sub.add_parser("setup")
    p_setup.add_argument(
        "--base-model", default="default", help="seeder/content/models/<name>.json (default_thinking: thinking on)"
    )
    p_setup.add_argument("--model-id", default=MODEL)
    p_setup.add_argument("--servers", default=",".join(SERVERS), help="MCP servers the model gets as tools")
    p_suite = sub.add_parser("suite", help="a case file (cases_*.json), several runs, in parallel")
    p_suite.add_argument("cases", type=Path)
    p_suite.add_argument("--runs", type=int, default=3)
    p_suite.add_argument("--workers", type=int, default=3)
    p_suite.add_argument("--model", default=None, help="default: mcp-citations-test-<server of the case file>")
    p_suite.add_argument("--tag", required=True)
    p_re = sub.add_parser("rescore", help="score finished runs again from the stored chats (after a scorer change)")
    p_re.add_argument("tags", nargs="+")
    p_sum = sub.add_parser("summary", help="the table of a finished suite run (results/<tag>.jsonl)")
    p_sum.add_argument("tags", nargs="+")
    p_ask = sub.add_parser("ask")
    p_ask.add_argument("question")
    p_run = sub.add_parser("run")
    p_run.add_argument("--runs", type=int, default=3)
    p_run.add_argument("--tag", default=os.environ.get("RAG_SYSTEM_CONTEXT", "run"))
    args = parser.parse_args()

    RESULTS.mkdir(exist_ok=True)
    if args.cmd == "setup":
        setup(args.base_model, args.model_id, args.servers.split(","))
    elif args.cmd == "suite":
        suite(args.cases, args.runs, args.workers, args.model, args.tag)
    elif args.cmd == "rescore":
        rescore(args.tags)
    elif args.cmd == "summary":
        for tag in args.tags:
            rows = [json.loads(line) for line in (RESULTS / f"{tag}.jsonl").read_text().splitlines() if line.strip()]
            print(summarize(rows, tag) + "\n")
    elif args.cmd == "ask":
        result = ask(args.question, RESULTS / "ask.png")
        print(json.dumps({**result, **score(result)}, ensure_ascii=False, indent=1))
    elif args.cmd == "run":
        summary = []
        for name, question in QUESTIONS.items():
            rows: list[dict[str, Any]] = []
            for i in range(args.runs):
                result = ask(question, RESULTS / f"{args.tag}-{name}-{i}.png")
                row = {
                    "question": name,
                    "run": i,
                    "tools": result["tool_calls"],
                    "sources": len(result["sources"]),
                    "cited": result["cited"],
                    **score(result),
                    "chat": result["chat_id"],
                }
                rows.append(row)
                print(json.dumps(row, ensure_ascii=False), flush=True)
            summary.append(
                f"{name}: {sum(1 for r in rows if r['cited'])}/{len(rows)} answers with [n]; markers right {sum(r['right'] for r in rows)},"
                f" wrong {sum(r['wrong'] for r in rows)}, unverified {sum(r['unverified'] for r in rows)}"
            )
        print("\n".join(summary))


if __name__ == "__main__":
    main()
