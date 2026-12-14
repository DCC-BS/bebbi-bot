"""Teacher-forced foreign-script probability: the same German answers scored by every server configuration.

Sampled runs see a foreign token in about 1 of 250 answers, too rare to compare configurations. Here every
configuration reads the identical text (system prompt, question, a German answer) with prompt_logprobs=20, and at
every answer position we add up the probability that sampling with the server's defaults (temperature 1.0, top_p 0.95,
top_k 64) would draw a foreign-script token. The sum per 100k positions is the expected foreign-token rate of that
configuration on that text, without sampling noise.

    # once: answers from any server, foreign-free ones kept
    python -m benchmarks.foreign_script.teacher build --url http://fs-vllm:8000/v1 --n 300 --corpus /out/corpus.jsonl
    # per configuration
    python -m benchmarks.foreign_script.teacher score --url http://fs-vllm:8000/v1 --corpus /out/corpus.jsonl --label X
"""

import argparse
import json
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from benchmarks.foreign_script.detect import foreign
from benchmarks.foreign_script.run import SETTINGS, ask, foreign_mass, requests

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def post(url: str, path: str, body: dict) -> dict:
    r = urllib.request.Request(  # noqa: S310  (configured endpoint)
        url.rstrip("/").removesuffix("/v1") + path,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    return json.load(OPENER.open(r, timeout=1800))


def build(a) -> None:
    reqs = [r for r in requests(a.n * 2, a.seed) if not r["thinking"]][: a.n]

    def one(req):
        ans = ask(a.url, "x", a.model, req, {"max_tokens": 1500})
        if ans["finish"] != "stop" or foreign(ans["content"]):
            return None
        return {"id": req["id"], "messages": req["messages"], "answer": ans["content"]}

    with ThreadPoolExecutor(a.concurrency) as pool:
        items = [x for x in pool.map(one, reqs) if x]
    Path(a.corpus).write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items))
    print(f"corpus: {len(items)} answers")


def score_item(url: str, model: str, item: dict, system: str | None = None, tools: list | None = None) -> dict:
    messages = [*item["messages"], {"role": "assistant", "content": item["answer"]}]
    if system is not None:
        messages[0] = {"role": "system", "content": system}
    data = post(
        url,
        "/v1/chat/completions",
        {
            "model": model,
            "messages": messages,
            "continue_final_message": True,
            "add_generation_prompt": False,
            "chat_template_kwargs": {"enable_thinking": False},
            "max_tokens": 1,
            "prompt_logprobs": 20,
            **({"tools": tools} if tools else {}),
        },
    )
    answer_len = len(
        post(url, "/tokenize", {"model": model, "prompt": item["answer"], "add_special_tokens": False})["tokens"]
    )
    positions = [p for p in data["prompt_logprobs"][-answer_len:] if p]
    mass, top_foreign, worst, by_setting = 0.0, 0, (0.0, ""), {}
    for pos in positions:
        alts = [{"token": v.get("decoded_token") or "", "logprob": v["logprob"]} for v in pos.values()]
        alts = sorted(alts, key=lambda x: -x["logprob"])[:20]
        m = foreign_mass(alts, 1.0, 0.95, 0.0)
        mass += m
        for name, cfg in SETTINGS.items():
            by_setting[name] = by_setting.get(name, 0.0) + foreign_mass(alts, *cfg)
        top_foreign += bool(alts and foreign(alts[0]["token"]))
        if m > worst[0]:
            worst = (m, next(x["token"] for x in alts if foreign(x["token"])))
    return {
        "id": item["id"],
        "positions": len(positions),
        "mass": mass,
        "top_foreign": top_foreign,
        "worst": worst,
        "by_setting": by_setting,
    }


def score(a) -> None:
    # Chats without a document: prompt_logprobs materializes full-vocabulary logits for every prompt position, which
    # does not fit next to 12k-token documents on 24 GB GPUs.
    items = [json.loads(line) for line in Path(a.corpus).read_text().splitlines()]
    items = [it for it in items if len(it["messages"][-1]["content"]) < 2000][: a.n]
    system = Path(a.system).read_text() if a.system else None
    tools = json.loads(Path(a.tools).read_text()) if a.tools else None
    started = time.time()
    with ThreadPoolExecutor(a.concurrency) as pool:
        rows = list(pool.map(lambda it: score_item(a.url, a.model, it, system, tools), items))
    positions = sum(r["positions"] for r in rows)
    mass = sum(r["mass"] for r in rows)
    # Spread: the per-answer masses are very skewed, so report how much the top 5 answers contribute.
    top5 = sum(sorted((r["mass"] for r in rows), reverse=True)[:5])
    out = Path(a.corpus).with_name(f"teacher-{a.label}.jsonl")
    out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    print(
        f"{a.label:28} positions {positions:7d}  expected foreign {mass:6.2f} = {mass / positions * 1e5:6.2f} per 100k"
        f"  (top 5 answers {top5:5.2f})  positions with a foreign top-1 {sum(r['top_foreign'] for r in rows)}"
        f"  [{time.time() - started:.0f} s]"
    )
    per = {n: sum(r["by_setting"].get(n, 0.0) for r in rows) / positions * 1e5 for n in SETTINGS}
    print("  per 100k by setting: " + ", ".join(f"{n} {v:.2f}" for n, v in per.items()))
    worst = sorted(rows, key=lambda r: -r["worst"][0])[:5]
    print("  worst positions: " + ", ".join(f"#{r['id']} {r['worst'][1]!r} {r['worst'][0]:.3f}" for r in worst))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["build", "score"])
    ap.add_argument("--url", default="http://fs-vllm:8000/v1")
    ap.add_argument("--model", default="gemma-4-31b")
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--label", default="run")
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--seed", type=int, default=5)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--system", help="file with a system prompt that replaces the corpus one (same answers)")
    ap.add_argument("--tools", help="JSON file with a tools array sent along, as Open WebUI does")
    a = ap.parse_args(argv)
    build(a) if a.cmd == "build" else score(a)


if __name__ == "__main__":
    main()
