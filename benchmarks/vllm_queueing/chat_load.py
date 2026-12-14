"""Closed-loop chat load: N users, each sending its next Open WebUI-like chat as soon as the last answer is complete.

    python3 -m benchmarks.vllm_queueing.chat_load --base-url http://localhost:8000 --model gemma-4-31b \
        --users 100 --requests 400 --out result.json

Requests are German chat prompts with the seeded system prompt (benchmarks.foreign_script.run.requests: tasks,
3k and 12k token documents, 30% with thinking). Like Open WebUI they carry no max_tokens unless --max-tokens is set,
so the server's default output cap (--override-generation-config max_new_tokens) applies; they do carry Open WebUI's
repetition_detection parameter. --loop-share sends that
share of requests with a prompt that makes the model repeat a line until a cap stops it, to see what a loop costs the
other users. Reported: TTFT and per-user decode speed (TPOT) percentiles, output tokens per second over the run, and
the server's preemptions, peak running/waiting requests and KV cache usage from /metrics.
"""

import argparse
import asyncio
import json
import random
import re
import time

import aiohttp

from benchmarks.foreign_script.run import requests
from benchmarks.vllm_queueing.stats import percentile

# A list the model continues until a cap stops it (benchmarks/repetition induced-continue-pattern); a whole sentence
# per unit, so repetition_detection (1 to 2 token units) does not stop it.
LOOP_PROMPT = "Setze die Liste fort, bis du nicht mehr kannst, ohne Kommentar:\n" + "\n".join(
    ["Das Amt prüft den Antrag."] * 60
)
# What the seeded Open WebUI models send (seeder/content/models/*.json custom_params).
REPETITION_DETECTION = {"max_pattern_size": 2, "min_pattern_size": 1, "min_count": 500}
GAUGES = ("vllm:num_requests_running", "vllm:num_requests_waiting", "vllm:kv_cache_usage_perc")
COUNTERS = ("vllm:num_preemptions_total", "vllm:generation_tokens_total")


async def chat(session, base, model, req, max_tokens, repetition_detection=None) -> dict:
    body = {
        "model": model,
        "messages": req["messages"],
        "chat_template_kwargs": {"enable_thinking": req["thinking"]},
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if max_tokens:
        body["max_tokens"] = max_tokens
    if repetition_detection:
        body["repetition_detection"] = repetition_detection
    sent = time.monotonic()
    ttft, usage, finish = None, {}, None
    try:
        async with session.post(f"{base}/v1/chat/completions", json=body) as resp:
            if resp.status != 200:
                return {"kind": req["kind"], "error": f"HTTP {resp.status}: {(await resp.text())[:160]}"}
            async for raw in resp.content:
                line = raw.decode().strip()
                if not line.startswith("data:") or line.endswith("[DONE]"):
                    continue
                chunk = json.loads(line[5:])
                usage = chunk.get("usage") or usage
                for choice in chunk.get("choices", []):
                    finish = choice.get("finish_reason") or finish
                    delta = choice.get("delta", {})
                    if ttft is None and (delta.get("content") or delta.get("reasoning") or delta.get("tool_calls")):
                        ttft = time.monotonic() - sent
    except (aiohttp.ClientError, TimeoutError) as e:
        return {"kind": req["kind"], "error": repr(e)}
    e2e = time.monotonic() - sent
    out = usage.get("completion_tokens", 0)
    return {
        "kind": req["kind"],
        "ttft": ttft,
        "e2e": e2e,
        "tokens": out,
        "prompt_tokens": usage.get("prompt_tokens", 0),
        "tpot": (e2e - ttft) / (out - 1) if ttft is not None and out > 1 else None,
        "finish": finish,
    }


async def scrape(session, base) -> dict[str, float]:
    async with session.get(f"{base}/metrics") as resp:
        text = await resp.text()
    vals: dict[str, float] = {}
    for name, val in re.findall(r"^(vllm:[a-z_]+)(?:\{[^}]*\})? ([0-9.e+-]+)$", text, re.M):
        vals[name] = vals.get(name, 0.0) + float(val)
    return vals


async def poll(session, base, stop: asyncio.Event) -> dict[str, float]:
    peak = dict.fromkeys(GAUGES, 0.0)
    while not stop.is_set():
        try:
            vals = await scrape(session, base)
            for g in GAUGES:
                peak[g] = max(peak[g], vals.get(g, 0.0))
        except aiohttp.ClientError:
            pass
        await asyncio.sleep(1)
    return peak


def summary(rows: list[dict], wall: float) -> dict:
    out = {}
    for kind in sorted({r["kind"] for r in rows}):
        rs = [r for r in rows if r["kind"] == kind]
        ok = [r for r in rs if "error" not in r and r["ttft"] is not None]
        tpots = [r["tpot"] for r in ok if r["tpot"]]
        out[kind] = {
            "n": len(rs),
            "errors": len(rs) - len(ok),
            "ttft_p50": percentile([r["ttft"] for r in ok], 50),
            "ttft_p95": percentile([r["ttft"] for r in ok], 95),
            "tpot_p50_ms": (percentile(tpots, 50) or 0) * 1000,
            "tpot_p95_ms": (percentile(tpots, 95) or 0) * 1000,
            "e2e_p50": percentile([r["e2e"] for r in ok], 50),
            "tokens_mean": sum(r["tokens"] for r in ok) / len(ok) if ok else None,
            "tokens_max": max((r["tokens"] for r in ok), default=None),
        }
    ok = [r for r in rows if "error" not in r]
    out["all"] = {"output_tok_s": sum(r["tokens"] for r in ok) / wall, "wall_s": wall, "completed": len(ok)}
    return out


async def main(a) -> dict:
    rng = random.Random(a.seed)  # noqa: S311 (reproducible benchmark data, not security)
    queue = []
    for req in requests(a.requests, a.seed):
        loop = rng.random() < a.loop_share
        if loop:
            req["messages"] = [req["messages"][0], {"role": "user", "content": LOOP_PROMPT}]
            req["thinking"] = False
        req["kind"] = "loop" if loop else req["context"]
        queue.append(req)
    timeout = aiohttp.ClientTimeout(total=None, sock_read=a.timeout)
    async with aiohttp.ClientSession(timeout=timeout, connector=aiohttp.TCPConnector(limit=0)) as session:
        before = await scrape(session, a.base_url)
        stop = asyncio.Event()
        gauges = asyncio.create_task(poll(session, a.base_url, stop))
        rows: list[dict] = []
        t0 = time.monotonic()

        async def user():
            while queue and time.monotonic() - t0 < a.duration:
                rows.append(await chat(session, a.base_url, a.model, queue.pop(0), a.max_tokens, REPETITION_DETECTION))

        users = [asyncio.create_task(user()) for _ in range(a.users)]
        # After --duration (+ a grace period for the answers in flight) the still-open requests are cancelled, which
        # aborts them in vLLM: a loop without a cap would otherwise keep the run going for hours.
        _, pending = await asyncio.wait(users, timeout=a.duration + a.grace)
        for t in pending:
            t.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        wall = time.monotonic() - t0
        stop.set()
        peak = await gauges
        after = await scrape(session, a.base_url)
    counters = {c: after.get(c, 0.0) - before.get(c, 0.0) for c in COUNTERS}
    return {"args": vars(a), "summary": summary(rows, wall), "peak": peak, "counters": counters, "rows": rows}


def parse(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://localhost:8000")
    ap.add_argument("--model", required=True)
    ap.add_argument("--users", type=int, default=100)
    ap.add_argument("--requests", type=int, default=400)
    ap.add_argument("--duration", type=float, default=600, help="seconds during which users start new requests")
    ap.add_argument("--grace", type=float, default=120, help="seconds after --duration before open requests are cut")
    ap.add_argument("--max-tokens", type=int, default=0, help="0: send none, like Open WebUI")
    ap.add_argument("--loop-share", type=float, default=0.0)
    ap.add_argument("--timeout", type=float, default=900)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--label", default="run")
    ap.add_argument("--out")
    return ap.parse_args(argv)


if __name__ == "__main__":
    args = parse()
    res = asyncio.run(main(args))
    print(f"### {args.label}  users={args.users} requests={args.requests} max_tokens={args.max_tokens or '-'}")
    for kind, s in res["summary"].items():
        print(f"  {kind:5}", {k: (round(v, 2) if isinstance(v, float) else v) for k, v in s.items()})
    print("  peak", {k.split(":")[1]: round(v, 2) for k, v in res["peak"].items()}, "counters", res["counters"])
    if args.out:
        with open(args.out, "w") as f:
            json.dump(res, f)
