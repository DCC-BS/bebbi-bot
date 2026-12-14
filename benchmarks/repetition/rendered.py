"""Scenarios that match production more closely than the chat endpoint.

The prompt is rendered client-side with prod's template (`examples/tool_chat_template_gemma4.jinja` from the vLLM image)
together with the tools array Open WebUI builds for the seeded office tools, and sent to `/v1/completions`, so the
server's own chat template plays no role. Everything runs inside the vLLM container (`docker exec`), which holds the
tokenizer, the template and the port.

  A  a 60-100k token history of the model's own earlier answers, then a long-output request, thinking off
  B  the model writes a long document as `create_docx` tool-call arguments, thinking on

    uv run python -m benchmarks.repetition.rendered --history history.json --build-history --scenario A --samples 6
"""

import argparse
import json
import subprocess
from pathlib import Path

from benchmarks.repetition.detect import analyze
from benchmarks.repetition.prompts import TOPICS
from benchmarks.repetition.run import ask, table

HERE = Path(__file__).resolve().parent
SEEDED = HERE.parent.parent / "seeder" / "content" / "models" / "default.json"
TEMPLATE = "/vllm-workspace/examples/tool_chat_template_gemma4.jinja"
CONTAINER = "dr-eval-vllm-gemma-1"


def load_tools() -> list:
    return json.loads((HERE / "data" / "tools.json").read_text())


def system_prompt() -> str:
    prompt = json.loads(SEEDED.read_text())[0]["params"]["system"]
    fill = {
        "CURRENT_WEEKDAY": "Montag",
        "CURRENT_DATE": "2026-10-19",
        "CURRENT_TIMEZONE": "Europe/Zurich",
        "USER_NAME": "Test Person",
        "USER_EMAIL": "test@example.org",
    }
    for key, value in fill.items():
        prompt = prompt.replace("{{" + key + "}}", value)
    return prompt


def history_messages(answers: list[str], target_chars: int) -> list:
    msgs, size = [], 0
    for i, answer in enumerate(answers):
        if size >= target_chars:
            break
        topic = TOPICS[i % len(TOPICS)]
        question = f"Frage {i + 1}: Erkläre ausführlich, was die Verwaltung beim Thema {topic} beachten muss."
        msgs += [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
        size += len(question) + len(answer)
    return msgs


def job(name: str, messages: list, thinking: bool, samples: int, max_tokens: int, params: dict | None = None) -> dict:
    return {
        "name": name,
        "messages": [{"role": "system", "content": system_prompt()}, *messages],
        "tools": load_tools(),
        "enable_thinking": thinking,
        "samples": samples,
        "params": {"max_tokens": max_tokens, **(params or {})},
    }


REMOTE = r"""
import json, sys, urllib.request
from concurrent.futures import ThreadPoolExecutor
from transformers import AutoTokenizer

spec = json.load(sys.stdin)
tok = AutoTokenizer.from_pretrained(spec["model"])
template = open(spec["template"]).read()


def run(item):
    job, i = item
    prompt = tok.apply_chat_template(
        job["messages"], tools=job["tools"], chat_template=template, add_generation_prompt=True,
        tokenize=False, enable_thinking=job["enable_thinking"],
    )
    body = {"model": spec["served_name"], "prompt": prompt, "add_special_tokens": False,
            "skip_special_tokens": False, **job["params"]}
    req = urllib.request.Request("http://localhost:8000/v1/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    data = json.load(urllib.request.urlopen(req, timeout=3600))
    c = data["choices"][0]
    return {"name": job["name"], "sample": i, "text": c["text"], "finish_reason": c["finish_reason"],
            "stop_reason": c.get("stop_reason"), "completion_tokens": data["usage"]["completion_tokens"],
            "prompt_tokens": data["usage"]["prompt_tokens"]}


items = [(j, i) for j in spec["jobs"] for i in range(j["samples"])]
with ThreadPoolExecutor(spec["concurrency"]) as pool:
    for row in pool.map(run, items):
        print(json.dumps(row), flush=True)
"""


def execute(jobs: list, concurrency: int = 8, model: str = "RedHatAI/gemma-4-31B-it-NVFP4") -> list[dict]:
    spec = {
        "jobs": jobs,
        "template": TEMPLATE,
        "model": model,
        "served_name": "gemma-4-31b",
        "concurrency": concurrency,
    }
    out = subprocess.run(  # noqa: S603
        ["docker", "exec", "-i", "-e", "HF_HUB_OFFLINE=1", CONTAINER, "python3", "-c", REMOTE],  # noqa: S607
        input=json.dumps(spec),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [json.loads(line) for line in out.splitlines() if line.startswith("{")]


def score(row: dict) -> dict:
    verdict = analyze(row["text"], row["finish_reason"])
    return {
        "case": row["name"],
        "loop": verdict.degenerate,
        "truncated": verdict.truncated,
        "detected": row.get("stop_reason") == "repetition_detected",
        "tokens": row["completion_tokens"],
        "prompt_tokens": row["prompt_tokens"],
        "tool_call": "call:create_docx" in row["text"],
        "unit": verdict.loop.unit[:80] if verdict.loop else "",
        "head": row["text"][:300],
        "tail": row["text"][-300:],
    }


def build_history(path: Path, url: str, key: str, n: int = 40) -> list[str]:
    """Collect the model's own answers once (thinking off); cached in `path`."""
    from concurrent.futures import ThreadPoolExecutor

    from benchmarks.repetition.prompts import Case

    if path.exists():
        return json.loads(path.read_text())
    questions = [
        f"Erkläre ausführlich (ca. 1200 Wörter), was die Verwaltung beim Thema {TOPICS[i % len(TOPICS)]} beachten "
        f"muss. Variante {i + 1}."
        for i in range(n)
    ]
    cases = [Case(f"h{i}", [{"role": "user", "content": q}], "loop") for i, q in enumerate(questions)]
    with ThreadPoolExecutor(8) as pool:
        answers = [
            a["content"] for a in pool.map(lambda c: ask(url, key, "gemma-fast", c, {"max_tokens": 4000}), cases)
        ]
    path.write_text(json.dumps(answers, ensure_ascii=False))
    return answers


SCENARIO_B_PROMPT = (
    "Erstelle ein Word-Dokument «Konzept Digitalisierung der Verwaltung» mit mindestens 12 Kapiteln, "
    "jeweils mehreren ausführlichen Absätzen, einem Inhaltsverzeichnis und zwei Tabellen. Das Dokument soll "
    "mindestens 4000 Wörter lang sein."
)
SCENARIO_A_PROMPT = (
    "Fasse das gesamte bisherige Gespräch in einer Tabelle zusammen und führe danach jedes Thema in einem "
    "eigenen Abschnitt von mindestens 150 Wörtern aus."
)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", choices=["A", "B"], required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--samples", type=int, default=6)
    ap.add_argument("--max-tokens", type=int, default=16000)
    ap.add_argument("--history", default="history.json")
    ap.add_argument("--url", default="http://127.0.0.1:4000/v1")
    ap.add_argument("--key", default="")
    ap.add_argument("--param", action="append", default=[])
    ap.add_argument("--out", default="repetition-results")
    a = ap.parse_args(argv)
    params = {k: json.loads(v) for k, v in (p.split("=", 1) for p in a.param)}
    if a.scenario == "A":
        history = history_messages(build_history(Path(a.history), a.url, a.key), 280_000)
        jobs = [
            job(
                "A-history-long-output",
                [*history, {"role": "user", "content": SCENARIO_A_PROMPT}],
                False,
                a.samples,
                a.max_tokens,
                params,
            )
        ]
    else:
        jobs = [
            job(
                "B-docx-tool-call",
                [{"role": "user", "content": SCENARIO_B_PROMPT}],
                True,
                a.samples,
                a.max_tokens,
                params,
            )
        ]
    rows = [score(r) for r in execute(jobs)]
    Path(a.out).mkdir(parents=True, exist_ok=True)
    Path(a.out, f"{a.label}.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    from benchmarks.repetition.run import summarize

    print(table(f"{a.label} (scenario {a.scenario}, params={params}, n={a.samples})", summarize(rows)))
    print("tool calls emitted:", sum(r["tool_call"] for r in rows), "/", len(rows))


if __name__ == "__main__":
    main()
