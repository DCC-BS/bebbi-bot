# RAG chunking benchmark (tables)

Feedback#239: Open WebUI cut tables in the middle and retrieval returned many unrelated chunks.

`run.py` takes the markdown in `tests/data/rag_tables` (4 gold documents with tables, 14 distractor documents, 31 questions with evidence strings, 3 questions the corpus cannot answer). The markdown is the real `md_content` of docling-serve v1.36.0 (the production version) with the loader's parameters, converted from PDFs of the synthetic German admin documents, so it has Docling's table format (`| - |` separator, header repeated on every page fragment, split header words such as `Jah r`). It splits them with Open WebUI's own code (`merge_docs_to_target_size`, markdown header splitter, `RecursiveCharacterTextSplitter`, BM25 + ensemble + `RerankCompressor`) and embeds with the local `qwen3-embedding` of the eval stack. Run it in the Open WebUI image, on the `dr-eval` network, under the Gemma lock:

    docker run --rm --network dr-eval -e DATA_DIR=/tmp/d -e WEBUI_SECRET_KEY=x -e EMBED_CACHE=/cache \
      -v $PWD:/work:ro -v /tmp/embcache:/cache -w /work -e PYTHONPATH=/work:/app/backend \
      --entrypoint sh ghcr.io/open-webui/open-webui:v0.12.4-slim -c \
      'mkdir -p /tmp/d && python -m benchmarks.rag_chunking.run --label try --set chunk_size=1500'

`results/` holds the JSON lines of the runs quoted in the PR. `RERANKER_CALIBRATION.md` explains how to pick the relevance threshold on the test environment.

Metrics: `chunks_over_1100_tokens` (chunks above the production embedding window), `recall_at_k` (a returned chunk holds all evidence strings: row label, value and column header), `mrr`, `irrelevant_share` (returned chunks without any evidence string), tables split across chunks, chunks that open with body rows (`headerless_chunks`), average returned characters.

Limits: no reranker locally, so the final ranking is embedding cosine (what Open WebUI does without a reranker); production uses Qwen3-Reranker-4B and the 4B embedding model (the local 0.6B window is 2048 tokens, longer chunks are cut and counted in `chunks_cut_to_fit_embedding_window`). The relevance threshold therefore cannot be calibrated here. The corpus is small, so `k=20` covers most chunks and the BM25 weight has no visible effect.
