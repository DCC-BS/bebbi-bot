"""Replay a UAT-shaped load (few huge prompts among many short chats) against a vLLM OpenAI endpoint.

    python -m benchmarks.vllm_queueing.run --base-url http://localhost:8000 --model gemma-4-31b \
        --n-long 3 --long-tokens 40000 60000 --out result.json

Prompts start with a random nonce so the prefix cache cannot short-circuit the prefill.
"""

import argparse
import asyncio
import json
import random
import re
import time

import aiohttp

from benchmarks.vllm_queueing.stats import Result, summarize
from benchmarks.vllm_queueing.workload import build_schedule

WORDS = [
    "system",
    "model",
    "request",
    "token",
    "cache",
    "queue",
    "batch",
    "window",
    "report",
    "budget",
    "cluster",
    "user",
    "policy",
    "table",
    "agent",
    "service",
    "memory",
    "network",
    "shared",
    "domain",
    "format",
    "sample",
    "review",
    "change",
    "digital",
    "office",
    "public",
    "health",
    "street",
    "river",
    "forest",
    "garden",
    "market",
    "season",
    "winter",
    "summer",
    "morning",
    "evening",
    "letter",
    "number",
    "record",
    "answer",
    "reason",
]
GAUGES = (
    "vllm:num_requests_running",
    "vllm:num_requests_waiting",
    "vllm:kv_cache_usage_perc",
    "vllm:num_preemptions_total",
)


def filler(rng: random.Random, n_words: int) -> str:
    return " ".join(rng.choices(WORDS, k=n_words))


async def calibrate(session: aiohttp.ClientSession, base: str, model: str) -> float:
    """Tokens per filler word, measured with the server's own tokenizer."""
    text = filler(random.Random(0), 2000)  # noqa: S311 (reproducible benchmark data, not security)
    async with session.post(f"{base}/tokenize", json={"model": model, "prompt": text}) as resp:
        return (await resp.json())["count"] / 2000


async def one(session, base, model, kind, text, max_tokens, start) -> Result:
    body = {
        "model": model,
        "messages": [{"role": "user", "content": text}],
        "max_tokens": max_tokens,
        "temperature": 0,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    sent = time.monotonic()
    ttft, usage = None, {}
    try:
        async with session.post(f"{base}/v1/chat/completions", json=body) as resp:
            if resp.status != 200:
                return Result(kind, start, None, None, 0, 0, f"HTTP {resp.status}: {(await resp.text())[:120]}")
            async for raw in resp.content:
                line = raw.decode().strip()
                if not line.startswith("data:") or line.endswith("[DONE]"):
                    continue
                chunk = json.loads(line[5:])
                if chunk.get("usage"):
                    usage = chunk["usage"]
                for choice in chunk.get("choices", []):
                    delta = choice.get("delta", {})
                    if ttft is None and (
                        delta.get("content") or delta.get("reasoning") or delta.get("reasoning_content")
                    ):
                        ttft = time.monotonic() - sent
    except (aiohttp.ClientError, TimeoutError) as e:
        return Result(kind, start, None, None, 0, 0, repr(e))
    if ttft is None:
        return Result(kind, start, None, None, usage.get("prompt_tokens", 0), 0, "no output")
    return Result(
        kind, start, ttft, time.monotonic() - sent, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
    )


async def poll_gauges(session, base, stop: asyncio.Event) -> dict[str, float]:
    peak = dict.fromkeys(GAUGES, 0.0)
    while not stop.is_set():
        try:
            async with session.get(f"{base}/metrics") as resp:
                for name, val in re.findall(r"^(vllm:[a-z_]+)\{[^}]*\} ([0-9.e+-]+)$", await resp.text(), re.M):
                    if name in peak:
                        peak[name] = max(peak[name], float(val))
        except aiohttp.ClientError:
            pass
        await asyncio.sleep(1)
    return peak


async def main(args) -> dict:
    timeout = aiohttp.ClientTimeout(total=None, sock_read=args.timeout)
    async with aiohttp.ClientSession(timeout=timeout, connector=aiohttp.TCPConnector(limit=0)) as session:
        per_word = await calibrate(session, args.base_url, args.model)
        plan = build_schedule(
            args.seed, args.duration, args.n_long, tuple(args.long_tokens), args.short_rate, tuple(args.short_tokens)
        )
        rng = random.Random(args.seed + 1)  # noqa: S311 (reproducible benchmark data, not security)
        t0 = time.monotonic()
        stop = asyncio.Event()
        gauges = asyncio.create_task(poll_gauges(session, args.base_url, stop))

        async def launch(p):
            await asyncio.sleep(max(0.0, p.at_s - (time.monotonic() - t0)))
            nonce = f"[{rng.getrandbits(48):x}] "
            text = (
                "Summarize the following text in two sentences.\n\n"
                + nonce
                + filler(rng, int(p.prompt_tokens / per_word))
            )
            return await one(
                session, args.base_url, args.model, p.kind, text,
                args.long_max_tokens if p.kind == "long" else args.short_max_tokens, p.at_s,
            )  # fmt: skip

        results = await asyncio.gather(*(launch(p) for p in plan))
        wall = time.monotonic() - t0
        stop.set()
        peak = await gauges
    return {
        "args": vars(args),
        "summary": summarize(list(results), wall),
        "peak": peak,
        "results": [r.__dict__ for r in results],
    }


def parse(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://localhost:8000")
    ap.add_argument("--model", required=True)
    ap.add_argument("--duration", type=float, default=120, help="arrival window in seconds")
    ap.add_argument("--n-long", type=int, default=3)
    ap.add_argument("--long-tokens", type=int, nargs=2, default=[40000, 60000])
    ap.add_argument("--short-rate", type=float, default=0.5, help="short requests per second")
    ap.add_argument("--short-tokens", type=int, nargs=2, default=[1000, 3000])
    ap.add_argument("--short-max-tokens", type=int, default=128)
    ap.add_argument("--long-max-tokens", type=int, default=64)
    ap.add_argument("--timeout", type=float, default=600, help="max seconds without data on a connection")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", help="write the full JSON result here")
    return ap.parse_args(argv)


def show(res: dict) -> None:
    for kind, s in res["summary"].items():
        print(kind, {k: (round(v, 2) if isinstance(v, float) else v) for k, v in s.items()})
    print("peak gauges", res["peak"])


if __name__ == "__main__":
    cli = parse()
    out = asyncio.run(main(cli))
    show(out)
    if path := cli.out:
        with open(path, "w") as f:
            json.dump(out, f)
