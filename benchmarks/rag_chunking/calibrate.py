"""Pick RAG_RELEVANCE_THRESHOLD from the reranker scores of a test knowledge base.

Standard library only. See RERANKER_CALIBRATION.md.

    OWUI_TOKEN=<admin api key> python -m benchmarks.rag_chunking.calibrate --url https://TEST-HOST --collection <knowledge id>
"""

import argparse
import json
import os
import pathlib
import urllib.request

QUESTIONS = pathlib.Path(__file__).resolve().parents[2] / "tests" / "data" / "rag_tables" / "questions.json"


def pick_threshold(results: list[tuple[float | None, list[float]]], min_recall: float) -> dict:
    """Highest threshold that still finds the gold chunk for `min_recall` of the answerable questions.

    `results` has one entry per question: the best reranker score among its gold chunks (None for a
    question without an answer) and the scores of the other chunks returned for it.
    """
    gold = sorted(g for g, _ in results if g is not None)
    others = [s for _, scores in results for s in scores]
    need = min_recall * len(gold)
    # A threshold t keeps the questions whose best gold score is >= t; candidates are those scores.
    threshold = next((t for t in reversed(gold) if sum(g >= t for g in gold) >= need), gold[0] if gold else 0.0)
    return {
        "threshold": threshold,
        "recall": sum(g >= threshold for g in gold) / len(gold) if gold else 0.0,
        "non_gold_removed": sum(s < threshold for s in others) / len(others) if others else 0.0,
    }


def _post(url: str, token: str, body: dict) -> dict:
    req = urllib.request.Request(  # noqa: S310  (URL is given by the operator)
        url,
        json.dumps(body).encode(),
        {"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
    )
    return json.load(urllib.request.urlopen(req, timeout=120))  # noqa: S310


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True, help="Open WebUI base URL of the TEST environment")
    ap.add_argument("--collection", required=True, help="knowledge base id the fixtures were uploaded to")
    ap.add_argument("--min-recall", type=float, default=0.95)
    a = ap.parse_args()
    token = os.environ["OWUI_TOKEN"]  # not an argument: keeps the key out of shell history and ps

    results = []
    for q in json.loads(QUESTIONS.read_text(encoding="utf-8")):
        # r must be 0 (the server config must have RAG_RELEVANCE_THRESHOLD=0 while calibrating) so
        # nothing is filtered; k_reranker=20 returns the scores of up to 20 chunks.
        res = _post(
            a.url.rstrip("/") + "/api/v1/retrieval/query/collection",
            token,
            {"collection_names": [a.collection], "query": q["question"], "k": 20, "k_reranker": 20},
        )
        docs, scores = res["documents"][0], res["distances"][0]
        evidence = q["evidence"]
        gold = [s for d, s in zip(docs, scores, strict=True) if evidence and all(e in d for e in evidence)]
        rest = [s for d, s in zip(docs, scores, strict=True) if not (evidence and all(e in d for e in evidence))]
        # Answerable but not found at all counts as a miss at every threshold.
        results.append(((max(gold) if gold else float("-inf")) if evidence else None, rest))
        if evidence and not gold:
            print(f"{q['id']}: no gold chunk among the 20 returned")
    print(json.dumps(pick_threshold(results, a.min_recall), indent=2))


if __name__ == "__main__":
    main()
