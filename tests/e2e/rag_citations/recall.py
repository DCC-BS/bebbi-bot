"""Retrieval recall for RAG settings, without the model: does the passage that holds a fact come back?

    uv run python -m tests.e2e.rag_citations.recall index c2000          # a knowledge base chunked with variant c2000
    uv run python -m tests.e2e.rag_citations.recall run c2000 --setting prod --tag c2000-prod
    uv run python -m tests.e2e.rag_citations.recall table

The queries are the real ones Gemma used in the e2e runs (recall_queries.json, collected from base/fix kb-chat and
kb-model chats): for the chat path the queries Open WebUI generated (`queries_generated`, up to three per message,
each answered with TOP_K_RERANKER chunks, merged), for the workspace-model path the `query_knowledge_files` calls
(count chunks each). A fact counts as found in a run when any chunk returned for that run's queries contains one of
its texts (cases_knowledge.json, `where`); recall is over all runs of all facts.

Retrieval settings are Open WebUI's global config (set through /api/v1/retrieval/config/update before each run, so run
nothing else on the stack meanwhile); chunking is fixed when a file is processed, so each chunk variant has its own
knowledge base (`index`). Queries go through /api/v1/retrieval/query/collection, which runs the same hybrid search
and reranking as chat and tool. The embedding query prefix is an environment variable (RAG_EMBEDDING_QUERY_PREFIX):
recreate the container with it and run again.
"""

import argparse
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from tests.e2e.rag_citations import e2e

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
STATE = Path(os.environ.get("RECALL_STATE", RESULTS / "recall-kbs.json"))

CHUNKS: dict[str, dict[str, Any]] = {  # TEXT_SPLITTER character, sizes in characters
    "c2000": {
        "CHUNK_SIZE": 2000,
        "CHUNK_OVERLAP": 200,
        "CHUNK_MIN_SIZE_TARGET": 2000,
        "ENABLE_MARKDOWN_HEADER_TEXT_SPLITTER": True,
    },
    "c1000": {
        "CHUNK_SIZE": 1000,
        "CHUNK_OVERLAP": 150,
        "CHUNK_MIN_SIZE_TARGET": 1000,
        "ENABLE_MARKDOWN_HEADER_TEXT_SPLITTER": True,
    },
    "c600": {
        "CHUNK_SIZE": 600,
        "CHUNK_OVERLAP": 100,
        "CHUNK_MIN_SIZE_TARGET": 600,
        "ENABLE_MARKDOWN_HEADER_TEXT_SPLITTER": True,
    },
    "c1000-nomerge": {
        "CHUNK_SIZE": 1000,
        "CHUNK_OVERLAP": 150,
        "CHUNK_MIN_SIZE_TARGET": 0,
        "ENABLE_MARKDOWN_HEADER_TEXT_SPLITTER": True,
    },
    "c2000-plain": {
        "CHUNK_SIZE": 2000,
        "CHUNK_OVERLAP": 200,
        "CHUNK_MIN_SIZE_TARGET": 0,
        "ENABLE_MARKDOWN_HEADER_TEXT_SPLITTER": False,
    },
}

PROD: dict[str, Any] = {
    "ENABLE_RAG_HYBRID_SEARCH": True,
    "ENABLE_RAG_HYBRID_SEARCH_ENRICHED_TEXTS": True,
    "HYBRID_BM25_WEIGHT": 0.5,
    "TOP_K": 20,
    "TOP_K_RERANKER": 5,
    "RELEVANCE_THRESHOLD": 0.0,
    "RAG_RERANKING_ENGINE": "external",
}
# Query-time settings; "tool_k" is the candidate count of the workspace-model path (query_knowledge_files passes its
# `count` as k, so TOP_K does not apply there; None = as Open WebUI does it).
SETTINGS: dict[str, dict[str, Any]] = {
    "prod": {**PROD, "tool_k": None},
    "vector": {**PROD, "ENABLE_RAG_HYBRID_SEARCH": False, "tool_k": None},
    "vector-rerank": {**PROD, "HYBRID_BM25_WEIGHT": 0.0, "tool_k": None},
    "native": {**PROD, "ENABLE_RAG_HYBRID_SEARCH_ENRICHED_TEXTS": False, "tool_k": None},
    "bm25-0.3": {**PROD, "HYBRID_BM25_WEIGHT": 0.3, "tool_k": None},
    "bm25-0.7": {**PROD, "HYBRID_BM25_WEIGHT": 0.7, "tool_k": None},
    "norerank": {**PROD, "RAG_RERANKING_ENGINE": "", "tool_k": None},
    "topk50": {**PROD, "TOP_K": 50, "tool_k": None},
    "topn8": {**PROD, "TOP_K_RERANKER": 8, "tool_k": None},
    "tool-k20": {**PROD, "tool_k": 20},
    "tool-k20-topn8": {**PROD, "TOP_K_RERANKER": 8, "tool_k": 20},
    "topn10": {**PROD, "TOP_K_RERANKER": 10, "tool_k": None},
    "tool-k20-topn10": {**PROD, "TOP_K_RERANKER": 10, "tool_k": 20},
    # production since 2026-11-20: pgvector's native hybrid search instead of the in-process BM25 over enriched texts
    "native-tool-k20-topn10": {
        **PROD,
        "ENABLE_RAG_HYBRID_SEARCH_ENRICHED_TEXTS": False,
        "TOP_K_RERANKER": 10,
        "tool_k": 20,
    },
    "tool-k30-topn16": {**PROD, "TOP_K": 30, "TOP_K_RERANKER": 16, "tool_k": 30},
    "with-question-topn10": {**PROD, "TOP_K_RERANKER": 10, "tool_k": 20, "add_question": True},
    "question-only": {**PROD, "tool_k": None, "question_only": True},
    "question-only-topn10": {**PROD, "TOP_K_RERANKER": 10, "tool_k": 20, "question_only": True},
    # chat path: also search with the user's question itself (Open WebUI uses only the generated queries)
    "with-question": {**PROD, "tool_k": None, "add_question": True},
}


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def load_state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def set_config(c, values: dict) -> None:
    form = {k: v for k, v in values.items() if k not in ("tool_k", "add_question", "question_only")}
    if form.get("RAG_RERANKING_ENGINE"):
        form |= {
            "RAG_RERANKING_MODEL": "qwen3-reranker",
            "RAG_EXTERNAL_RERANKER_URL": "http://ragcit-rerank:8000/v1/rerank",
            "RAG_EXTERNAL_RERANKER_API_KEY": "sk-local",
        }
    else:
        form |= {"RAG_RERANKING_MODEL": ""}
    c.post("/api/v1/retrieval/config/update", json=form).raise_for_status()


def index(variant: str) -> None:
    c = e2e.client()
    set_config(c, CHUNKS[variant])
    name = f"Recall {variant}"
    kb = c.post("/api/v1/knowledge/create", json={"name": name, "description": "recall", "access_grants": []})
    kb.raise_for_status()
    kb = kb.json()
    for path in sorted(e2e.CORPUS.glob("*.md")):
        r = c.post(
            "/api/v1/files/",
            params={"process": "true", "process_in_background": "false"},
            files={"file": (f"{path.stem}.md", path.read_bytes(), "text/markdown")},
        )
        r.raise_for_status()
        c.post(f"/api/v1/knowledge/{kb['id']}/file/add", json={"file_id": r.json()["id"]}).raise_for_status()
    set_config(c, CHUNKS["c2000"])  # back to production chunking for anything else on the stack
    state = load_state()
    state[variant] = kb["id"]
    STATE.write_text(json.dumps(state, indent=1))
    print(f"{variant}: knowledge base {kb['id']}")


def run(variant: str, setting: str, tag: str) -> dict:  # noqa: C901 (one loop per path, kept together)
    c = e2e.client()
    collection = load_state()[variant]
    values = SETTINGS[setting]
    set_config(c, values)
    cases = {case["id"]: case for case in json.loads((HERE / "cases_knowledge.json").read_text())}
    queries = json.loads(Path(os.environ.get("RECALL_QUERIES", HERE / "recall_queries.json")).read_text())
    cache: dict[tuple, list[str]] = {}

    def retrieve(query: str, k: int, k_reranker: int) -> list[str]:
        key = (query, k, k_reranker)
        if key not in cache:
            r = c.post(
                "/api/v1/retrieval/query/collection",
                json={"collection_names": [collection], "query": query, "k": k, "k_reranker": k_reranker},
            )
            r.raise_for_status()
            cache[key] = (r.json().get("documents") or [[]])[0]
        return cache[key]

    started = time.time()
    out = {"variant": variant, "setting": setting, "tag": tag}
    for path in ("chat", "tool"):
        found = total = chunks = chars = 0
        misses = []
        for cid, runs in queries.items():
            for run_queries in runs[path]:
                documents: dict[str, None] = {}
                if path == "chat" and values.get("add_question"):
                    run_queries = [*run_queries, cases[cid]["question"]]
                if path == "chat" and values.get("question_only"):
                    run_queries = [cases[cid]["question"]]
                for q in run_queries:
                    if path == "chat":
                        docs = retrieve(q, int(values["TOP_K"]), int(values["TOP_K_RERANKER"]))
                    else:
                        count = int(q.get("count") or 5)
                        k = values["tool_k"] or count
                        docs = retrieve(
                            q["query"], int(k), int(values["TOP_K_RERANKER"]) if values["tool_k"] else count
                        )
                    documents.update(dict.fromkeys(docs))
                text = [norm(d) for d in documents]
                chunks += len(documents)
                chars += sum(len(d) for d in documents)
                for i, fact in enumerate(cases[cid]["facts"]):
                    total += 1
                    hit = any(norm(needle) in d for _, needle in fact["where"] for d in text)
                    found += hit
                    if not hit:
                        misses.append(f"{cid}#{i}")
        runs_n = sum(len(r[path]) for r in queries.values())
        out[path] = {
            "recall": round(found / max(total, 1), 3),
            "found": found,
            "facts": total,
            "chunks_per_run": round(chunks / max(runs_n, 1), 1),
            "chars_per_run": round(chars / max(runs_n, 1)),
            "misses": sorted(set(misses)),
        }
    out["seconds"] = round(time.time() - started)
    set_config(c, PROD)
    with Path(os.environ.get("RECALL_OUT", RESULTS / "recall.jsonl")).open("a") as f:
        f.write(json.dumps(out, ensure_ascii=False) + "\n")
    print(
        json.dumps(
            {
                k: (v if not isinstance(v, dict) else {x: y for x, y in v.items() if x != "misses"})
                for k, v in out.items()
            },
            ensure_ascii=False,
        )
    )
    return out


def table() -> None:
    rows = [json.loads(line) for line in (RESULTS / "recall.jsonl").read_text().splitlines() if line.strip()]
    print("| tag | chunks | setting | chat recall | chat chunks / chars | tool recall | tool chunks / chars |")
    print("|---|---|---|---|---|---|---|")
    for r in rows:
        ch, to = r["chat"], r["tool"]
        print(
            f"| {r['tag']} | {r['variant']} | {r['setting']} | {ch['found']}/{ch['facts']} ({ch['recall']:.0%}) |"
            f" {ch['chunks_per_run']} / {ch['chars_per_run']:,} | {to['found']}/{to['facts']} ({to['recall']:.0%}) |"
            f" {to['chunks_per_run']} / {to['chars_per_run']:,} |"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_index = sub.add_parser("index")
    p_index.add_argument("variant", choices=sorted(CHUNKS))
    p_run = sub.add_parser("run")
    p_run.add_argument("variant", choices=sorted(CHUNKS))
    p_run.add_argument("--setting", choices=sorted(SETTINGS), default="prod")
    p_run.add_argument("--tag", required=True)
    sub.add_parser("table")
    args = parser.parse_args()
    if args.cmd == "index":
        index(args.variant)
    elif args.cmd == "run":
        run(args.variant, args.setting, args.tag)
    else:
        table()


if __name__ == "__main__":
    main()
