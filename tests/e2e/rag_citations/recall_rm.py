"""Retrieval recall on a second corpus: the records-management test of ikeep AG (https://ikeep.com/9ab584/rm-vergleich/).

44 public documents of the Swiss federal administration (laws, ordinances, directives, eCH guides) as PDF/DOCX, and
106 questions answered by GPT agents whose answers two reviewers scored. The reference passages of a question are the
citations in its answers that scored 3 of 3 on factual correctness ("[Q24, Kap. 3.2.3, PDF-Seite 16]", "[Q03,
Art. 6]"), kept when at least two of the three GPT answer variants cite them. The data is not in this repository
(third-party documents); `--data` points to a directory with quellen.json, daten.json (window.RM_DATA of daten.js),
gold.json, queries.json, kbs.json and quellen/<Qxx>.<ext> (see the README section on retrieval settings).

    uv run python -m tests.e2e.rag_citations.recall_rm c2000 --setting prod --data /path/to/ikeep --tag rm-c2000-prod

A reference passage counts as retrieved when a returned chunk comes from its file and either is on its PDF page
(Docling's `page`, 0-based) or contains its article as a heading line ("Art. 6", "## Art. 6 Zweck"). Queries: the
retrieval queries Gemma generates for the question (Open WebUI's query generation, as the chat path does), each
answered with TOP_K_RERANKER chunks; "with-question" adds the question itself. The tool path sends each query as one
query_knowledge_files call (5 chunks).
"""

import argparse
import json
import os
import re
from pathlib import Path

from tests.e2e.rag_citations import e2e, recall

RESULTS = Path(__file__).resolve().parent / "results"


def reference_units(gold: dict) -> dict:
    """{question id: [(source, kind, value)]}, units cited by at least two answer variants where there are such."""
    return {qid: [tuple(u) for u in g["units"]] for qid, g in gold.items()}


def is_hit(unit: tuple, meta: dict, text: str, files: dict) -> bool:
    source, kind, value = unit
    if files.get(meta.get("file_id")) != source:
        return False
    if kind == "page":
        return isinstance(meta.get("page"), int) and meta["page"] + 1 == int(value)
    return bool(re.search(rf"(^|\n)[#*\s]*Art\.\s*{re.escape(str(value))}(?![0-9a-z])", text))


def run(variant: str, setting: str, data: Path, tag: str) -> None:
    c = e2e.client()
    values = recall.SETTINGS[setting]
    recall.set_config(c, values)
    kbs = json.loads((data / "kbs.json").read_text())[variant]
    files = kbs["files"]
    gold = reference_units(json.loads((data / "gold.json").read_text()))
    questions = json.loads((data / "gold.json").read_text())
    queries = json.loads((data / os.environ.get("RM_QUERIES", "queries.json")).read_text())
    cache: dict = {}

    def retrieve(query: str, k: int, k_reranker: int) -> list[tuple[str, dict]]:
        key = (query, k, k_reranker)
        if key not in cache:
            r = c.post(
                "/api/v1/retrieval/query/collection",
                json={"collection_names": [kbs["kb"]], "query": query, "k": k, "k_reranker": k_reranker},
            )
            r.raise_for_status()
            body = r.json()
            cache[key] = list(zip((body.get("documents") or [[]])[0], (body.get("metadatas") or [[]])[0], strict=False))
        return cache[key]

    out = {"variant": variant, "setting": setting, "tag": tag, "corpus": "rm"}
    for path in ("chat", "tool"):
        any_hit = units_hit = units_total = chunks = chars = docs_hit = docs_total = 0
        for qid, units in gold.items():
            run_queries = list(dict.fromkeys(q for qs in queries.get(qid, []) for q in qs))
            if path == "chat" and values.get("add_question"):
                run_queries.append(questions[qid]["question"])
            if path == "chat" and values.get("question_only"):
                run_queries = [questions[qid]["question"]]
            got: dict[str, dict] = {}
            for q in run_queries:
                if path == "chat":
                    docs = retrieve(q, int(values["TOP_K"]), int(values["TOP_K_RERANKER"]))
                else:
                    k = values["tool_k"] or 5
                    docs = retrieve(q, k, values["TOP_K_RERANKER"] if values["tool_k"] else 5)
                for text, meta in docs:
                    got.setdefault(text, meta or {})
            chunks += len(got)
            chars += sum(len(t) for t in got)
            hits = [u for u in units if any(is_hit(u, m, t, files) for t, m in got.items())]
            gold_docs = {u[0] for u in units}
            got_docs = {files.get(m.get("file_id")) for m in got.values()}
            docs_hit += len(gold_docs & got_docs)
            docs_total += len(gold_docs)
            units_hit += len(hits)
            units_total += len(units)
            any_hit += bool(hits)
        n = len(gold)
        out[path] = {
            "questions_with_hit": any_hit,
            "questions": n,
            "unit_recall": round(units_hit / max(units_total, 1), 3),
            "units_hit": units_hit,
            "units": units_total,
            "doc_recall": round(docs_hit / max(docs_total, 1), 3),
            "chunks_per_question": round(chunks / max(n, 1), 1),
            "chars_per_question": round(chars / max(n, 1)),
        }
    recall.set_config(c, recall.PROD)
    with (RESULTS / "recall_rm.jsonl").open("a") as f:
        f.write(json.dumps(out, ensure_ascii=False) + "\n")
    print(json.dumps(out, ensure_ascii=False))


def table() -> None:
    rows = [json.loads(line) for line in (RESULTS / "recall_rm.jsonl").read_text().splitlines() if line.strip()]
    print(
        "| tag | chat: passages | chat: documents | chat chunks / chars | tool: passages | tool: documents | tool chunks / chars |"
    )
    print("|---|---|---|---|---|---|---|")
    for r in rows:
        ch, to = r["chat"], r["tool"]
        print(
            f"| {r['tag']} | {ch['units_hit']}/{ch['units']} ({ch['unit_recall']:.0%}) | {ch.get('doc_recall', 0):.0%} |"
            f" {ch['chunks_per_question']} / {ch['chars_per_question']:,} |"
            f" {to['units_hit']}/{to['units']} ({to['unit_recall']:.0%}) | {to.get('doc_recall', 0):.0%} |"
            f" {to['chunks_per_question']} / {to['chars_per_question']:,} |"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("variant", nargs="?")
    parser.add_argument("--setting", default="prod", choices=sorted(recall.SETTINGS))
    parser.add_argument("--data", type=Path)
    parser.add_argument("--tag")
    parser.add_argument("--table", action="store_true")
    args = parser.parse_args()
    if args.table:
        table()
    else:
        run(args.variant, args.setting, args.data, args.tag)


if __name__ == "__main__":
    main()
