"""Run the office edit benchmark against a running Open WebUI.

    uv run python -m benchmarks.office_edit.run --base-url http://localhost:8080 \\
        --token-file token.txt --model bebbi-bot --runs 3

Needs the model's tools seeded (seeder/), a token of a user who may use the model,
and LibreOffice on this machine for the formula checks. Writes results.json and
report.md into --out.
"""

import argparse
import json
import os
import statistics
import time
import traceback
from collections import Counter
from pathlib import Path

from benchmarks.office_edit import checks as c
from benchmarks.office_edit.client import OpenWebUI, attached, calls
from benchmarks.office_edit.fixtures import build
from benchmarks.office_edit.scenarios import GENERIC, SCENARIOS, Scenario

HERE = Path(__file__).parent


def evaluate(scenario: Scenario, run: c.Run) -> list:
    """[(check name, passed, error)] for every check of the scenario."""
    checks = (GENERIC[run.ext] if scenario.generic else []) + scenario.checks
    results = []
    for check in checks:
        try:
            passed, error = bool(check(run)), ""
        except Exception as e:  # a check that cannot run (no file returned) fails
            passed, error = False, f"{type(e).__name__}: {e}"
        results.append((check.__name__, passed, error))
    return results


def run_scenario(owui: OpenWebUI, scenario: Scenario, fixtures: Path, folder: Path) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    original = fixtures / scenario.file
    item = owui.upload(original)
    message = owui.send(scenario.prompt, [item])
    files = [owui.download(file_id, folder / name) for file_id, name in attached(message)]
    run = c.Run(
        original=original,
        calls=calls(message),
        answer=message.get("content") or "",
        files=files,
        seconds=message.get("seconds", 0),
    )
    results = evaluate(scenario, run)
    tools = Counter(name for name, _a, _r in run.calls)
    record = {
        "scenario": scenario.id,
        "passed": all(p for _n, p, _e in results),
        "checks": [{"name": n, "passed": p, "error": e} for n, p, e in results],
        "seconds": run.seconds,
        "tool_calls": dict(tools),
        "files": [f.name for f in files],
        "answer": run.answer,
        "trace": [{"tool": n, "arguments": a, "result": r[:1500]} for n, a, r in run.calls],
        "chat_id": message.get("chat_id"),
    }
    (folder / "record.json").write_text(json.dumps(record, ensure_ascii=False, indent=1))
    return record


def rescore(out: Path) -> list:
    """Re-run the checks on a finished benchmark from its saved traces and files."""
    records = []
    for record_path in sorted(out.glob("run*/*/record.json")):
        record = json.loads(record_path.read_text())
        scenario = SCENARIOS[record["scenario"]]
        run = c.Run(
            original=out / "fixtures" / scenario.file,
            calls=[(t["tool"], t["arguments"], t["result"]) for t in record.get("trace", [])],
            answer=record.get("answer", ""),
            files=[record_path.parent / name for name in record.get("files", [])],
            seconds=record.get("seconds", 0),
        )
        results = evaluate(scenario, run)
        record["checks"] = [{"name": n, "passed": ok, "error": e} for n, ok, e in results]
        record["passed"] = all(ok for _n, ok, _e in results)
        record_path.write_text(json.dumps(record, ensure_ascii=False, indent=1))
        records.append(record)
    return records


def report(records: list, model: str) -> str:
    by_scenario = {}
    for r in records:
        by_scenario.setdefault(r["scenario"], []).append(r)
    runs = max(len(v) for v in by_scenario.values())
    lines = [
        f"# Office edit benchmark: {model}",
        "",
        f"{len(by_scenario)} scenarios, {runs} run(s) each, {time.strftime('%Y-%m-%d %H:%M')}.",
        "",
        "| Type | Passed |",
        "|---|---|",
    ]
    for ext in (".docx", ".pptx", ".xlsx"):
        rs = [r for r in records if SCENARIOS[r["scenario"]].file.endswith(ext)]
        lines.append(f"| {ext[1:]} | {sum(r['passed'] for r in rs)}/{len(rs)} |")
    lines.append(f"| **all** | **{sum(r['passed'] for r in records)}/{len(records)}** |")
    seconds = [r["seconds"] for r in records]
    lines += ["", f"Median time per scenario: {statistics.median(seconds):.0f} s (max {max(seconds):.0f} s).", ""]
    lines += ["| Scenario | Passed | Checks | Failed checks | s | Tool calls |", "|---|---|---|---|---|---|"]
    for sid, rs in by_scenario.items():
        for r in rs:
            failed = [
                f"{x['name']}" + (f" ({x['error']})" if x["error"] else "") for x in r["checks"] if not x["passed"]
            ]
            ok = sum(x["passed"] for x in r["checks"])
            calls_text = ", ".join(
                f"{k} {v}" for k, v in sorted(r["tool_calls"].items()) if k not in ("create_tasks", "update_task")
            )
            lines.append(
                f"| {sid} | {'yes' if r['passed'] else 'no'} | {ok}/{len(r['checks'])} | {'; '.join(failed)} | "
                f"{r['seconds']:.0f} | {calls_text} |"
            )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default=os.environ.get("OWUI_BASE_URL", "http://localhost:8080"))
    parser.add_argument("--token", default=os.environ.get("OWUI_TOKEN", ""))
    parser.add_argument("--token-file", type=Path)
    parser.add_argument("--model", default="bebbi-bot")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--only", nargs="*", default=[], help="scenario ids or prefixes, e.g. docx xlsx-5")
    parser.add_argument("--out", type=Path, default=HERE / "results" / time.strftime("%Y%m%d-%H%M%S"))
    parser.add_argument("--rescore", action="store_true", help="only re-run the checks on the results in --out")
    args = parser.parse_args()
    if args.rescore:
        records = rescore(args.out)
        (args.out / "results.json").write_text(json.dumps(records, ensure_ascii=False, indent=1))
        (args.out / "report.md").write_text(report(records, args.model))
        print(f"Report: {args.out / 'report.md'}")
        return
    token = args.token_file.read_text().strip() if args.token_file else args.token
    if not token:
        parser.error("pass --token, --token-file or OWUI_TOKEN")

    owui = OpenWebUI(args.base_url, token, args.model)
    fixtures = build(args.out / "fixtures")
    selected = [s for s in SCENARIOS.values() if not args.only or any(s.id.startswith(p) for p in args.only)]
    records = []
    for run_no in range(1, args.runs + 1):
        for scenario in selected:
            folder = args.out / f"run{run_no}" / scenario.id
            try:
                record = run_scenario(owui, scenario, fixtures, folder)
            except Exception as e:
                record = {
                    "scenario": scenario.id,
                    "passed": False,
                    "seconds": 0,
                    "tool_calls": {},
                    "files": [],
                    "checks": [{"name": "run", "passed": False, "error": f"{type(e).__name__}: {e}"}],
                    "error": traceback.format_exc(),
                }
            records.append(record)
            status = "pass" if record["passed"] else "FAIL"
            print(f"run {run_no} {scenario.id}: {status} ({record['seconds']:.0f} s)", flush=True)
    (args.out / "results.json").write_text(json.dumps(records, ensure_ascii=False, indent=1))
    (args.out / "report.md").write_text(report(records, args.model))
    print(f"\nReport: {args.out / 'report.md'}")


if __name__ == "__main__":
    main()
