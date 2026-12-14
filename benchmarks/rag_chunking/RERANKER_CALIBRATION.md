# Calibrating RAG_RELEVANCE_THRESHOLD on the test environment

Today `RAG_RELEVANCE_THRESHOLD` is 0, so Open WebUI always returns the top 5 chunks after reranking, relevant or not. A threshold above 0 drops weak chunks, but its value depends on the score scale of Qwen3-Reranker-4B and cannot be calibrated on the local stack (no reranker there). Do this once on the test environment.

1. Make sure the test environment runs the reranker (`RAG_RERANKING_ENGINE=external`) and that `RELEVANCE_THRESHOLD` is 0 in the admin retrieval settings.
2. Create a knowledge base `rag-tables-eval`. Upload the PDFs of the fixtures, or the markdown files from `tests/data/rag_tables/` (every `*.md`, 18 files). Wait until all files are processed. Note the knowledge base id (the collection name).
3. Create an API key of an admin user (Settings > Account > API keys). Normal users cannot create keys because `USER_PERMISSIONS_FEATURES_API_KEYS` is False, and the admin can read every knowledge base.
4. In this repo run:

       OWUI_TOKEN=<api key> python -m benchmarks.rag_chunking.calibrate --url https://<test host> --collection <knowledge base id>

   For each of the questions in `tests/data/rag_tables/questions.json` it calls `POST /api/v1/retrieval/query/collection` with `k=20, k_reranker=20` and reads the `distances` (the reranker scores). A chunk is gold when it contains all the question's evidence strings.
5. The output gives the highest threshold that keeps recall at 0.95 or better (`--min-recall` changes it), the recall at that threshold and the share of non-gold chunks it removes. Questions whose gold chunk is not among the 20 results are listed; they count as misses.
6. Roll the value out through the seeder (create `seeder/content/configs/retrieval.json` with `{"RELEVANCE_THRESHOLD": <value>}`; the seeder knows the endpoint `/api/v1/retrieval/config`), not through the Helm env: the setting is persistent config and the env value is ignored once the database holds one. Do not set it from this one run alone; repeat it on a second set of real documents if possible, and delete the test knowledge base afterwards.
