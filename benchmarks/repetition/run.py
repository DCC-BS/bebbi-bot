"""Run the repetition benchmark against an OpenAI-compatible endpoint and print the loop rate.

    uv run python -m benchmarks.repetition.run --label baseline --samples 6 --out /tmp/rep
    uv run python -m benchmarks.repetition.run --label rp105 --param repetition_penalty=1.05 --kind quality

Every request carries max_tokens (--max-tokens, default 12000, so a loop ends the run) plus the --param
overrides. Sampling is never set, so a run without --param measures the server's own sampling defaults
(what Open WebUI users get). Wrap the call in the gateway lock when the endpoint is shared.
"""

import argparse
import json
import os
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from benchmarks.repetition.detect import analyze
from benchmarks.repetition.prompts import induced_cases, loop_cases, quality_cases

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def message_text(msg: dict) -> str:
    """Answer text plus the arguments of any tool call, so loops inside a tool call are scored too."""
    calls = [(c.get("function") or {}).get("arguments") or "" for c in msg.get("tool_calls") or []]
    return "\n".join([msg.get("content") or "", *calls]) if calls else msg.get("content") or ""


def ask(url: str, key: str, model: str, case, params: dict, timeout: int = 3600) -> dict:
    body = {"model": model, "messages": case.messages, **case.extra, **params}
    req = urllib.request.Request(  # noqa: S310  (configured endpoint)
        url.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    data = json.load(OPENER.open(req, timeout=timeout))
    choice = data["choices"][0]
    msg = choice["message"]
    return {
        "content": message_text(msg),
        "reasoning": msg.get("reasoning") or msg.get("reasoning_content") or "",
        "finish": choice.get("finish_reason"),
        "stop_reason": choice.get("stop_reason"),
        "prompt_tokens": data["usage"]["prompt_tokens"],
        "tokens": data["usage"]["completion_tokens"],
    }


def score(case, answer: dict) -> dict:
    """loop: a repetition loop in the answer or the reasoning. quality: the case's own check."""
    verdict = analyze(answer["content"], answer["finish"])
    thought = analyze(answer["reasoning"], None)
    loop = verdict.loop or thought.loop
    row = {
        "loop": loop is not None,
        "loop_in": ("content" if verdict.loop else "reasoning") if loop else "",
        "unit": (loop.unit[:80] if loop else ""),
        "truncated": verdict.truncated,
        "detected": answer.get("stop_reason") == "repetition_detected",
        "tokens": answer["tokens"],
        "prompt_tokens": answer["prompt_tokens"],
    }
    if case.kind == "quality":
        row["ok"] = bool(case.check(answer["content"])) and not loop
    return row


def summarize(rows: list[dict]) -> list[dict]:
    out = []
    for name in dict.fromkeys(r["case"] for r in rows):
        mine = [r for r in rows if r["case"] == name]
        n = len(mine)
        out.append({
            "case": name,
            "n": n,
            "loops": sum(r["loop"] for r in mine),
            "length": sum(r["truncated"] for r in mine),
            "detected": sum(r.get("detected", False) for r in mine),
            "ok": sum(r.get("ok", False) for r in mine) if "ok" in mine[0] else None,
            "tokens": round(sum(r["tokens"] for r in mine) / n),
        })
    return out


def table(label: str, summary: list[dict]) -> str:
    lines = [
        f"### {label}",
        "",
        "| case | n | loops | hit max_tokens | stopped by detector | quality ok | mean tokens |",
        "|---|---|---|---|---|---|---|",
    ]
    for s in summary:
        lines.append(
            f"| {s['case']} | {s['n']} | {s['loops']} | {s['length']} | {s['detected']} | {'-' if s['ok'] is None else s['ok']} | {s['tokens']} |"
        )
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=os.environ.get("REP_URL", "http://127.0.0.1:4000/v1"))
    ap.add_argument("--key", default=os.environ.get("REP_KEY", ""))
    ap.add_argument(
        "--model", default="gemma-fast", help="gemma-fast (thinking off) or gemma-think on the local gateway"
    )
    ap.add_argument("--label", required=True)
    ap.add_argument("--samples", type=int, default=6)
    ap.add_argument("--kind", choices=["loop", "quality", "induced", "all"], default="all")
    ap.add_argument("--only", help="comma separated case names")
    ap.add_argument("--max-tokens", type=int, default=12000)
    ap.add_argument("--param", action="append", default=[], help="key=json_value, e.g. repetition_penalty=1.05")
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--out", default="repetition-results")
    a = ap.parse_args(argv)

    params = {"max_tokens": a.max_tokens, **{k: json.loads(v) for k, v in (p.split("=", 1) for p in a.param)}}
    cases = [
        c
        for c in loop_cases() + quality_cases() + induced_cases()
        if a.kind == c.kind or (a.kind == "all" and c.kind != "induced")
    ]
    if a.only:
        cases = [c for c in cases if c.name in a.only.split(",")]
    jobs = [(c, i) for c in cases for i in range(a.samples)]

    def one(job):
        case, i = job
        answer = ask(a.url, a.key, a.model, case, params)
        return {"case": case.name, "sample": i, **score(case, answer)}, answer

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()
    with ThreadPoolExecutor(a.concurrency) as pool:
        results = list(pool.map(one, jobs))
    elapsed = time.time() - started
    rows = [r for r, _ in results]
    with (out / f"{a.label}.jsonl").open("w") as f:
        for r, answer in results:
            f.write(
                json.dumps(
                    {
                        **r,
                        "finish": answer["finish"],
                        "tail": answer["content"][-400:],
                        "head": answer["content"][:200],
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    print(table(f"{a.label} (model={a.model}, params={params}, n={a.samples})", summarize(rows)))
    total = sum(r["tokens"] for r in rows)
    print(
        f"\nthroughput: {total} tokens in {elapsed:.0f} s = {total / elapsed:.0f} tok/s at concurrency {a.concurrency}"
    )


if __name__ == "__main__":
    main()
