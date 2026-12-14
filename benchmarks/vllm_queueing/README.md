# vLLM queueing benchmark

Reproduces the UAT symptom "minutes before the first token while KV cache and max-num-seqs are far from full":
a few huge prompts (40-126k tokens) arrive among many short chats (1-3k tokens). The benchmark reports
time-to-first-token (TTFT) percentiles per request class and overall token throughput.

Run it next to the server (the vLLM image already ships aiohttp), from the directory that contains `benchmarks/`:

```sh
python3 -m benchmarks.vllm_queueing.run --base-url http://localhost:8000 --model gemma-4-31b \
    --duration 90 --n-long 3 --long-tokens 40000 60000 --short-rate 0.5 --out result.json
```

The model name must match `--served-model-name`. Prompts start with a random nonce, so the prefix cache cannot
hide the prefill cost. The run is deterministic per `--seed`; the same seed gives the same arrival plan across
server configurations. Peak `num_requests_running`, `num_requests_waiting` and `kv_cache_usage_perc` are
scraped from `/metrics` once a second.

Compare server flags one at a time with the same seed. Treat absolute numbers as specific to the GPU; only the
relative change of short-request TTFT p95 against the baseline carries over.

Unit tests (percentiles, summaries, schedule): `uv run pytest tests/benchmarks/test_vllm_queueing_benchmark.py`.

## Results (local, 2x4090, TP2, NVFP4, no speculative decoding)

Budget scaled to 4096 and long prompts to 28-36k tokens so the long/budget ratio matches UAT (about 8 steps).
KV cache peaked at 68%, no preemptions, as in UAT. Short-request TTFT p95, two seeds (~37 shorts each):

| Config | seed 1 | seed 2 |
|---|---|---|
| base (budget 4096) | 12.8 s | 18.4 s |
| `--long-prefill-token-threshold 512` | 3.4 s | 4.7 s |
| `--long-prefill-token-threshold 1024` | 3.8 s | 6.7 s |

Long-prompt TTFT p95 gets 30-60% slower. Short e2e p95 improves only modestly (decodes share steps with the chunks).
"Throughput unchanged" (about 18-21 completion tok/s) only reflects the offered load, which was identical; it is not a
capacity measurement.

A KV-saturated run (budget 8192, three 45-65k prompts, KV 99%) also cut short TTFT p95 from 50 s to 28-30 s, but with
2-4 preemptions and 2-6% longer wall time. Do not read that as a free win; UAT KV stays near 52%.

`--max-num-batched-tokens` below 2496 does not start on Gemma 4.

## Rolling out to UAT and verifying

UAT runs tag `vllm-gemma4-uat` (f684341, v0.26.0). Ship the flag as its own tag move after the v0.30 upgrade has
settled, or cherry-picked onto the current uat commit; do not bundle it with v0.30 or fb357 (same command list).

Compare 5+ working days before and after: queue time p95 and p50, TTFT p50, inter-token latency p95
(`vllm:inter_token_latency_seconds`), prefill time p99 (`vllm:request_prefill_time_seconds`) and
`vllm:num_preemptions_total` (must stay 0). TTFT p95 may fall less, or even rise, because long prompts get slower. The
108 s and 155 s figures are bucket-interpolated histogram quantiles, not exact.

## Output cap under many concurrent chats (`chat_load.py`, 2026-10-23)

`chat_load.py` runs N closed-loop users with Open WebUI-like German chats (no `max_tokens`, `repetition_detection` as
seeded), optionally with a share of runaway loops (a list the model continues forever, one sentence per unit, so
`repetition_detection` does not stop it), for a fixed window; open requests are cancelled at the end.

```sh
python3 -m benchmarks.vllm_queueing.chat_load --base-url http://localhost:8000 --model gemma-4-31b \
    --users 100 --requests 3000 --duration 420 --grace 90 [--loop-share 0.03]
```

Local, prod flags (v0.31.0, drafter, fp8 KV, async scheduling, budget 8192, long-prefill threshold 2048, vLLM example
template), NVFP4 on 2x4090, max-num-seqs 128. KV cache holds 84k tokens; an H100 at UAT settings holds roughly 290k
(about 40 GiB next to the FP8 weights), so **30 local users stand for about 100 on one H100**. 7-minute window:

| Run | normal answers completed | output tok/s of normal answers | TTFT p50 / p95 plain chats | TPOT p50 | preemptions |
|---|---|---|---|---|---|
| cap 32768 (today), normal chats | 187 | 406 | 23 s / 49 s | 42 ms | 6 |
| no cap | 187 | 402 | 24 s / 46 s | 43 ms | 9 |
| cap 4096 | 186 | 401 | 25 s / 45 s | 44 ms | 6 |
| 3% loops, no cap | 101 | 203 | 29 s / 74 s | 32 ms | 1 |
| 3% loops, cap 32768 | 103 | 204 | 29 s / 68 s | 35 ms | 0 |
| 3% loops, cap 4096 | 170 | (465 incl. loops) | 27 s / 48 s | 39 ms | 3 |
| cap 32768, normal chats, no drafter | 179 | 367 | 7.5 s / 31 s | 64 ms | 4 |

- The cap costs nothing for normal chats: vLLM does not reserve KV cache for it, only actual tokens count.
- It only bounds what a runaway costs. A loop holds a slot and grows its KV cache until the cap: at about 35 ms per
  token that is 2.4 min at 4096, 9.5 min at 16384, 19 min at 32768 and hours without a cap (UAT max-model-len 256k).
  In a 7-minute window 32768 therefore looks like no cap: 3% loops halve the answers of everyone else and raise TTFT
  p95 by half. At 4096 the same loops end after 140 s and the others barely notice.
- Loops of 1 to 2 tokens (` l l l`) are stopped earlier by `repetition_detection` (benchmarks/repetition); sentence and
  row loops are bounded only by the cap. The largest legitimate outputs on this endpoint stay below 10k tokens.
- At this load the server is KV-bound (KV 96-100%, 20 waiting): queueing, not decode speed, sets TTFT. The drafter
  raises throughput (+10%) and per-user speed (42 vs 64 ms per token) but more than triples the median TTFT here
  (23 vs 7.5 s) — worth measuring on the H100 before sizing for 100 users.

Absolute numbers are this GPU's; run the same command against the test cluster or UAT off-hours (`--users 100`) for
H100 figures.
