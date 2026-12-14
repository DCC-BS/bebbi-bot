# Foreign-script benchmark (Chinese, Korean, Cyrillic, Arabic characters in German answers)

Users reported single foreign characters in the middle of German sentences, e.g. «Verwaltungsmوظitende»,
«kontinuier적인», «Planungs过程», «Hitze 您strategie». The foreign token is always a translation of the German word
(موظف = Mitarbeitende, 적인 = -lich, 过程 = Prozess): Gemma 4 code-switches.

Two tools, both run next to a vLLM server (stdlib only; `detect.py` is benchmark-only, not a production filter):

```bash
# sampled: random OWUI-like chats (tasks x topics x 0/3k/12k token documents x thinking), count answers with a foreign script
python -m benchmarks.foreign_script.run --url http://<vllm>:8000/v1 --label X --n 240 --param logprobs=true --param top_logprobs=20
# teacher-forced: the same German answers scored by every configuration, no sampling noise (~75 s per configuration)
python -m benchmarks.foreign_script.teacher build --url http://<vllm>:8000/v1 --corpus corpus.jsonl --n 300
python -m benchmarks.foreign_script.teacher score --url http://<vllm>:8000/v1 --corpus corpus.jsonl --label X \
    [--system system.txt] [--tools tools.json]
```

`teacher score` sends system prompt, question and a fixed German answer with `prompt_logprobs=20` and adds up, at every
answer position, the probability that sampling with the server defaults (temperature 1.0, top_p 0.95, top_k 64) draws
a foreign-script token: the expected number of foreign tokens per 100k generated tokens on that text. Sampled runs see
about 1 answer in 250, too rare to compare settings; the teacher-forced number repeats within about ±0.05.

## Results (2026-10-22, local 2x RTX 4090, TP=2; corpus: 177 chats without document, 147k answer tokens)

Sampled, 960 to 1200 answers per server: the symptom appears on v0.30 (1 of 480), v0.31 with and without speculative
decoding (3 of 1200, 7 of 960) and v0.32; no sampled token ever had a logprob below -12 (no sampler leak).

Teacher-forced, expected foreign tokens per 100k with Google's default sampling:

| What differs | per 100k |
|---|---|
| **BF16** (unquantized, CPU offload) | **0.27** |
| Hugging Face transformers BF16 on the 5 worst answers | same as vLLM BF16 (0.084 vs 0.077, 0.066 vs 0.070, 0.066 vs 0.070, 0.014 vs 0.020) |
| FP8-block (`RedHatAI/gemma-4-31B-it-FP8-block`, UAT) | 0.31, 0.33, 0.33 |
| NVFP4 (`RedHatAI/gemma-4-31B-it-NVFP4`, local), FP8 KV cache | 0.75, 0.66 |
| NVFP4, bf16 KV cache | 0.65 |
| W4A16 QAT (`google/gemma-4-31B-it-qat-w4a16-ct`, test) | 0.77 |
| FP8-block, Oct 2 system prompt (1.7k characters) | 0.39 |
| FP8-block, current system prompt (4.3k characters) | 0.51, 0.50 |
| FP8-block, current system prompt + the 28 tools Open WebUI sends | 0.48 |
| FP8-block, current prompt + «Bleib in dieser Sprache und ihrer Schrift … (z. B. Chinesisch, …)» | 0.42 |
| FP8-block, current prompt + the same line without naming scripts | 0.50 |

The same few positions dominate in every configuration: «予算» (Budget) 8 to 15%, «서비스» (Service), «변경» (Änderung),
«эксплуа…» (Betrieb), «قيمة» (Wert) 3 to 17% at a single position each.

Conclusions:
- **Gemma 4 31B itself** gives a translation of the German word 3 to 15% at some positions; the Hugging Face reference
  implementation agrees with vLLM, so this is not a vLLM bug.
- **Not the cause**: vLLM version (0.30, 0.31, 0.32), speculative decoding, FP8 KV cache, `--override-generation-config
  max_new_tokens`, `--long-prefill-token-threshold`, `repetition_detection` (only stops, never changes tokens), chat
  template (identical for one turn; the vLLM example adds an empty thought block to earlier assistant turns only).
- **Amplifiers**: 4-bit weights (NVFP4, W4A16 QAT) about 2.5x; the longer system prompt since mid-October about 1.5x.
  UAT's FP8-block is as good as BF16.
- **Sampling** would only reduce it (per 100k on FP8-block + current prompt: default 0.50, `min_p` 0.05 0.44, `min_p`
  0.1 0.28, `top_p` 0.9 0.47, temperature 0.7 0.19); no setting removes it, because the foreign token is often a
  sizeable share of the top token. Sampling stays at Google's defaults.

At 0.5 per 100k tokens and about 600 tokens per answer, roughly 1 answer in 300 has a foreign token on UAT, about 1 in
140 on the test cluster (W4A16 at 0.77 times the prompt factor 1.5, an estimate).

Unit tests: `uv run pytest tests/benchmarks/test_foreign_script_detect.py`.
