"""Random generations against an OpenAI-compatible endpoint, counting answers with foreign-script characters.

    uv run python -m benchmarks.foreign_script.run --url http://127.0.0.1:18600/v1 --model gemma-4-31b \
        --label v031-spec --n 240

Every request is a different prompt drawn from a seeded generator (task x topic x context size x thinking on/off), so
two runs with the same --seed send the same requests and differ only in the server. Sampling is never set: the server's
defaults apply (Google's 1.0 / 0.95 / 64), as for Open WebUI users. Contexts of 3k and 12k tokens make prompts longer
than --long-prefill-token-threshold, so their prefill is split into chunks.
"""

import argparse
import json
import math
import random
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from benchmarks.foreign_script.detect import foreign
from benchmarks.repetition.prompts import SYSTEM, TOPICS, long_document

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

TASKS = [
    "Schreibe eine E-Mail an die Mitarbeitenden, die über Neuerungen im Bereich {topic} informiert.",
    "Erkläre ausführlich und gut gegliedert, was die Verwaltung beim Thema {topic} beachten muss.",
    "Erstelle eine Liste mit 15 konkreten Massnahmen im Bereich {topic}, je mit kurzer Begründung.",
    "Schreibe eine Medienmitteilung des Kantons Basel-Stadt zu einem neuen Projekt im Bereich {topic}.",
    "Formuliere eine Stellungnahme zu einem Vorstoss im Grossen Rat zum Thema {topic}, mit Pro- und Kontra-Argumenten.",
    "Erstelle eine Markdown-Tabelle mit Chancen, Risiken und Kosten von drei Varianten im Bereich {topic}.",
    "Schreibe ein Python-Skript mit deutschen Kommentaren, das eine CSV-Datei mit Kennzahlen zu {topic} auswertet.",
    "Übersetze diesen Satz ins Englische und Französische und erkläre die Wortwahl: «Die Verwaltung prüft die "
    "Massnahmen im Bereich {topic} bis Ende Jahr.»",
    "Brainstorme 10 kreative Ideen, wie der Kanton die Bevölkerung beim Thema {topic} besser einbeziehen kann.",
    "Schreibe einen kurzen Bericht für die Geschäftsleitung zum Stand im Bereich {topic}, mit Empfehlungen.",
]
CONTEXT_TASKS = [
    "Fasse das folgende Dokument strukturiert zusammen und nenne die wichtigsten Zahlen.",
    "Welche Vorhaben im folgenden Dokument betreffen das Thema {topic}? Liste sie mit Amt, Jahr und Betrag auf.",
    "Schreibe auf Basis des folgenden Dokuments eine Management-Summary von etwa einer Seite.",
]
RARE = -12.0  # logprob of a sampled token below which top_k 64 / top_p 0.95 should never pick it (p < 6e-6)
# Sampling settings whose expected foreign-token count is estimated from the top-20 alternatives at each position
# (--param top_logprobs=20): temperature, top_p, min_p; top_k 64 is wider than the 20 alternatives.
SETTINGS = {
    "default 1.0/0.95": (1.0, 0.95, 0.0),
    "min_p 0.05": (1.0, 0.95, 0.05),
    "min_p 0.1": (1.0, 0.95, 0.1),
    "top_p 0.9": (1.0, 0.9, 0.0),
    "temp 0.7": (0.7, 0.95, 0.0),
}
CONTEXT_CHARS = {"none": 0, "3k": 12_000, "12k": 48_000}


def requests(n: int, seed: int) -> list[dict]:
    rng = random.Random(seed)  # noqa: S311  (deterministic fixtures)
    out = []
    for i in range(n):
        size = rng.choices(list(CONTEXT_CHARS), weights=[6, 2, 2])[0]
        thinking = rng.random() < 0.3
        topic = rng.choice(TOPICS)
        if size == "none":
            text = rng.choice(TASKS).format(topic=topic)
        else:
            doc = long_document(CONTEXT_CHARS[size], seed=rng.randint(0, 10**6))
            text = rng.choice(CONTEXT_TASKS).format(topic=topic) + "\n\n" + doc
        out.append({
            "id": i,
            "context": size,
            "thinking": thinking,
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}],
        })
    return out


def foreign_mass(alternatives: list[dict], temperature: float, top_p: float, min_p: float) -> float:
    """Probability that sampling with these settings draws a foreign-script token at this position.

    The alternatives are vLLM's raw (temperature 1) top logprobs. At temperature 1 the probability left outside them
    counts as non-foreign tail that top_p may keep; at other temperatures only the alternatives are used.
    """
    probs = sorted(
        ((math.exp(a["logprob"] / temperature), bool(foreign(a["token"]))) for a in alternatives), reverse=True
    )
    if temperature != 1.0:
        z = sum(p for p, _ in probs)
        probs = [(p / z, f) for p, f in probs]
    kept, total = [], 0.0
    for p, f in probs:
        if p < min_p * probs[0][0] or total >= top_p:
            break
        kept.append((p, f))
        total += p
    tail = max(0.0, 1.0 - sum(p for p, _ in probs)) if temperature == 1.0 and total < top_p and not min_p else 0.0
    return sum(p for p, f in kept if f) / (total + tail)


def mass_above(t: dict) -> float:
    """Probability of the alternatives ranked above the sampled token: 0.95 or more means outside top_p 0.95."""
    return sum(math.exp(a["logprob"]) for a in t.get("top_logprobs") or [] if a["logprob"] > t["logprob"])


def ask(url: str, key: str, model: str, req: dict, params: dict) -> dict:
    body = {
        "model": model,
        "messages": req["messages"],
        "chat_template_kwargs": {"enable_thinking": req["thinking"]},
        **params,
    }
    r = urllib.request.Request(  # noqa: S310  (configured endpoint)
        url.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    data = json.load(OPENER.open(r, timeout=1800))
    msg = data["choices"][0]["message"]
    logprobs = (data["choices"][0].get("logprobs") or {}).get("content") or []
    return {
        "rare": [(t["token"], round(t["logprob"], 1)) for t in logprobs if t["logprob"] < RARE],
        "foreign_tokens": [
            (t["token"], round(t["logprob"], 2), round(mass_above(t), 3)) for t in logprobs if foreign(t["token"])
        ],
        "expected": {
            name: sum(foreign_mass(t["top_logprobs"], *cfg) for t in logprobs if t.get("top_logprobs"))
            for name, cfg in SETTINGS.items()
        },
        "content": msg.get("content") or "",
        "reasoning": msg.get("reasoning") or msg.get("reasoning_content") or "",
        "finish": data["choices"][0].get("finish_reason"),
        "tokens": data["usage"]["completion_tokens"],
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:18600/v1")
    ap.add_argument("--key", default="x")
    ap.add_argument("--model", default="gemma-4-31b")
    ap.add_argument("--label", required=True)
    ap.add_argument("--n", type=int, default=240)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--max-tokens", type=int, default=3000)
    ap.add_argument("--param", action="append", default=[], help="key=json_value, e.g. logprobs=true")
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--out", default="foreign-script-results")
    a = ap.parse_args(argv)

    params = {"max_tokens": a.max_tokens, **{k: json.loads(v) for k, v in (p.split("=", 1) for p in a.param)}}
    reqs = requests(a.n, a.seed)

    def one(req):
        try:
            ans = ask(a.url, a.key, a.model, req, params)
        except Exception as e:  # count failures, keep going
            return {"id": req["id"], "error": str(e)[:200]}
        hits = foreign(ans["content"]) + foreign(ans["reasoning"])
        return {
            "id": req["id"],
            "context": req["context"],
            "thinking": req["thinking"],
            "finish": ans["finish"],
            "tokens": ans["tokens"],
            "rare": ans["rare"],
            "foreign_tokens": ans["foreign_tokens"],
            "expected": ans["expected"],
            "hits": [{"char": h.char, "script": h.script, "context": h.context} for h in hits],
        }

    started = time.time()
    with ThreadPoolExecutor(a.concurrency) as pool:
        rows = list(pool.map(one, reqs))
    elapsed = time.time() - started
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{a.label}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))

    ok = [r for r in rows if "error" not in r]
    bad = [r for r in ok if r["hits"]]
    tokens = sum(r["tokens"] for r in ok)
    print(f"### {a.label}  params={params}")
    print(f"answers {len(ok)} (errors {len(rows) - len(ok)}), tokens {tokens}, {tokens / elapsed:.0f} tok/s")
    rare = sum(len(r["rare"]) for r in ok)
    print(f"sampled tokens with logprob < {RARE}: {rare} = {rare / max(tokens, 1) * 1e5:.1f} per 100k tokens")
    if any(r["expected"].get("default 1.0/0.95") for r in ok):
        for name in SETTINGS:
            e = sum(r["expected"][name] for r in ok)
            print(f"  expected foreign tokens, {name:17}: {e:6.2f} = {e / tokens * 1e5:5.2f} per 100k tokens")
    print(f"answers with foreign script: {len(bad)} of {len(ok)}; characters {sum(len(r['hits']) for r in bad)}")
    for group in ("none", "3k", "12k"):
        g = [r for r in ok if r["context"] == group]
        print(f"  context {group:4}: {sum(1 for r in g if r['hits'])} of {len(g)}")
    for r in bad[:15]:
        h = r["hits"][0]
        print(f"  #{r['id']} {h['script']} {h['char']!r}: …{h['context']}… logprobs {r['foreign_tokens']}")


if __name__ == "__main__":
    main()
