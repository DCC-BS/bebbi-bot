# ruff: noqa: S310  (EMBED_URL is our own http endpoint)
"""Retrieval eval for tables in German admin documents.

Runs the splitting and hybrid-retrieval steps of Open WebUI v0.12.3 (its own functions, imported from
the image) over the fixtures in tests/data/rag_tables and the embedding model of the local eval stack.
Run it inside the Open WebUI image, see README.md.

The reranker is not part of the local stack: the final ranking uses the cosine similarity of the
embeddings, which is what Open WebUI does when no reranker is configured.
"""

import argparse
import asyncio
import hashlib
import json
import os
import pathlib
import urllib.error
import urllib.request

import numpy as np
from langchain_core.documents import Document
from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

from benchmarks.rag_chunking.tables import headerless_table_chunks, split_tables

DATA = pathlib.Path(__file__).resolve().parents[2] / "tests" / "data" / "rag_tables"
EMBED_URL = os.environ.get("EMBED_URL", "http://vllm-embed:8000/v1/embeddings")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "qwen3-embedding")
CACHE = pathlib.Path(os.environ.get("EMBED_CACHE", "embed-cache"))

# What the chart sets today (the deployment's apps/ki-app-openweb-ui values).
PRODUCTION = {
    "chunk_size": 2000,
    "chunk_overlap": 200,
    "chunk_min_size_target": 2000,
    "markdown_header_splitter": True,
    "bm25_weight": 0.5,
    "k": 20,
    "k_reranker": 5,
    "relevance_threshold": 0.0,
    "enriched_texts": True,
}


TRUNCATED: list[int] = []


def _embed_one(text: str) -> np.ndarray:
    req = urllib.request.Request(
        EMBED_URL,
        json.dumps({"model": EMBED_MODEL, "input": [text]}).encode(),
        {"Content-Type": "application/json"},
    )
    return np.array(json.load(urllib.request.urlopen(req, timeout=300))["data"][0]["embedding"], dtype=np.float32)


PROD_EMBED_WINDOW = 1100  # --max-model-len of the production embedding server


def token_count(text: str) -> int:
    """Qwen3 tokens (same tokenizer for 0.6B and 4B), counted by the vLLM server."""
    req = urllib.request.Request(
        EMBED_URL.replace("/embeddings", "").replace("/v1", "") + "/tokenize",
        json.dumps({"model": EMBED_MODEL, "prompt": text}).encode(),
        {"Content-Type": "application/json"},
    )
    return json.load(urllib.request.urlopen(req, timeout=60))["count"]


def embed(texts: list[str]) -> np.ndarray:
    CACHE.mkdir(parents=True, exist_ok=True)
    out, todo = {}, []
    for t in texts:
        f = CACHE / (hashlib.sha256(t.encode()).hexdigest() + ".npy")
        if f.exists():
            out[t] = np.load(f)
        else:
            todo.append(t)
    todo = list(dict.fromkeys(todo))
    for t in todo:
        text = t
        while True:
            try:
                v = _embed_one(text)
                break
            except urllib.error.HTTPError as e:
                # The local 0.6B model has a 2048-token window (production's 4B has 32k): cut and count.
                if e.code != 400 or len(text) < 200:
                    raise
                text = text[: int(len(text) * 0.8)]
        if text != t:
            TRUNCATED.append(len(t))
        np.save(CACHE / (hashlib.sha256(t.encode()).hexdigest() + ".npy"), v)
        out[t] = v
    return np.stack([out[t] for t in texts])


def docling_documents(md_content: str) -> list[Document]:
    """Documents as upstream's DoclingLoader.load builds them from a result without json_content: one per page."""
    metadata = {"Content-Type": "application/pdf"}
    if "\f" in md_content:
        pages = [
            Document(page_content=page.strip(), metadata={**metadata, "page": idx})
            for idx, page in enumerate(md_content.split("\f"))
            if page.strip()
        ]
        if pages:
            return pages
    return [Document(page_content=md_content or "<No text content found>", metadata=metadata)]


def load_documents(cfg: dict) -> dict[str, list[Document]]:
    docs = {}
    for path in sorted(DATA.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        loaded = docling_documents(text)
        for d in loaded:
            d.metadata.update({"source": path.name, "file_id": path.name, "name": path.name})
        docs[path.name] = loaded
    return docs


def split(docs: list[Document], cfg: dict) -> list[Document]:
    from open_webui.routers.retrieval import merge_docs_to_target_size

    owui_config = {
        "rag.chunk_min_size_target": cfg["chunk_min_size_target"],
        "rag.chunk_size": cfg["chunk_size"],
        "rag.text_splitter": "",
    }
    if cfg["markdown_header_splitter"]:
        md = MarkdownHeaderTextSplitter(
            headers_to_split_on=[(f"{'#' * n}", f"Header {n}") for n in range(1, 7)], strip_headers=False
        )
        docs = [
            Document(page_content=c.page_content, metadata={**d.metadata})
            for d in docs
            for c in md.split_text(d.page_content)
        ]
        if cfg["chunk_min_size_target"] > 0:
            docs = merge_docs_to_target_size(None, docs, owui_config)
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=cfg["chunk_size"], chunk_overlap=cfg["chunk_overlap"], add_start_index=True
    )
    return splitter.split_documents(docs)


def build_index(cfg: dict):
    sources = load_documents(cfg)
    chunks, stats = [], {"tables": 0, "split_tables": 0, "headerless_chunks": 0}
    for name, docs in sources.items():
        parts = split(docs, cfg)
        chunks += parts
        total, cut = split_tables((DATA / name).read_text(encoding="utf-8"), [p.page_content for p in parts])
        stats["tables"] += total
        stats["split_tables"] += cut
        stats["headerless_chunks"] += headerless_table_chunks([p.page_content for p in parts])
    stats["chunks"] = len(chunks)
    tokens = [token_count(c.page_content) for c in chunks]
    stats["max_chunk_tokens"] = max(tokens)
    stats["chunks_over_1100_tokens"] = sum(t > PROD_EMBED_WINDOW for t in tokens)
    stats["avg_chunk_chars"] = round(sum(len(c.page_content) for c in chunks) / len(chunks))
    return chunks, stats


async def retrieve(chunks: list[Document], vectors: np.ndarray, query: str, cfg: dict) -> list[tuple[Document, float]]:
    from langchain_classic.retrievers import EnsembleRetriever
    from langchain_core.retrievers import BaseRetriever
    from open_webui.retrieval.utils import BM25Retriever, RerankCompressor, get_enriched_texts
    from rank_bm25 import BM25Okapi

    bm25_texts = [c.page_content for c in chunks]
    if cfg["enriched_texts"]:
        from open_webui.retrieval.utils import GetResult

        bm25_texts = get_enriched_texts(
            GetResult(
                ids=[[str(i) for i in range(len(chunks))]],
                documents=[[c.page_content for c in chunks]],
                metadatas=[[c.metadata for c in chunks]],
            )
        )
    docs = [Document(page_content=c.page_content, metadata={**c.metadata, "idx": i}) for i, c in enumerate(chunks)]
    bm25 = BM25Retriever(docs=docs, vectorizer=BM25Okapi([t.split() for t in bm25_texts]), k=cfg["k"])
    q = embed([query])[0]

    class Vec(BaseRetriever):
        def _get_relevant_documents(self, query, *, run_manager):
            sims = vectors @ q / (np.linalg.norm(vectors, axis=1) * np.linalg.norm(q))
            return [docs[i] for i in np.argsort(-sims)[: cfg["k"]]]

    w = cfg["bm25_weight"]
    retrievers, weights = ([Vec()], [1.0]) if w <= 0 else ([bm25], [1.0]) if w >= 1 else ([bm25, Vec()], [w, 1 - w])
    ens = EnsembleRetriever(retrievers=retrievers, weights=weights, id_key="idx")
    cands = await ens.ainvoke(query)

    async def ef(texts, prefix=None):
        return embed(texts if isinstance(texts, list) else [texts]) if isinstance(texts, list) else embed([texts])[0]

    comp = RerankCompressor(
        embedding_function=ef, top_n=cfg["k_reranker"], reranking_function=None, r_score=cfg["relevance_threshold"]
    )
    ranked = await comp.acompress_documents(cands, query)
    return [(d, d.metadata["score"]) for d in ranked], len(cands)


def evaluate(cfg: dict) -> dict:
    chunks, stats = build_index(cfg)
    vectors = embed([c.page_content for c in chunks])
    questions = json.loads((DATA / "questions.json").read_text(encoding="utf-8"))
    hits, rr, irrelevant, returned, chars, empty_ok = [], [], [], [], [], []
    miss = []
    for q in questions:
        ranked, _ = asyncio.run(retrieve(chunks, vectors, q["question"], cfg))
        texts = [d.page_content for d, _ in ranked]
        ev = q["evidence"]
        if not ev:
            empty_ok.append(len(texts) == 0)
            returned.append(len(texts))
            continue
        ok = [all(e in t for e in ev) for t in texts]
        hits.append(any(ok))
        rr.append(next((1 / (i + 1) for i, o in enumerate(ok) if o), 0.0))
        irrelevant += [not any(e in t for e in ev) for t in texts]
        chars.append(sum(len(t) for t in texts))
        if not any(ok):
            miss.append(q["id"])
    n = len(hits)
    return {
        "config": {k: cfg[k] for k in PRODUCTION},
        "index": stats,
        "answerable_questions": n,
        "recall_at_k": round(sum(hits) / n, 3),
        "mrr": round(sum(rr) / n, 3),
        "irrelevant_share": round(sum(irrelevant) / max(len(irrelevant), 1), 3),
        "avg_context_chars": round(sum(chars) / n),
        "no_answer_questions_returning_nothing": f"{sum(empty_ok)}/{len(empty_ok)}",
        "chunks_cut_to_fit_embedding_window": len(TRUNCATED),
        "missed": miss,
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", action="append", default=[], help="key=json-value override of the production config")
    ap.add_argument("--label", default="baseline")
    a = ap.parse_args()
    cfg = dict(PRODUCTION)
    for kv in a.set:
        k, v = kv.split("=", 1)
        cfg[k] = json.loads(v)
    print(json.dumps({"label": a.label, **evaluate(cfg)}, ensure_ascii=False))
