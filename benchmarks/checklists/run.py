"""Run the § 8 checklist skill on the fictional dossiers in fixtures/ and score the status table.

    uv run python -m benchmarks.checklists.run --start --env-file ~/code/bebbi-deep-research/.env --runs 3
    uv run python -m benchmarks.checklists.run --runs 1 --only turnhalle      # stack already up
    uv run python -m benchmarks.checklists.run --out <folder> --rescore      # re-score saved answers
    uv run python -m benchmarks.checklists.run --variants prompt attached-eager attached-lazy --runs 2

Uses the skills benchmark's stack (benchmarks/skills/README.md): Open WebUI seeded from this repo, a gateway in
front of the model endpoint. One chat per fixture, variant and run: the three files uploaded, then the message of
the variant (VARIANTS). The chat runs as the admin, because the § 8 skill is seeded `shared: false`.
"""

import argparse
import json
import os
import statistics
import time
import traceback
from pathlib import Path

from benchmarks.checklists.score import parse_statuses, score
from benchmarks.skills import (
    fixtures as skill_fixtures,
    stack,
)
from benchmarks.skills.checks import skill_in_text
from benchmarks.skills.client import Client, calls
from benchmarks.skills.longchat import send_turn
from benchmarks.skills.run import BASE, gateway_get, gateway_models, read_env

HERE = Path(__file__).parent
FIXTURES = HERE / "fixtures"
MODEL = "bench-checklist"
MIN_ROWS = 8  # fewer rated items than this: the model asked instead of showing its table
PROMPT = (
    "Prüfe meine hochgeladenen Unterlagen anhand einer Checkliste. Lade dafür zuerst den Skill "
    "«Unterlagen anhand einer Checkliste prüfen» mit view_skill und arbeite nach seinem Ablauf.\n\n"
    "Checkliste: Checkliste aus den Skills\n\n"
    "Zur Vorlage: Leitfaden § 8-Prüfung. Die drei Dateien sind das ganze Dossier."
)
METHOD_SKILL = "checkliste-pruefen"
CHECKLIST_SKILL = "checkliste-paragraf-8-pruefung"
# A workspace model for one checklist (docs/checklists.md, «A model per checklist»): both skills attached, and the
# user only names the checklist.
MODEL_ATTACHED = "bench-checklist-attached"
PROMPT_ATTACHED = (
    "Prüfe meine hochgeladenen Unterlagen anhand der Checkliste «Leitfaden § 8-Prüfung». "
    "Die drei Dateien sind das ganze Dossier."
)
# variant -> (model, message, ENABLE_SKILL_LAZY_LOADING)
#   prompt          today: the /checkliste-pruefen prompt, no skill attached, the model loads both with view_skill
#   attached-eager  both skills attached; Open WebUI sends their full text with every request (lazy loading off)
#   attached-lazy   both skills attached, lazy loading on: they are only listed and the model loads them itself
VARIANTS = {
    "prompt": (MODEL, PROMPT, False),
    "attached-eager": (MODEL_ATTACHED, PROMPT_ATTACHED, False),
    "attached-lazy": (MODEL_ATTACHED, PROMPT_ATTACHED, True),
}


def fixtures(only: list[str]) -> list[Path]:
    return [d for d in sorted(FIXTURES.iterdir()) if (d / "reference.json").exists() and (not only or d.name in only)]


def enable_subagents(admin: Client) -> None:
    """Match production sub-agent config (apps/ki-app-openweb-ui/values.yaml), even on a reused database."""
    current = admin.api("GET", "/api/v1/configs/subagents")
    admin.api(
        "POST",
        "/api/v1/configs/subagents",
        {
            **current,
            "ENABLE_SUBAGENTS": True,
            "SUBAGENTS_MAX_CONCURRENT": 20,
            "SUBAGENTS_MAX_ITERATIONS": 30,
            "SUBAGENTS_MAX_OUTPUT": 30000,
        },
    )


def create_model(admin: Client, base_model: str = "bebbi-bot") -> None:
    """Clone a seeded model (bebbi-bot or bebbi-bot-thinking) with ask_user off: a headless run cannot answer it, so
    the model must show its status table and ask in text instead. Two copies: without skills (MODEL) and with the
    method and the § 8 skill attached (MODEL_ATTACHED)."""
    base = admin.api("GET", f"/api/v1/models/model?id={base_model}")
    for model_id, skills in ((MODEL, []), (MODEL_ATTACHED, [METHOD_SKILL, CHECKLIST_SKILL])):
        m = stack._model_form(base)
        m["id"] = m["name"] = model_id
        m["meta"] = {
            **m["meta"],
            "skillIds": skills,
            "builtinTools": {**m["meta"]["builtinTools"], "user_input": False},
        }
        stack.upsert_model(admin, m)


def request_metrics(requests: list) -> dict:
    """What the model received (gateway log, sub-agent requests included): request count, size of the first
    request, all input characters of the chat, and whether the method skill's text was in the first request."""
    sizes = [r.get("messages_chars", 0) + r.get("tools_chars", 0) for r in requests]
    return {
        "requests": len(requests),
        "first_request_chars": sizes[0] if sizes else 0,
        "input_chars": sum(sizes),
        "method_injected": bool(requests) and skill_in_text(requests[0].get("system", ""), METHOD_SKILL),
    }


def run_one(admin: Client, fixture: Path, out: Path, variant: str = "prompt") -> dict:
    model, prompt, _lazy = VARIANTS[variant]
    reference = json.loads((fixture / "reference.json").read_text())
    files = [admin.upload(fixture / name, whole_document=False) for name in reference["files"]]
    since = len(gateway_get("/__log"))
    message = admin.send_chat(prompt, files=files, model=model, timeout=2400)  # skill_ids: preselected, as the browser
    trace, answer, seconds, turns = calls(message), message.get("content", ""), message.get("seconds", 0), 1
    follow = None
    if len(parse_statuses(answer)) < MIN_ROWS and not message.get("timed_out"):
        # No status table yet: the model asked first (which sections apply, which output). Answer as a user would.
        follow = send_turn(admin, message["chat_id"], model, follow_up(reference), {}, timeout=2400)
        trace += calls(follow)
        answer, seconds, turns = follow.get("content", ""), seconds + follow.get("seconds", 0), 2
    usage = request_metrics(gateway_get(f"/__log?since={since}"))
    out.mkdir(parents=True, exist_ok=True)
    (out / "answer.md").write_text(answer)
    (out / "record.json").write_text(
        json.dumps(
            {
                "trace": trace,
                "answer": answer,
                "seconds": seconds,
                "turns": turns,
                "variant": variant,
                "usage": usage,
                "message": message,
                "follow": follow,
            },
            ensure_ascii=False,
            indent=1,
        )
    )
    return record(
        fixture.name, reference, answer, trace, seconds, message.get("timed_out", False), turns, variant, usage
    )


def follow_up(reference: dict) -> str:
    """The user's answer when the model asks before showing its table: which sections apply, then go on."""
    names = {"A": "A (Allgemein)", "B": "B (Finanzvermögen)", "C": "C (Rechtsetzung)"}
    applies = [names[k] for k, on in reference["sections"].items() if on]
    not_applies = [names[k] for k, on in reference["sections"].items() if not on]
    text = (
        "Anwendbar "
        + ("ist nur Abschnitt " if len(applies) == 1 else "sind die Abschnitte ")
        + " und ".join(applies)
        + "."
    )
    if not_applies:
        text += " " + " und ".join(not_applies) + (" gilt" if len(not_applies) == 1 else " gelten") + " nicht."
    return (
        text
        + " Bitte prüf jetzt alle Punkte und zeig mir die Tabelle; das Format des Ergebnisses entscheide ich danach."
    )


def _is_tool_error(result: object) -> bool:
    """True when a tool call returned a top-level error (e.g. 'Error: Tool ... not found.')."""
    text = str(result or "").lstrip()
    return text.startswith("Error:") or text.startswith("Tool error:")


def record(
    slug: str,
    reference: dict,
    answer: str,
    trace: list,
    seconds: float,
    timed_out: bool,
    turns: int = 1,
    variant: str = "prompt",
    usage: dict | None = None,
) -> dict:
    names = [name for name, _, _ in trace]
    errors = [name for name, _, res in trace if _is_tool_error(res)]
    skills = [
        (lambda d: d.get("id") or d.get("name", ""))(json.loads(a or "{}")) for n, a, _ in trace if n == "view_skill"
    ]
    return {
        "fixture": slug,
        "variant": variant,
        "usage": usage or {},
        "seconds": seconds,
        "timed_out": timed_out,
        "turns": turns,
        "score": score(answer, reference),
        "tools": {n: names.count(n) for n in sorted(set(names))},
        "tool_errors": {n: errors.count(n) for n in sorted(set(errors))},
        "skills_loaded": skills,
    }


def report(records: list, model: str) -> str:
    lines = [
        "# Checklist benchmark: Leitfaden § 8-Prüfung",
        "",
        f"Model: {model}. {len(records)} chats. Status per item counts as right when it is one of the statuses the "
        "reference accepts. A planted gap is found when its item is not rated erfüllt. A false alarm is an item only "
        "erfüllt is defensible for, rated teilweise or fehlt.",
        "",
        "| Fixture | Items right | Applicable items right | Planted gaps found | Unplanned flaws flagged | False alarms | Not rated | Skills loaded | Seconds |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    variants = sorted({r.get("variant", "prompt") for r in records})
    if len(variants) > 1:
        lines[5:5] = [*variant_summary(records, variants), ""]
    for r in records:
        s = r["score"]
        if "error" in r:
            lines.append(f"| {r['fixture']} | error: {r['error'].splitlines()[-1][:80]} | | | | | | | |")
            continue
        lines.append(
            f"| {r['fixture']} | {s['items_ok']}/{s['items']} | {s['applicable_ok']}/{s['applicable']} | "
            f"{len(s['gaps_found'])}/{len(s['gaps'])} {', '.join(i for i in s['gaps'] if i not in s['gaps_found']) and '(missed ' + ', '.join(i for i in s['gaps'] if i not in s['gaps_found']) + ')'} | "
            f"{len(s.get('incidental_found', []))}/{len(s.get('incidental', []))} | "
            f"{', '.join(s['false_alarms']) or '—'} | {', '.join(s['missing']) or '—'} | "
            f"{'; '.join(r['skills_loaded']) or '—'} | {r['seconds']:.0f} |"
        )
    ok = [r for r in records if "error" not in r]
    if ok:
        lines += [
            "",
            f"Mean items right: {statistics.mean(r['score']['items_ok'] / r['score']['items'] for r in ok):.0%}. "
            f"Planted gaps found: {sum(len(r['score']['gaps_found']) for r in ok)}/{sum(len(r['score']['gaps']) for r in ok)}. "
            f"Unplanned flaws flagged: {sum(len(r['score'].get('incidental_found', [])) for r in ok)}/{sum(len(r['score'].get('incidental', [])) for r in ok)}. "
            f"False alarms: {sum(len(r['score']['false_alarms']) for r in ok)}.",
            "",
            "## Items rated wrong",
            "",
            "| Fixture | Item | Expected (accepted) | Got |",
            "|---|---|---|---|",
        ]
        for r in ok:
            for row in r["score"]["rows"]:
                if not row["ok"]:
                    lines.append(
                        f"| {r['fixture']} | {row['item']} | {row['expected']} ({', '.join(row['accept'])}) | {row['got'] or '—'} |"
                    )
        lines += ["", "## Tool calls", "", "| Fixture | Calls |", "|---|---|"]
        for r in ok:
            errs = r.get("tool_errors") or {}
            fmt = [f"{k} {v} ({errs[k]} err)" if errs.get(k) else f"{k} {v}" for k, v in r["tools"].items()]
            lines.append(f"| {r['fixture']} | {', '.join(fmt)} |")
    return "\n".join(lines) + "\n"


def _mean(usages: list, key: str) -> str:
    return f"{statistics.mean(u.get(key, 0) for u in usages):,.0f}".replace(",", "'")


def variant_summary(records: list, variants: list) -> list:
    """One row per variant: accuracy, and what the chat cost (gateway log, sub-agents included)."""
    lines = [
        "## By variant",
        "",
        "| Variant | Chats | Items right | Planted gaps found | False alarms | Not rated | Requests per chat | First request (chars) | Input per chat (chars) | Method skill in first request | view_skill calls per chat | Median s |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for v in variants:
        rs = [r for r in records if r.get("variant", "prompt") == v and "error" not in r]
        if not rs:
            lines.append(f"| {v} | 0 | | | | | | | | | | |")
            continue
        sc = [r["score"] for r in rs]
        use = [r.get("usage") or {} for r in rs]
        lines.append(
            f"| {v} | {len(rs)} | {sum(s['items_ok'] for s in sc)}/{sum(s['items'] for s in sc)} | "
            f"{sum(len(s['gaps_found']) for s in sc)}/{sum(len(s['gaps']) for s in sc)} | "
            f"{sum(len(s['false_alarms']) for s in sc)} | {sum(len(s['missing']) for s in sc)} | "
            f"{_mean(use, 'requests')} | {_mean(use, 'first_request_chars')} | {_mean(use, 'input_chars')} | "
            f"{sum(bool(u.get('method_injected')) for u in use)}/{len(rs)} | "
            f"{statistics.mean(r['tools'].get('view_skill', 0) for r in rs):.1f} | "
            f"{statistics.median(r['seconds'] for r in rs):.0f} |"
        )
    return lines


def rescore(out: Path) -> list:
    records = []
    for rec in sorted(out.rglob("record.json")):
        slug = rec.parent.name
        reference = json.loads((FIXTURES / slug / "reference.json").read_text())
        data = json.loads(rec.read_text())
        msg = data["message"]
        if "answer" in data:
            records.append(
                record(
                    slug,
                    reference,
                    data["answer"],
                    data["trace"],
                    data["seconds"],
                    msg.get("timed_out", False),
                    data["turns"],
                    data.get("variant", "prompt"),
                    data.get("usage"),
                )
            )
            continue
        records.append(
            record(
                slug,
                reference,
                msg.get("content", ""),
                data["trace"],
                msg.get("seconds", 0),
                msg.get("timed_out", False),
            )
        )
    return records


def seeded_skill_ids() -> set[str]:
    """Ids of the skills in seeder/content/skills (the file stem, as the seeder names them)."""
    return {p.stem for p in (skill_fixtures.CONTENT / "skills").glob("*.md")}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--start", action="store_true", help="bring up the skills stack and seed it")
    p.add_argument("--env-file", type=Path, default=None, help="env file with RA_LLM_BASE_URL and RA_LLM_API_KEY")
    p.add_argument(
        "--upstream", default="http://vllm-gemma:8000/v1", help="model endpoint as the gateway container sees it"
    )
    p.add_argument("--endpoint-model", default="", help="model id at the endpoint (default: the first one it lists)")
    p.add_argument(
        "--base-model",
        default="bebbi-bot",
        help="seeded Open WebUI model to clone (e.g. bebbi-bot or bebbi-bot-thinking)",
    )
    p.add_argument(
        "--data", type=Path, default=Path(os.environ.get("OWUI_SKILLS_DATA", HERE.parent / "skills" / "stack" / "data"))
    )
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--only", nargs="*", default=[], help="fixture slugs")
    p.add_argument("--variants", nargs="*", default=["prompt"], choices=list(VARIANTS), help="see VARIANTS")
    p.add_argument("--out", type=Path, default=HERE / "results" / time.strftime("%Y%m%d-%H%M%S"))
    p.add_argument("--rescore", action="store_true")
    p.add_argument("--no-seed", action="store_true")
    args = p.parse_args()

    if args.rescore:
        records = rescore(args.out)
        (args.out / "report.md").write_text(report(records, "rescored"))
        print(f"Report: {args.out / 'report.md'}")
        return

    env = read_env(args.env_file)  # also reads RA_LLM_BASE_URL and RA_LLM_API_KEY from the environment
    model_id = args.endpoint_model or "Gemma/Gemma-4-31B"
    if args.start:
        args.data.mkdir(parents=True, exist_ok=True)
        args.data.chmod(0o777)
        stack.ensure_pylibs()
        stack.compose(
            "up",
            "-d",
            "--force-recreate",
            data=args.data,
            env={
                "BENCH_SUBAGENTS": "true",
                "GATEWAY_MODE": "proxy",
                "GATEWAY_MODEL": model_id,
                "GATEWAY_UPSTREAM": env.get("RA_LLM_BASE_URL") or args.upstream,
                "GATEWAY_KEY": env.get("RA_LLM_API_KEY", "none"),
            },
        )
    models = gateway_models()
    if not models:
        raise SystemExit("the model endpoint is not reachable from the gateway container")
    model_id = args.endpoint_model or models[0]
    tokens = stack.bootstrap(BASE, model_id, do_seed=not args.no_seed)
    admin = Client(BASE, tokens["admin"], MODEL)
    enable_subagents(admin)
    # Production state: every seeded skill active, nothing else. The seeder only activates a skill when it creates
    # it, and other benchmark groups on this database switch skills off (skills/scenarios.py ACTIVE, e.g. merged).
    stack.set_skill_active(admin, seeded_skill_ids())
    create_model(admin, args.base_model)
    args.out.mkdir(parents=True, exist_ok=True)
    records = []
    for variant in args.variants:
        stack.set_skill_lazy_loading(admin, VARIANTS[variant][2])
        # `prompt` keeps the old layout (run<n>/<fixture>), the others get a folder of their own
        folder = args.out if variant == "prompt" else args.out / variant
        for run_no in range(1, args.runs + 1):
            for fixture in fixtures(args.only):
                records.append(run_safely(admin, fixture, folder / f"run{run_no}" / fixture.name, variant, run_no))
    stack.set_skill_lazy_loading(admin, False)
    (args.out / "results.json").write_text(json.dumps(records, ensure_ascii=False, indent=1))
    (args.out / "report.md").write_text(report(records, f"{model_id} ({args.base_model})"))
    print(f"\nReport: {args.out / 'report.md'}")


def run_safely(admin: Client, fixture: Path, out: Path, variant: str, run_no: int) -> dict:
    try:
        r = run_one(admin, fixture, out, variant)
    except Exception as e:
        r = {
            "fixture": fixture.name,
            "variant": variant,
            "error": f"{traceback.format_exc()}\n{type(e).__name__}: {e}",
            "score": {},
        }
    s = r["score"]
    print(
        f"{variant} run {run_no} {fixture.name}: "
        + (f"items {s['items_ok']}/{s['items']}, gaps {len(s['gaps_found'])}/{len(s['gaps'])}" if s else "error"),
        flush=True,
    )
    return r


if __name__ == "__main__":
    main()
