# Repetition benchmark (Feedback #357)

Measures endless character/text loops of Gemma 4 and the effect of vLLM's per-request `repetition_detection`. Quality guard:
umlauts, exact copies (also a sparse 24-column table), JSON, needle in 30k tokens. `detect.py` is benchmark-only, not a
production filter.

```bash
export REP_KEY="<METER_API_KEY>:<tag>"   # local gateway meter:4000, aliases gemma-fast / gemma-think
flock <lock> uv run python -m benchmarks.repetition.run --label base --samples 8 --kind loop        # also: quality, induced
flock <lock> uv run python -m benchmarks.repetition.run --label on --kind induced \
    --param 'repetition_detection={"max_pattern_size":2,"min_pattern_size":1,"min_count":500}'
# scenarios A and B: prod template + OWUI tools array rendered client-side, POST /v1/completions inside the vLLM container
flock <lock> uv run python -m benchmarks.repetition.rendered --scenario A --label A --history history.json --key "$REP_KEY"
```

`data/tools.json` is the tools array Open WebUI sends for the default model: the seeded office tools plus the builtin tools enabled for it
(`gen_tools.py`, run in the OWUI image). Unit tests: `uv run pytest tests/benchmarks/test_repetition_*.py tests/seeder/test_shipped_content.py`.

## Results (local Gemma 4 31B NVFP4, TP=2, vLLM 0.30, fp8 KV + async scheduling + TRITON_ATTN like prod; sampling = Google defaults)

The guard: `repetition_detection` = `{"max_pattern_size": 2, "min_pattern_size": 1, "min_count": 500}` in the `custom_params` of the
four chat models. It stops an output whose tail is the same 1 or 2 tokens repeated 500 times (` l l l`, ` la la`, `äääää`), i.e. after about 500 to 1000 tokens of collapse.
It does **not** touch tables, lists or tool-call arguments, whose repeating unit is 3 or more tokens (an empty Markdown row is
5 tokens, a `0, ` cell 3). Earlier settings (`max_pattern_size` 64, `min_count` 12 to 48) cut legitimate output (below).

Upper bounds are 95% one-sided (rule of three, 3/n) for zero events.

**False positives (output the user asked for, cut by the guard)**, n = runs per cell, stops / n:

| Case | no guard | 64 / 48 (rejected) | 2 / 500 (chosen) |
|---|---|---|---|
| empty Markdown table, 70 rows | 4/4 complete | **4/4 cut at ~48 rows** | 0/6 cut, complete |
| empty Markdown table, 220 rows | runs on to the cap in 4/4 (the model never ends it) | 4/4 cut at ~48 rows | 0/6 cut |
| Python literal with 120 zeros | complete | **6/6 cut** (150 tokens) | 0/6 cut (398 tokens, complete) |
| `create_xlsx` with 80 empty rows | 1/6 sends 80 rows | **2/6 cut, file would be short** | 0/6 cut, 3/6 send 80 rows |
| sparse 24-column table copy | 6/6 ok | 6/6 ok (48), cut at 12 and 24 | 6/6 ok |
| 5 other quality cases (umlauts, JSON, table copy, long copy, needle in 30k) | 6/6 each | 6/6 each | 4/4 each |
| 9 long-output/context prompts | 0 loops | - | 0 stops in 27 runs (upper 11%) |

Cut runs are the model's own output ended early by vLLM, not a truncation of what the model would have finished. With 2 / 500
no legitimate case was cut in about 100 runs (upper bound about 3%). That is a small sample: a rate below the production
loop rate (see below) is not provable offline, so watch `finished_reason="repetition"` after rollout.

**Loop catching.** Scenario A (a stress test, not a rate estimate): prod template plus the tools array of the default model, a
73k-token history of about 35 near-duplicate essays (the model's own answers on 12 recurring topics), thinking off, 16k max.

| Run | Tools array | n | Loops to the cap | Stopped by guard |
|---|---|---|---|---|
| no guard | 12 office tools | 12 | **5 (42%)**, all ` l l l` / ` la la` | - |
| no guard | 28 tools incl. builtin (time, memory, code interpreter, ask_user, sub-agents) | 12 | 0 | - |
| reviewer rerun, no guard | | 4 | 0 | - |
| guard 2 / 500 | 28 tools | 12 | 1 (an irregular ` l la l l la` mix, no exact repeat) | 2 (at 686 and 1706 tokens) |
| guard 64 / 48 | 12 tools | 8 | 0 | 2 (at 501 and 699 tokens) |

Pooled without the guard, loops ran to the cap in about 6 of 28 runs, and the rate depends on the prompt. The guard stops exact
short cycles after about 200 tokens instead of 16000. It cannot stop an irregular mixture or a sentence-length loop (induced
"repeat this line 3000 times": 4/4 not stopped at 2 / 500, stopped at 64 / 12 to 48). For those only the server-side output cap
(32768 tokens) contains the damage.

Limits: the guard applies to identical 1 to 2 token units. Identical rows or cells (3 or more tokens per unit) are never cut, so a tool call with 500 or more identical rows is bounded only by the 32768-token output cap. A `create_xlsx` call with 200 and 400 empty rows passed 2/4 and 4/4 with 2 / 500 (the model itself fails 1 of 4 at 200); the reviewer's cut at 200 rows did not reproduce with my prompt (0 stops at 2 / 100 in 8 runs), the 2 / 500 setting is the margin. The induced single-token collapse (`la la la`, 3000 times) stopped after 501 tokens in 3/3.

Other sets: chat endpoint with 9 long-output/context prompts, thinking off: 0 loops in 126 runs (upper 2.4%); thinking on: 0 in 24.
Scenario B (`create_docx` tool call, thinking on, prod template): 0 loops in 8 runs, with and without the guard.

Throughput was measured only at concurrency 8 (2 prompts x 8 samples, about 44k tokens): without 404 / 387 tok/s, with the
guard (64 / 24) 379 / 388 / 392 tok/s, within the run-to-run spread of about 5%.

Prod evidence (UAT Grafana, Thursday 2026-10-16): `finished_reason=length` at most 0.5 per minute, mean about 0.005% of
requests; `repetition` is 0 because the parameter is not enabled yet. Loops exist in prod but are rare.

## Reading prod: PromQL (run on the UAT Prometheus/Grafana, no cluster access needed from here)

```promql
# share of requests that ended on max_tokens / max_model_len (candidate loops)
sum(rate(vllm:request_success_total{finished_reason="length"}[1h])) / sum(rate(vllm:request_success_total[1h]))
# requests stopped by repetition_detection, per hour
sum(increase(vllm:request_success_total{finished_reason="repetition"}[1h]))
# output length distribution: share of requests above 10k and above 20k tokens, and p99
1 - sum(rate(vllm:request_generation_tokens_bucket{le="10000"}[1h])) / sum(rate(vllm:request_generation_tokens_count[1h]))
1 - sum(rate(vllm:request_generation_tokens_bucket{le="20000"}[1h])) / sum(rate(vllm:request_generation_tokens_count[1h]))
histogram_quantile(0.99, sum by (le) (rate(vllm:request_generation_tokens_bucket[6h])))
```

Without Prometheus: `kubectl -n tenant-kdkp-kis-vllm-gemma4 port-forward deploy/<vllm deployment> 8000:8000` and
`curl -s localhost:8000/metrics | grep -E 'request_success_total|request_generation_tokens_bucket'` (counters since pod start).
