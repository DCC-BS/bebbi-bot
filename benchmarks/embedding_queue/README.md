# Embedding queue benchmark

Measures how long a user's query embedding waits while knowledge-base files are being ingested, using
Open WebUI's own `get_embedding_function` (so a future OWUI change to batching or concurrency shows up here).
See the docstring in `bench.py` for the `docker run` line. Compare `--concurrency 0` (OWUI default, unlimited)
with `--concurrency 2` (our `RAG_EMBEDDING_CONCURRENT_REQUESTS`, set by the seeder).

Measured against the local Qwen3-Embedding-0.6B (vLLM v0.30.0, eager, GPU shared), 6 files x 150 chunks of ~2000 chars,
batch 16, a query every 0.5 s:

| concurrency | burst wall | query p50 | query p95 |
|---|---|---|---|
| 0 (default) | 18.1 s | 9.15 s | 16.9 s |
| 4 | 18.1 s | 7.14 s | 7.59 s |
| 2 | 17.9 s | 3.56 s | 3.77 s |
| 1 | 18.0 s | 1.73 s | 1.89 s |

One file of 300 chunks: concurrency 0 = 6.2 s wall / query p95 5.68 s; 2 = 6.0 s / 0.54 s; 1 = 6.6 s / 0.31 s.

## Semantics

`RAG_EMBEDDING_CONCURRENT_REQUESTS` limits in-flight requests **per file** (OWUI creates the semaphore per
`embedding_function(list)` call), per pod. F files being ingested at once put F x 2 x 16 = 32F sequences ahead of a
query. Concurrency 2 x batch 16 = 32 = the embedding server's `--max-num-seqs`, i.e. one full engine batch per file.
Many simultaneous files can still queue; this bounds the burst, it does not prioritise queries.

The env var only seeds a fresh database (PersistentConfig). The live value is set by the seeder
(`seeder/content/configs/embedding.json`).
