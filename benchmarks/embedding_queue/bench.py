"""Ingestion burst vs. query-embedding latency, using Open WebUI's own embedding function.

Run inside the OWUI image (the code under test is open_webui.retrieval.utils.get_embedding_function):

    docker run --rm --network dr-eval --tmpfs /tmp/d:mode=1777 -e DATA_DIR=/tmp/d \
        -e PYTHONPATH=/app/backend -e HTTP_PROXY= -e HTTPS_PROXY= -e no_proxy=<embed-ip> \
        -v $PWD:/b:ro --entrypoint python open-webui:v0.12.4-kdkp-local /b/bench.py \
        --url http://<embed-ip>:8000/v1 --model qwen3-embedding --batch 16 --concurrency 0

Simulates FILES concurrent ingestions of CHUNKS chunks each (one `embedding_function(list)` call per file, as
`save_docs_to_vector_db` does) while a single-string query embedding is fired every --query-interval seconds (open loop).
Prints query latency p50/p95/max and burst wall time as one JSON line.
"""

import argparse
import asyncio
import json
import os
import random
import statistics
import time

os.environ["WEBUI_SECRET_KEY"] = "bench-" + "x" * 32
os.environ.setdefault("DATA_DIR", "/tmp/bench-data")  # noqa: S108

from open_webui.retrieval.utils import get_embedding_function

WORDS = [
    "Regierungsrat",
    "Verordnung",
    "Verwaltung",
    "Kanton",
    "Intelligenz",
    "Beschluss",
    "Datenschutz",
    "Amt",
    "Gesuch",
    "Bericht",
    "Stelle",
    "Gesetz",
    "Bildung",
    "Steuer",
    "Wohnen",
    "Verkehr",
    "Gesundheit",
    "Kultur",
]


def make_chunk(rng):
    """~2000 chars of random words (like CHUNK_SIZE=2000); random so vLLM's prefix cache cannot short-cut the work."""
    out, n = [], 0
    while n < 2000:
        w = rng.choice(WORDS) + str(rng.randrange(10000))
        out.append(w)
        n += len(w) + 1
    return " ".join(out)


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, round(p / 100 * (len(xs) - 1)))]


async def main(a):
    rng = random.Random(42)  # noqa: S311
    fn = get_embedding_function(
        "openai", a.model, None, a.url, "none", a.batch, enable_async=True, concurrent_requests=a.concurrency
    )
    await fn(["warmup"])
    stop = False
    lat = []

    async def one_query():
        t = time.perf_counter()
        await fn(f"Was sagt die Verordnung? {rng.random()}", prefix=None)
        lat.append(time.perf_counter() - t)

    async def queries():
        # open loop: a new user question every interval, whether or not earlier ones were answered
        pending = []
        while not stop:
            pending.append(asyncio.create_task(one_query()))
            await asyncio.sleep(a.query_interval)
        await asyncio.gather(*pending)

    async def ingest(i):
        await fn([make_chunk(rng) for _ in range(a.chunks)])

    q = asyncio.create_task(queries())
    await asyncio.sleep(1)
    t0 = time.perf_counter()
    await asyncio.gather(*(ingest(i) for i in range(a.files)))
    wall = time.perf_counter() - t0
    stop = True
    await q
    during = lat[2:]  # skip pre-burst samples
    print(
        json.dumps({
            "batch": a.batch,
            "concurrency": a.concurrency,
            "files": a.files,
            "chunks": a.chunks,
            "burst_wall_s": round(wall, 1),
            "queries": len(during),
            "q_p50_s": round(statistics.median(during), 2),
            "q_p95_s": round(pct(during, 95), 2),
            "q_max_s": round(max(during), 2),
        })
    )


p = argparse.ArgumentParser()
p.add_argument("--url", required=True)
p.add_argument("--model", required=True)
p.add_argument("--batch", type=int, default=16)
p.add_argument("--concurrency", type=int, default=0, help="RAG_EMBEDDING_CONCURRENT_REQUESTS (0 = unlimited)")
p.add_argument("--files", type=int, default=6)
p.add_argument("--chunks", type=int, default=300)
p.add_argument("--query-interval", type=float, default=0.5)
asyncio.run(main(p.parse_args()))
