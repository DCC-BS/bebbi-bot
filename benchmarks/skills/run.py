# ruff: noqa: C901, S310  (server handler and CLI entry points are long but flat; URLs are configured)
"""Run the skills benchmark against a local Open WebUI stack.

    uv run python -m benchmarks.skills.run --start --env-file ~/code/bebbi-deep-research/.env --runs 3
    uv run python -m benchmarks.skills.run --start --mode ideal --runs 1     # smoke run, mock model
    uv run python -m benchmarks.skills.run --out <folder> --rescore         # re-run the checks only

--start brings the docker compose stack up (project owui-skills, port 18132), seeds it with the repo's
seeder and creates the benchmark's skills, tools and models. Without it the stack must already run.
The model endpoint comes from RA_LLM_BASE_URL and RA_LLM_API_KEY in --env-file (or the environment);
the key is passed to the gateway container and never printed. Output goes to results/<timestamp>/.
"""

import argparse
import dataclasses
import json
import os
import statistics
import time
import traceback
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

from benchmarks.skills import (
    checks as c,
    fixtures,
    pyodide_prompt,
    stack,
    xlsx,
)
from benchmarks.skills.client import Client, attached, calls, normalized_calls
from benchmarks.skills.scenarios import ACTIVE, SCENARIOS, Scenario, expected_dates

HERE = Path(__file__).parent
GATEWAY = f"http://localhost:{stack.GATEWAY_PORT}"
BASE = f"http://localhost:{stack.PORT}"
GROUPS = [
    "discover",
    "attached",
    "long",
    "authoring",
    "toolsearch",
    "conv",
    "analyse",
    "xlsx",
    "clarify",
    "clear",
    "calc",
    "office",
    "display",
]


def read_env(path: Path | None) -> dict:
    """RA_LLM_BASE_URL and RA_LLM_API_KEY from an env file or the environment; nothing else is read."""
    values = {k: os.environ[k] for k in ("RA_LLM_BASE_URL", "RA_LLM_API_KEY") if k in os.environ}
    if path and path.exists():
        for line in path.read_text().splitlines():
            key, _, value = line.partition("=")
            if key.strip() in ("RA_LLM_BASE_URL", "RA_LLM_API_KEY"):
                values.setdefault(key.strip(), value.strip().strip("\"'"))
    return values


def gateway_models() -> list | None:
    """Model ids the endpoint serves, asked through the gateway; None when it cannot be reached."""
    for _ in range(30):
        try:
            return [m["id"] for m in gateway_get("/v1/models")["data"]]
        except (OSError, ValueError, KeyError):
            time.sleep(2)
    return None


def gateway_get(path: str):
    return json.loads(urllib.request.urlopen(GATEWAY + path, timeout=30).read())


def gateway_post(path: str, body: dict):
    req = urllib.request.Request(GATEWAY + path, data=json.dumps(body).encode(), method="POST")
    return json.loads(urllib.request.urlopen(req, timeout=30).read())


def evaluate(scenario: Scenario, run: c.Run) -> list:
    results = []
    for check in scenario.checks:
        try:
            passed, error = bool(check(run)), ""
        except Exception as e:  # a check that cannot run fails
            passed, error = False, f"{type(e).__name__}: {e}"
        results.append((check.__name__, passed, error))
    return results


def info_results(scenario: Scenario, run: c.Run) -> dict:
    """Checks that are reported but do not decide pass or fail."""
    out = {}
    for check in scenario.info:
        try:
            out[check.__name__] = bool(check(run))
        except Exception:  # an info check that cannot run counts as no
            out[check.__name__] = False
    return out


def metrics(run: c.Run, scenario: Scenario | None = None) -> dict:
    first = run.first_chat
    names = [x[0] for x in run.calls]
    strategy = (
        "grep"
        if "grep_skill_files" in names
        else "paging"
        if any(run.args(x).get("offset") for x in run.named("read_skill_file"))
        else "none"
    )
    return {
        "requests": len(run.requests),
        "first_request_chars": first.get("messages_chars", 0) + first.get("tools_chars", 0),
        "system_chars": len(first.get("system", "")),
        "tools_chars": first.get("tools_chars", 0),
        "tools_offered": len(first.get("tools", [])),
        "search_tools_calls": names.count("search_tools"),
        "call_tool_calls": sum(1 for x in run.raw_calls if x[0] in ("call_tool", "tool:call_tool")),
        "skill_strategy": strategy,
        "first_try": bool(scenario and scenario.first_try and c.first_try(scenario.first_try)(run)),
    }


def run_scenario(scenario: Scenario, clients: dict, fixtures_dir: Path, folder: Path) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    client = clients["user" if scenario.as_user else "admin"]
    since = len(gateway_get("/__log"))
    files = [client.upload(fixtures_dir / scenario.file)] if scenario.file else []
    if scenario.file:  # the code interpreter stand-in reads the upload from /mnt/uploads
        urllib.request.urlopen(
            urllib.request.Request(
                f"{GATEWAY}/__upload/{scenario.file}", data=(fixtures_dir / scenario.file).read_bytes(), method="PUT"
            ),
            timeout=60,
        )
    for skill_id in scenario.cleanup_skills:
        clients["admin"].api("DELETE", f"/api/v1/skills/id/{skill_id}/delete", ok_codes=(404, 401, 400))
    message = client.send_chat(
        scenario.prompt, files, model=scenario.model, skill_ids=scenario.skill_ids, features=scenario.features
    )
    returned = [client.download(file_id, folder / name) for file_id, name in attached(message)]
    requests = gateway_get(f"/__log?since={since}")
    raw = calls(message)
    if scenario.followup:
        extras_followup = xlsx.send_followup(client, message, scenario.prompt, scenario.followup, scenario.model)
    extras = {
        "followup_answer": extras_followup if scenario.followup else "",
        "expected_dates": expected_dates(45) if "date" in scenario.id else [],
    }
    for skill_id in scenario.cleanup_skills:
        found = clients["admin"].api("GET", f"/api/v1/skills/id/{skill_id}", ok_codes=(404, 401, 400))
        extras["created_skill"] = found or None
        if found:
            clients["admin"].api("DELETE", f"/api/v1/skills/id/{skill_id}/delete")
    run = c.Run(
        calls=normalized_calls(raw),
        answer=message.get("content") or "",
        requests=requests,
        seconds=message.get("seconds", 0),
        raw_calls=raw,
        extras=extras,
        files=returned,
    )
    record = finish(scenario, run)
    record["files"] = [f.name for f in returned]
    record["timed_out"] = bool(message.get("timed_out"))
    record["chat_id"] = message.get("chat_id")
    record["trace"] = [{"tool": n, "arguments": a, "result": r[:3000]} for n, a, r in raw]
    record["extras"] = extras
    (folder / "record.json").write_text(json.dumps(record, ensure_ascii=False, indent=1))
    (folder / "requests.json").write_text(json.dumps(requests, ensure_ascii=False, indent=1))
    return record


def finish(scenario: Scenario, run: c.Run) -> dict:
    results = evaluate(scenario, run)
    return {
        "scenario": scenario.id,
        "group": scenario.group,
        "passed": all(p for _n, p, _e in results),
        "checks": [{"name": n, "passed": p, "error": e} for n, p, e in results],
        "seconds": run.seconds,
        "tool_calls": dict(Counter(n for n, _a, _r in run.raw_calls)),
        "answer": run.answer,
        "metrics": metrics(run, scenario),
        "info": info_results(scenario, run),
    }


def rescore(out: Path) -> list:
    """Re-run the checks on saved traces and requests."""
    records = []
    for path in sorted(out.glob("run*/*/record.json")):
        record = json.loads(path.read_text())
        scenario = SCENARIOS[record["scenario"]]
        raw = [(t["tool"], t["arguments"], t["result"]) for t in record.get("trace", [])]
        run = c.Run(
            calls=normalized_calls(raw),
            answer=record.get("answer", ""),
            requests=json.loads((path.parent / "requests.json").read_text()),
            seconds=record.get("seconds", 0),
            raw_calls=raw,
            extras=record.get("extras", {}),
            files=[path.parent / name for name in record.get("files", [])],
        )
        record.update({k: v for k, v in finish(scenario, run).items() if k in ("passed", "checks", "metrics", "info")})
        path.write_text(json.dumps(record, ensure_ascii=False, indent=1))
        records.append(record)
    return records


def first_try_rate(rs: list) -> str:
    tried = [r for r in rs if SCENARIOS[r["scenario"]].first_try]
    return f"{sum(r['metrics'].get('first_try', False) for r in tried)}/{len(tried)}" if tried else ""


def rate(rs: list) -> str:
    return f"{sum(r['passed'] for r in rs)}/{len(rs)}"


def report(records: list, mode: str, model: str) -> str:
    by = {}
    for r in records:
        by.setdefault(r["scenario"], []).append(r)
    runs = max(len(v) for v in by.values())
    lines = [f"# Skills benchmark: {model}", ""]
    if mode != "proxy":
        lines += [
            f"**MOCK RUN ({mode}).** A scripted stand-in answered, not a model. This shows that the harness, checks and report work; it says nothing about Gemma.",
            "",
        ]
    lines += [
        f"{len(by)} scenarios, {runs} run(s) each, {time.strftime('%Y-%m-%d %H:%M')}.",
        "",
        "| Group | Passed |",
        "|---|---|",
    ]
    for g in GROUPS:
        rs = [r for r in records if r["group"] == g]
        if rs:
            lines.append(f"| {g} | {rate(rs)} |")
    lines.append(f"| **all** | **{rate(records)}** |")
    lines += [
        "",
        "## Scenarios",
        "",
        "| Scenario | Passed | Failed checks (count over runs) | First try | Info | Median s | Tools used | Skill strategy |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for sid, rs in by.items():
        failed = Counter(x["name"] for r in rs for x in r["checks"] if not x["passed"])
        tools = Counter(k for r in rs for k in r["tool_calls"] if k not in ("create_tasks", "update_task"))
        strategy = Counter(r["metrics"]["skill_strategy"] for r in rs)
        first = f"{sum(r['metrics'].get('first_try', False) for r in rs)}/{len(rs)}" if SCENARIOS[sid].first_try else ""
        infos = Counter(n for r in rs for n, v in (r.get("info") or {}).items() if v)
        info_text = "; ".join(
            f"{n}: {infos[n]}/{len(rs)}" for n in sorted({n for r in rs for n in (r.get("info") or {})})
        )
        lines.append(
            f"| {sid} | {rate(rs)} | {'; '.join(f'{n} ({k})' for n, k in failed.items())} | {first} | {info_text} | {statistics.median(r['seconds'] for r in rs):.0f} | "
            f"{', '.join(f'{k} {v}' for k, v in sorted(tools.items()))} | {', '.join(f'{k} {v}' for k, v in strategy.items() if SCENARIOS[sid].group == 'long')} |"
        )
    # clarify, clear and calc: the rate of each check over all runs
    for group in ("clarify", "clear", "calc"):
        rs = [r for r in records if r["group"] == group]
        if not rs:
            continue
        lines += ["", f"## {group}: rate per check", "", "| Check | Passed |", "|---|---|"]
        key = (
            (lambda n: "result correct" if n.startswith(("result", "answer")) else n.split(":")[0])
            if group == "calc"
            else str
        )
        checks = [(key(x["name"]), x["passed"]) for r in rs for x in r["checks"]]
        for name in sorted({n for n, _ in checks}):
            hits = [p for n, p in checks if n == name]
            lines.append(f"| {name} | {sum(hits)}/{len(hits)} |")
    # office (0.12.4): office tasks and requests without office need, separately per variant
    rs = [r for r in records if r["group"] == "office"]
    if rs:
        lines += [
            "",
            "## office: tasks and no-office requests by variant",
            "",
            "| Variant | Office tasks passed | First try ok | Skill loaded by the model | Skill file read (merged) | No-office passed | Office tools offered without need | Size at start, office tasks | Size at start, no-office |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        variants = {}
        for r in rs:
            variant = r["scenario"].removeprefix("o-").rsplit("-create-", 1)[0]
            for sep in ("-edit-", "-analyse-", "-none-"):
                variant = variant.split(sep)[0]
            variants.setdefault(variant, []).append(r)
        for name, vs in variants.items():
            tasks = [r for r in vs if "-none-" not in r["scenario"]]
            none = [r for r in vs if "-none-" in r["scenario"]]
            loaded = sum(
                any(v for n, v in (r.get("info") or {}).items() if n.endswith("loaded by the model")) for r in tasks
            )
            offered = sum(not (r.get("info") or {}).get("not offered: create_docx", True) for r in none)
            file_read = sum(
                any(v for n, v in (r.get("info") or {}).items() if n.endswith(f".md of {fixtures.MERGED_ID} read"))
                for r in tasks
            )
            merged = any(f".md of {fixtures.MERGED_ID} read" in n for r in tasks for n in (r.get("info") or {}))
            size = lambda xs: f"{statistics.mean(x['metrics']['first_request_chars'] for x in xs):.0f}" if xs else ""
            lines.append(
                f"| {name} | {rate(tasks)} | {first_try_rate(tasks)} | {loaded}/{len(tasks)} | "
                f"{f'{file_read}/{len(tasks)}' if merged else '—'} | {rate(none)} | {offered}/{len(none)} | {size(tasks)} | {size(none)} |"
            )
    # display_file (0.12.5): knowledge questions with and without the tool, show requests
    rs = [r for r in records if r["group"] == "display"]
    if rs:
        facts = [r for r in rs if "-fact-" in r["scenario"]]
        shows = [r for r in rs if "-show-" in r["scenario"]]
        lines += ["", "## display: display_file (Open WebUI 0.12.5)", ""]
        lines += [
            "| Arm | Knowledge questions passed | Cited with [n] | display_file called | Requests per run | Median s |",
            "|---|---|---|---|---|---|",
        ]
        for arm in ("on", "off"):
            xs = [r for r in facts if r["scenario"].endswith(f"-{arm}")]
            if xs:
                called = sum("display_file" in r["tool_calls"] for r in xs)
                cited = sum((r.get("info") or {}).get("answer has a [n] citation", False) for r in xs)
                lines.append(
                    f"| display_file {'offered' if arm == 'on' else 'removed'} | {rate(xs)} | {cited}/{len(xs)} | {called}/{len(xs)} | "
                    f"{statistics.mean(r['metrics']['requests'] for r in xs):.1f} | {statistics.median(r['seconds'] for r in xs):.0f} |"
                )
        if shows:
            lines += [
                "",
                "| Show request | Passed | display_file called | Failed display_file calls | Tools used |",
                "|---|---|---|---|---|",
            ]
            for sid in dict.fromkeys(r["scenario"] for r in shows):
                xs = [r for r in shows if r["scenario"] == sid]
                tools = Counter(k for r in xs for k in r["tool_calls"])
                bad = sum(
                    1
                    for r in xs
                    for t in r.get("trace", [])
                    if t["tool"] == "display_file" and '"exists":false' in t["result"].replace(" ", "")
                )
                lines.append(
                    f"| {sid} | {rate(xs)} | {sum('display_file' in r['tool_calls'] for r in xs)}/{len(xs)} | {bad} | "
                    f"{', '.join(f'{k} {v}' for k, v in sorted(tools.items()))} |"
                )
    # tool search and conversion: pass rate and request size per variant
    for group, key in (
        ("toolsearch", lambda s: "on" if SCENARIOS[s].tool_search else "off"),
        ("conv", lambda s: s.split("-create-")[0].split("-edit-")[0].removeprefix("conv-")),
        ("analyse", lambda s: SCENARIOS[s].model),
        (
            "office",
            lambda s: (
                s.removeprefix("o-").split("-create-")[0].split("-edit-")[0].split("-analyse-")[0].split("-none-")[0]
            ),
        ),
    ):
        rs = [r for r in records if r["group"] == group]
        if not rs:
            continue
        lines += [
            "",
            f"## {group}: by variant",
            "",
            "| Variant | Passed | First try ok | Requests per run | Request size at start (chars) | of which tool definitions | search_tools calls |",
            "|---|---|---|---|---|---|---|",
        ]
        variants = {}
        for r in rs:
            variants.setdefault(key(r["scenario"]), []).append(r)
        for name, vs in sorted(variants.items()):
            m = [r["metrics"] for r in vs]
            lines.append(
                f"| {name} | {rate(vs)} | {first_try_rate(vs)} | {statistics.mean(x['requests'] for x in m):.1f} | {statistics.mean(x['first_request_chars'] for x in m):.0f} | "
                f"{statistics.mean(x['tools_chars'] for x in m):.0f} | {sum(x['search_tools_calls'] for x in m)} |"
            )
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--start", action="store_true", help="bring up the stack, seed it and create the benchmark content")
    p.add_argument(
        "--mode",
        choices=["proxy", "ideal", "lazy", "sloppy"],
        default="proxy",
        help="proxy = the real endpoint; ideal/lazy = mock model for the smoke run",
    )
    p.add_argument(
        "--env-file", type=Path, default=None, help="env file with RA_LLM_BASE_URL and RA_LLM_API_KEY (metered gateway)"
    )
    p.add_argument(
        "--upstream", default="http://vllm-gemma:8000/v1", help="model endpoint as the gateway container sees it"
    )
    p.add_argument(
        "--image",
        default="",
        help="Open WebUI image (default: our patched image open-webui:v0.13.5-kdkp-local; the seeded office tools need its kdkp_office)",
    )
    p.add_argument("--endpoint-model", default="", help="model id at the endpoint (default: the first one it lists)")
    p.add_argument("--data", type=Path, default=Path(os.environ.get("OWUI_SKILLS_DATA", HERE / "stack" / "data")))
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--only", nargs="*", default=[], help="scenario ids or prefixes, or group names")
    p.add_argument("--model", default="", help="run the selected scenarios on this model instead of their own")
    p.add_argument("--out", type=Path, default=HERE / "results" / time.strftime("%Y%m%d-%H%M%S"))
    p.add_argument("--rescore", action="store_true")
    p.add_argument("--no-seed", action="store_true")
    args = p.parse_args()

    if args.rescore:
        records = rescore(args.out)
        (args.out / "results.json").write_text(json.dumps(records, ensure_ascii=False, indent=1))
        (args.out / "report.md").write_text(report(records, "rescored", "?"))
        print(f"Report: {args.out / 'report.md'}")
        return

    model_id = args.endpoint_model or "Gemma/Gemma-4-31B"
    env = read_env(args.env_file) if args.env_file else {}
    upstream = env.get("RA_LLM_BASE_URL") or args.upstream
    gateway_env = {
        "GATEWAY_MODE": args.mode,
        "GATEWAY_MODEL": model_id,
        "GATEWAY_UPSTREAM": upstream if args.mode == "proxy" else "",
        "GATEWAY_KEY": env.get("RA_LLM_API_KEY", "none") if args.mode == "proxy" else "",
    }
    if args.image:
        gateway_env["OWUI_IMAGE"] = os.environ["OWUI_IMAGE"] = args.image
    if args.start:
        args.data.mkdir(parents=True, exist_ok=True)
        args.data.chmod(0o777)  # images that run as a non-root user must be able to write here
        stack.ensure_pylibs()
        stack.compose("up", "-d", "--force-recreate", data=args.data, env=gateway_env)
    if args.mode == "proxy":
        models = gateway_models()
        if not models:
            raise SystemExit(
                "live run open: the model endpoint is not reachable from the gateway container. Use --mode ideal for a smoke run."
            )
        model_id = args.endpoint_model or models[0]
    tokens = stack.bootstrap(BASE, model_id, do_seed=not args.no_seed)
    clients = {"admin": Client(BASE, tokens["admin"], "bebbi-bot"), "user": Client(BASE, tokens["user"], "bebbi-bot")}
    selected = [
        s for s in SCENARIOS.values() if not args.only or any(s.id.startswith(x) or s.group == x for x in args.only)
    ]
    knowledge_stack = os.environ.get("BENCH_BYPASS", "true") == "false"
    if not args.only and not knowledge_stack:  # the display group needs the knowledge base (BENCH_BYPASS=false)
        selected = [s for s in selected if s.group != "display"]
    if any(s.group == "display" for s in selected) and not knowledge_stack:
        raise SystemExit("the display group needs the production-shaped stack: BENCH_BYPASS=false BENCH_KB_EXEC=true")
    if args.model:
        selected = [dataclasses.replace(s, model=args.model) for s in selected]
    if args.mode == "sloppy":  # only scenarios with a sloppy path: others share prompts with them
        selected = [s for s in selected if s.sloppy]
    args.out.mkdir(parents=True, exist_ok=True)
    fixtures_dir = fixtures.build_uploads(args.out / "fixtures")
    records, state = [], {"active": None, "tool_search": None, "lazy": None, "drop": None, "pyodide": None}
    for run_no in range(1, args.runs + 1):
        for scenario in selected:
            if state["active"] != scenario.active:
                stack.set_skill_active(clients["admin"], ACTIVE[scenario.active])
                state["active"] = scenario.active
            if state["tool_search"] != scenario.tool_search:
                stack.set_chat_config(clients["admin"], ENABLE_TOOL_SEARCH=scenario.tool_search)
                state["tool_search"] = scenario.tool_search
            if state["lazy"] != scenario.lazy and (scenario.lazy or state["lazy"]):
                stack.set_skill_lazy_loading(clients["admin"], scenario.lazy)
                state["lazy"] = scenario.lazy
            if state["drop"] != scenario.drop_tools:
                gateway_post("/__drop", {"tools": list(scenario.drop_tools)})
                state["drop"] = scenario.drop_tools
            if state["pyodide"] != scenario.pyodide_prompt:
                gateway_post("/__system", {"suffix": pyodide_prompt.prompt() if scenario.pyodide_prompt else ""})
                state["pyodide"] = scenario.pyodide_prompt
            try:
                record = run_scenario(scenario, clients, fixtures_dir, args.out / f"run{run_no}" / scenario.id)
            except Exception as e:
                record = {
                    "scenario": scenario.id,
                    "group": scenario.group,
                    "passed": False,
                    "seconds": 0,
                    "tool_calls": {},
                    "answer": "",
                    "metrics": {
                        "requests": 0,
                        "first_request_chars": 0,
                        "tools_chars": 0,
                        "search_tools_calls": 0,
                        "skill_strategy": "none",
                    },
                    "checks": [{"name": "run", "passed": False, "error": f"{type(e).__name__}: {e}"}],
                    "error": traceback.format_exc(),
                }
            records.append(record)
            print(
                f"run {run_no} {scenario.id}: {'pass' if record['passed'] else 'FAIL'} ({record['seconds']:.0f} s)",
                flush=True,
            )
    gateway_post("/__drop", {"tools": []})
    gateway_post("/__system", {"suffix": ""})
    stack.set_chat_config(clients["admin"], ENABLE_TOOL_SEARCH=False)
    if state["lazy"]:
        stack.set_skill_lazy_loading(clients["admin"], False)
    stack.set_skill_active(clients["admin"], ACTIVE["default"] | ACTIVE["cur"])
    (args.out / "results.json").write_text(json.dumps(records, ensure_ascii=False, indent=1))
    (args.out / "report.md").write_text(report(records, args.mode, model_id))
    print(f"\nReport: {args.out / 'report.md'}")
    if args.mode == "sloppy":  # the checks must reject the wrong paths and accept the recovered ones
        wrong = [r["scenario"] for r in records if r["passed"] != SCENARIOS[r["scenario"]].sloppy_pass]
        print("sloppy mode: expected outcomes " + ("all met" if not wrong else f"NOT met for {wrong}"))
        raise SystemExit(1 if wrong else 0)


if __name__ == "__main__":
    main()
