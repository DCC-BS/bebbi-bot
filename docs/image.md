# Open WebUI image

What the image changes on top of upstream's slim image, and how to verify it after an upgrade.

## Slim base image

We build on upstream's slim image (`ghcr.io/open-webui/open-webui:<version>-slim`) and nothing else. Earlier tags without the `-slim` suffix were built on the standard image. New builds are tagged `<version>-slim-<build time>-<short commit>` (UTC `YYYYMMDDHHMM`, e.g. `v0.12.4-slim-202610261430-53160ab`), `<version>-slim` and `latest-slim`. The cluster uses only the first, pinned with its digest (`tag: "<tag>@sha256:<digest>"` in the deployment values, printed in the build's run summary): it is never pushed twice, so a rollback is a revert of that line, and Renovate proposes the next build. `<version>-slim` and `latest-slim` move with every build.

### Runtime user and writable paths

The server runs as uid/gid 1001. It owns only what Open WebUI writes at runtime: `/app/backend/data` (`DATA_DIR`, a
volume in the cluster) and `/app/backend/open_webui/static` (Open WebUI copies favicon, splash and loader there at
startup). The application code under `/app` and our `site-packages` stay root's, so the server process cannot change
them; the bytecode is compiled at build time because Python cannot write `__pycache__` there at runtime. Without
`WEBUI_SECRET_KEY` (or `WEBUI_SECRET_KEY_FILE` pointing into the data volume), upstream's `start.sh` tries to write
`/app/backend/.webui_secret_key` and the container stops. If an upgrade makes Open WebUI write somewhere else under
`/app`, the log shows `Permission denied` there; chown that path in `image/Dockerfile`.

### Why not the standard image

The standard image is about 4.6 GB, mostly torch plus the local embedding, reranking and Whisper models. It bakes those models into `/app/backend/data/cache/`. Our pods mount a per-pod volume over `/app/backend/data`, because the cluster has no ReadWriteMany storage, so the mount hides the baked models and every pod downloads them again into its own volume. That cost several GB per pod. Our slim build is about 830 MB and downloads no models.

We do not use anything the standard image adds: embeddings, document extraction (Docling) and web loading (Firecrawl) all run as external services. We dropped the standard variant instead of building both, because every upgrade would have to be checked twice for a variant nobody runs.

### What slim needs from the deployment

Upstream gates slim with `USE_SLIM` in about 15 places. Our deployment must provide:

* **Database.** PostgreSQL or SQLite in `DATABASE_URL`. No RDS IAM auth.
* **Vector store.** `VECTOR_DB=pgvector` with `PGVECTOR_DB_URL`. Slim refuses every other vector store.
* **Embeddings.** An external `RAG_EMBEDDING_ENGINE` (`openai`, `ollama` or `azure_openai`). The local sentence-transformers engine returns 503.
* **Reranking.** `RAG_RERANKING_ENGINE=external`, or no reranking model. Without a reranker, slim scores with cosine similarity.
* **Document extraction.** An external `CONTENT_EXTRACTION_ENGINE` (Docling for us). Slim reads only text, Markdown, HTML and CSV locally and returns 503 for PDF, Office and other formats.
* **Speech to text.** An external STT engine if audio input is used. Local Whisper is not available. Slim has no ffmpeg, so it cannot convert audio, and Mistral transcription accepts only mp3 and wav.
* **Web loading.** No Playwright. Use the default HTTP loader or an external one (Firecrawl for us).
* **File storage.** `local` or `s3` (since v0.12.0). Google Cloud Storage and Azure Blob need the standard image.
* **Proxy.** The image sets no proxy env: `HTTP_PROXY`, `HTTPS_PROXY`, `no_proxy` and `NO_PROXY` come from the
  deployment (the `apps/ki-app-openweb-ui/values.yaml` of the private deployment repository), both spellings — which case each tool
  reads varies (curl, for one, ignores an upper-case `http_proxy`). Without them every call that leaves the tenant
  network fails (the GitHub API of the feedback route, Microsoft Graph for the Entra group sync); everything
  cluster- and tenant-internal stays direct via `no_proxy` (localhost, pod and service DNS names, tenant hosts and
  address ranges). Previously baked into the image; the local e2e compose stacks used to clear it and no longer set
  anything.

### Upstream upgrade checklist

When updating the base Open WebUI image, verify:

* **New slim gates.** `grep -rn USE_SLIM backend/open_webui` and check new gates against the list in [What slim needs from the deployment](#what-slim-needs-from-the-deployment). (v0.12.3, v0.12.4 and v0.12.5: the same 54 lines, no new gate; v0.12.5 only moved line numbers. v0.13.3, v0.13.4 and v0.13.5: the same 54 lines again, line numbers only; `use-slim-v0.13.4.txt` and `-v0.13.5.txt` differ in nothing but line numbers.)
* **Python and Debian.** Open WebUI 0.12.4 moved its image from Python 3.11 / Debian 12 to Python 3.12 / Debian 13 (trixie). Nothing in the image hardcodes the interpreter: the hooks go to `sysconfig`'s `purelib` and the last Dockerfile step fails unless Python picks up `sitecustomize` from there. What does hardcode it moves with a base image that changes Python again: `tests/e2e/seeder/compose.yml` and `compose.image.yml` (mounts and `BEBBI_BOT_GOVERNANCE_UI_DIR` under `/usr/local/lib/python3.12/site-packages`), `.python-version`, ruff's `target-version`, `PYTHON` in `scripts/check_dr_functions.py`, the `--python` of `benchmarks/skills/stack.py`. v0.12.5 stays on Python 3.12.16 / trixie (`python:3.12-slim-trixie` base; `pip check` clean in the built image, `markdown-it-py` 4.2.0, `mcp` 2.3.0, `httpx2` 2.16.0, as at 0.12.4). LibreOffice comes from the release's own repository on trixie (25.2); the `bookworm-backports` branch of the Dockerfile only runs on a bookworm base. After a bump run `tests/image/test_kdkp_office.py` and `test_pdf_rendering.py` inside the image (they use LibreOffice, python-docx, openpyxl, python-pptx, WeasyPrint and pypdfium2 as pinned in the Dockerfile) and `pip check`: the markdown-it-py of the base image (4.2.0 at 0.12.4, `dev` dependency of `pyproject.toml`) must satisfy `mdit-py-plugins` (0.6.1 needs markdown-it-py 2 to 4).
* **Storage.** Since v0.12.0 slim runs `STORAGE_PROVIDER=local` and `s3` (`get_storage_provider` in `storage/provider.py`; `boto3` is in `requirements-slim.txt`). Google Cloud and Azure still need the standard image, and we do not use them. We set `STORAGE_PROVIDER=s3`. If upstream drops S3 from slim again, the pods fail at startup with `Slim supports local and S3 file storage`.
* **Locked dependencies.** Since 0.13.4 upstream installs from lock files with hashes (`backend/requirements*.txt`); we edit none. Our `pip install` lines in `image/Dockerfile` run after and must add packages only: at 0.13.4 `pip list` of the built image against `ghcr.io/open-webui/open-webui:v0.13.4-slim` shows 18 added packages (python-docx, openpyxl, python-pptx, weasyprint and their dependencies, mdit-py-plugins, latex2mathml, mathml2omml, pypdfium2) and no changed or removed one; `pip check` is clean. Compare the two `pip list --format=freeze` outputs on every upgrade.
* **Round trip.** Upload a file against an S3 endpoint, delete the local copy under `/app/backend/data/uploads/`, and download it again through `/api/v1/files/{id}/content`. (v0.13.5 on the built image with SeaweedFS as S3, as v0.13.4 and v0.13.3: `tests/e2e/image/e2e_files.py` uploads an xlsx, finds the object in the bucket, deletes `uploads/*`, downloads the same bytes, deletes the file and the object is gone; the S3 endpoint requires signed requests and the script checks that a wrong secret key fails.)

## Hooks and the image e2e check

The hooks in `image/site-packages/` are listed in one table, `HOOKS` in `sitecustomize.py`: name, the Open WebUI
module whose import installs it, the installer (`<module>:<function>`, called with that Open WebUI module), the flag and
its default. Hooks on the same module install in table order; `after` names the hooks one wraps (`rag_citations`
wraps `mcp_citations`' functions), and `tests/image/test_sitecustomize.py` checks it. A new hook is one row there plus
one line in the module docstring. They register through `post_import_hooks.when_imported`. Each one logs
`[PostImport] hook <installer> (<module>) installed` or `... FAILED: <reason>`; a hook fails when its installer raises
or logs an ERROR (most installers log and return when upstream looks different). In production a failed hook leaves
Open WebUI running without that feature. With `DCC_HOOKS_STRICT=True` the failure raises and the server does not
start.

Each hook logs through `dcc_hooks.hook_logger`: its lines start with a tag (`[PostImport]`, `[RagCitations]`, ...) and
appear once. Once Open WebUI has set up logging they go through its root logger (loguru, at `GLOBAL_LOG_LEVEL`);
before that (hooks on `open_webui.config` and the first modules) our own handler prints them to stderr.

Every on/off variable of the hooks (`DCC_ENABLE_*`, `BEBBI_BOT_ENABLE_GOVERNANCE`, `DCC_HOOKS_STRICT`) is read by
`dcc_hooks.switch`: `true`, `1`, `yes`, `on` switch it on, `false`, `0`, `no`, `off` switch it off (any case). Unset,
empty or any other value keeps the flag's default and logs a warning for the other value.

`.github/workflows/image-e2e.yml` builds the image and starts it in strict mode with Postgres, S3 and a model-list
stub (`tests/e2e/seeder/compose.yml` plus `compose.image.yml`). It checks that every hook on a startup module logged
`installed` and that the Deep Research route answers, then runs `e2e.py seed` and `e2e.py janitor` against it. It
runs on pull requests that touch `image/`, `seeder/`, `governance_ui/` or `tests/e2e/seeder/`, and before
`build-and-push.yml` pushes. A new hook on a startup module belongs in the workflow's list.

## Tether (blocked)

Since v0.13.1 any signed-in user can attach their own computer to Open WebUI as a personal terminal (and from there as a coding agent): `/api/v1/tether/connect` (`routers/tether.py`) is a WebSocket that checks only for a valid renewable session, `utils/tether.py` offers the connection as a terminal. There is no admin switch and no permission. We configure no terminal, so the `tether_block` hook (`DCC_ENABLE_TETHER_BLOCK`, on) does three things (`image/site-packages/tether_block.py`):

* An ASGI middleware, outermost on the app, answers every request under `/api/v1/tether` with 403 (a WebSocket handshake is refused before accept). It matches the path, so it does not depend on how FastAPI lays out included routers.
* It replaces `hub.presences`, `hub.presence` and `hub.start` of `open_webui.utils.tether`: nothing is listed or relayed. Upstream asks the hub for presences in `GET /api/models` (`get_tether_models`), `GET /api/v1/tools/` (`get_tether_tool_servers`), `get_terminal_connections` (a chat completion with a terminal selected) and `notify`; with Redis (`REDIS_URL`, our multi-replica setup) the hub would open a pubsub and `SCAN` the whole keyspace for presences each time.
* `GET /api/config` answers `features.tether: false`, so the UI does not offer the option.

It raises when upstream looks different (no `tether` router with a WebSocket route on `open_webui.main`, no `hub` with those methods): the image e2e check runs in strict mode and fails, and `.github/workflows/image-e2e.yml` also asserts the 403 on the built image. Leave the hook out (`DCC_ENABLE_TETHER_BLOCK=False`) to allow Tether. `tests/image/test_tether_block.py` covers it with real FastAPI routes (flat and nested routers).

**Checked at v0.13.4.** `routers/tether.py` still has one route, the WebSocket `/connect`, mounted at `/api/v1/tether` (`main.py`); 0.13.4 lets Tether carry per-user models (`routers/openai.py` `get_tether_models`), OpenAPI and MCP tool servers (`utils/tools.py` `get_tether_tool_servers`, new `utils/mcp/tether.py`) and replaces Direct Connections, but all of it is found through `hub.presences` / `hub.presence` (`utils/tether.py`), which the hook replaces, so without a connection nothing is offered. On the built image: the WebSocket handshake answers 403 and `/api/v1/tether/devices`, `/tether`, `/tether/connect`, `/tether/anything/x` answer 403; `features.tether` is false; `/api/models` and `/api/v1/tools/` answer 200 and Redis sees no `SCAN` (`tests/e2e/image/tether_check.py`). Control with `DCC_ENABLE_TETHER_BLOCK=False`: the same handshake answers 101, so the hook is what blocks it.

The build fails when Tether moves: `image/build/check-tether.py` (a `RUN` of `image/Dockerfile`, first step) asserts that `main.py` mounts the tether router once under `/api/v1/tether`, that `routers/tether.py` has exactly one route and it is a WebSocket, that `Hub.presences`, `Hub.presence` and `Hub.start` exist, and that no other router or `add_websocket_route` mentions tether (`tests/image/test_check_tether.py`; on the real tree it passes, with the prefix changed it exits 1). It also searches for the mount recursively, covers tether routes in subpackage routers, lets code outside `routers/tether.py` and the Hub class call only `hub.presences/presence/send/open/wait_for_presence`, and allows `scan_iter` only inside `Hub.presences`, so a reader that bypasses the patched methods fails the build. Startup in strict mode (`DCC_HOOKS_STRICT`, the image e2e workflow) is the second net.

## Knowledge reminder

`knowledge_reminder` (`DCC_ENABLE_KNOWLEDGE_REMINDER`, on) makes `process_chat_payload` send the hidden `list_attached_knowledge` result after the user message on every turn again, as Open WebUI 0.13.3 did; 0.13.4 sends it only when it changed and Gemma then often skips the knowledge search in later turns. It wraps `get_last_tool_result` of `open_webui.utils.middleware` for that one tool name and raises at install when the target moved (details and numbers: [rag-citations.md](rag-citations.md#knowledge-reminder-0134)).

## Docling conversions

Since 0.13.5 upstream's `DoclingLoader.load` converts through docling-serve's task API (`/v1/convert/file/async`, `/v1/status/poll`, `/v1/result`), as our `docling_async` hook did until 0.13.4; we dropped that hook (decision of 2026-12-04, `bebbibot-internal/docs/upgrades/v0.13.5.md`). Every request is short, so the 300 s cap of the Airlock WAF / Tyk chain does not end long conversions. Upstream's loader has no wait limit (it polls every 2 s until the status leaves `pending`/`started`), no request timeout and no tolerance for a failed poll, so a conversion docling-serve never finishes, or a docling-serve that accepts a connection and never answers, would hold one thread of the shared pool until the pod restarts. The small hook `image/site-packages/docling_limits.py` bounds exactly that and nothing else. It wraps `DoclingLoader.load` and, only while it runs (thread-local), replaces the module's `requests` by a shim that (1) fails the upload with `Error calling Docling: conversion did not finish within <n>s, giving up` once the overall limit has passed, (2) adds a `(connect, read)` timeout to every request (the read timeout never exceeds the time left), and (3) repeats a poll that got 502/503/504 or a connection error or timeout up to `DCC_DOCLING_POLL_RETRIES` times, 3 s apart. `load` itself is not copied, so changes upstream keep working; the tests run against a verbatim copy and `tests/e2e/image/pinned_source.py` fails when the image's `load` differs from it. There is no concurrency cap (decision of 2026-12-04). Page numbers are upstream's (JSON body items, `page` in the document metadata). Settings: `DCC_ENABLE_DOCLING_LIMITS` (default True), `DCC_DOCLING_MAX_WAIT` (1800 s), `DCC_DOCLING_CONNECT_TIMEOUT` (10 s), `DCC_DOCLING_REQUEST_TIMEOUT` (120 s), `DCC_DOCLING_POLL_RETRIES` (2). `DCC_ENABLE_DOCLING_ASYNC`, `DCC_DOCLING_MAX_CONCURRENT` and `DCC_DOCLING_QUEUE_TIMEOUT` no longer exist.

Since 0.13.4 uploads into a knowledge base wait on a semaphore of `THREAD_POOL_SIZE // 2` (64 with our 128; `routers/files.py` `_knowledge_processing_semaphore`, only for `knowledge_id` uploads processed in the background). Up to 64 conversions of such uploads wait on Docling at once; uploads beyond 64 queue at the semaphore without a time limit.

## Text limit per upload

`rag_char_limit.py` refuses a file whose extracted text is longer than `DCC_RAG_MAX_CHARS` (default 5,000,000; 0 turns
the check off; `DCC_ENABLE_RAG_CHAR_LIMIT=False` removes the hook). It wraps `Loader._get_loader`, so the count runs
right after extraction, for every engine, before ftfy, the splitter and the embedding. The user sees "Die Datei
enthält 48,3 Mio. Zeichen Text, verarbeitet werden höchstens 5 Mio. …" on the failed upload. Files are refused, not
truncated: a truncated file looks complete in a knowledge base while its rest can never be found. Upstream declined
such a limit (open-webui #29189, #19884), so it stays our hook.

Why characters and not bytes: `FILE_MAX_SIZE` (50 MB, seeded) caps the upload, but a 50 MB log is 50 million
characters, a 50 MB PDF a fraction of that. On 2026-11-20 one user uploaded 42 robocopy logs (587 MB) in seven
minutes; a 272 MB one, accepted because no size limit was set in the database, ran a pod out of its 8 GiB.

Measured in `ghcr.io/open-webui/open-webui:v0.13.3-slim` with log text (CHUNK_SIZE 1000, overlap 150):

| Characters | Chunks | Load, ftfy, split | Embedding requests (batch 16) | Hybrid search, every query on that collection |
|---|---|---|---|---|
| 5 million (limit) | 5,787 | +71 MiB, 1.6 s | 362 | 0.21 s CPU, +27 MiB |
| 50 million (50 MB text) | 57,871 | +163 MiB, 8.4 s | 3,617 | 1.08 s CPU, +171 MiB |

Extraction and splitting are cheap; the cost is downstream. Embedding is buffered since 0.13 (`RAG_EMBEDDING_BUFFER_SIZE`,
1000 chunks, open-webui PR #33323), but every chunk is a request to the shared embedding service (the 503s of
2026-11-20 came with the robocopy batch), and with `ENABLE_RAG_HYBRID_SEARCH_ENRICHED_TEXTS` on, Open WebUI does not use
pgvector's native hybrid search: it loads the whole collection and builds BM25 in the pod on every query
(`retrieval/utils.py` `query_doc_with_hybrid_search`). A file's chunks cost that on every question for as long as it
stays in the knowledge base.

## Pyodide package overlay

`image/build/pyodide/` adds office and PDF wheels to Open WebUI's in-browser Python runtime (Pyodide). Without this overlay, running `import openpyxl` in chat fails with `ModuleNotFoundError`.

### How it works

The browser runtime imports packages from two static files in `/app/build/pyodide/` served at `/pyodide/`: the wheel files and `pyodide-lock.json`. This overlay adds wheel files and updates the lock. It does not patch Open WebUI source code or rebuild the frontend.

* `image/build/pyodide/pyodide-packages.json`. Package manifest containing package names, versions, tiers, URLs, sha256 digests, imports, and dependencies.
* `image/build/pyodide/bundle-pyodide-packages.py`. Downloads missing wheels, updates the lock file, and fails the build on any hash or dependency mismatch.

The slim image ships no wheels at all. Its build (`scripts/prepare-pyodide.js` with `USE_SLIM=true`) rewrites every lock `file_name` to an absolute `cdn.jsdelivr.net` URL, so browsers would fetch every package from the CDN at runtime. For each package in the manifest's dependency closure, the bundle script downloads the wheel from that URL, verifies the lock sha256, and points `file_name` back at the local file. The manifest also lists the set upstream bundles in its standard image (marked `upstream_bundle: true`: `numpy`, `pandas`, `matplotlib`, `scipy`, `black` for the code editor's formatter, and others), so slim serves the same wheels locally as the standard image, plus ours. That is 61 packages, about 48 MiB. Lock entries outside the closure keep their CDN URL.

Open WebUI boots Pyodide with `loadPyodide({ indexURL: '/pyodide/', packages: ['micropip'] })`. Pyodide resolves dependencies recursively, including packages listed in `packages`. Tier 1 packages are appended to `packages.micropip.depends` in the lock file so they load automatically on startup without calling `micropip.install` in user code. This adds about 940 KiB.

Tier 2 packages ship wheel files without adding them to `packages.micropip.depends`. Running `await micropip.install('fpdf2')` resolves offline from the local lock, adding about 3.9 MiB. `seaborn`, `python-docx` and `python-pptx` are tier 2, but the frontend installs them automatically when it detects the import (the last two since v0.12.0). No packages are downloaded at runtime, so pods need no PyPI network access.

| Tier | Packages |
|---|---|
| 1 (preloaded) | `openpyxl`, `et-xmlfile`, `pypdf`, `xlsxwriter`, `tabulate`, `xlrd` |
| 2 (on demand) | `python-docx`, `python-pptx`, `fpdf2`, `docx2txt`, `striprtf`, `markdownify`, `seaborn`, `lxml`, `defusedxml`, `typing-extensions`, `fonttools`, `six` |

Three settings determine how packages behave:

* **Tier.** Controls when the wheel loads. Tier 1 loads on startup. Tier 2 loads on demand.
* **Prompt flag.** Controls whether the system prompt advertises the package to the model. `et-xmlfile` is tier 1 and silent. `fpdf2` is tier 2 and advertised.
* **Prompt list placement.** Derived automatically based on loader configuration and frontend auto-import behavior. See [Telling the model what it has](#telling-the-model-what-it-has).

`seaborn` illustrates the difference between these settings. It is tier 2 so sessions avoid paying its preload cost. Because `micropip.depends` resolves recursively, preloading `seaborn` would pull `numpy`, `pandas`, `matplotlib`, `pillow`, and nine other packages into every session. However, Open WebUI's frontend intercepts `import seaborn` and installs it in the background, so the model needs no `micropip` call. The prompt lists `seaborn` as a direct import even though the loader treats it as on demand.

The manifest uses `source` to distinguish two build behaviors:

* `source: "lock"`. The package already exists in upstream's lock, but upstream omitted the wheel file. The build downloads the wheel from the Pyodide CDN, verifies it against the lock's sha256, and keeps the original lock entry.
* `source: "pypi"`. The package is missing from the lock. The build downloads the wheel from PyPI, verifies it against the manifest's sha256, and creates a new lock entry.

The build script also checks the full dependency tree against the lock and downloads any missing dependency wheels. Upstream includes roughly 290 lock entries without wheel files.

### Package naming rules

Lock keys must use PEP 503 canonical format (lowercase, replacing `[-_.]+` with `-`). Pyodide's `load-package.ts` canonicalizes requested package names before looking them up in `lockfile_packages` verbatim. Non-canonical lock keys like `et_xmlfile` fail at startup with `No known package with name 'et_xmlfile'`. The build script enforces canonical names such as `et-xmlfile`.

The `imports` field specifies the Python module name without canonicalization. For example, `et-xmlfile` imports as `et_xmlfile`, `python-docx` as `docx`, `python-pptx` as `pptx`, and `fpdf2` as `fpdf`.

### Verifying a build

```bash
docker run --rm -i <image> python3 - <<'PY'
import json, pathlib
p = pathlib.Path('/app/build/pyodide')
lock = json.loads((p / 'pyodide-lock.json').read_text())['packages']
tier1 = ['openpyxl','et-xmlfile','pypdf','xlsxwriter','tabulate','xlrd']
tier2 = ['lxml','typing-extensions','fonttools','six','python-docx','python-pptx',
         'fpdf2','defusedxml','docx2txt','striprtf','markdownify']
assert not [n for n in tier1 + tier2 if n not in lock]
assert not [n for n in tier1 + tier2 if not (p / lock[n]['file_name']).exists()]
assert not [n for n in tier1 if n not in lock['micropip']['depends']]
print('OK  preload =', lock['micropip']['depends'])
PY
```

In chat with code execution enabled, run `import openpyxl, pypdf, xlsxwriter, xlrd` without calling micropip. Check browser developer tools to verify no requests go to `pypi.org` or `files.pythonhosted.org`.

### Telling the model what it has

Open WebUI appends `CODE_INTERPRETER_PYODIDE_PROMPT` (`open_webui/config.py`) to the system message when the user enables the code interpreter. Upstream's default prompt describes stock Pyodide without listing installed libraries, and instructs the model:

> **Do not install packages** — `pip install`, `subprocess`, and `micropip.install()` are not available.

That instruction prevents the model from calling `micropip.install()` for tier 2 packages.

`image/build/pyodide/generate-pyodide-prompt.py` builds a tailored prompt from `pyodide-packages.json` (packages with `"prompt": true`) and the frontend auto-install list. It writes the result to `site-packages/kdkp_pyodide_prompt.py`. The `pyodide_prompt` hook (`image/site-packages/pyodide_prompt.py`) puts it on `open_webui.config` when that module is imported, so the prompt stays in sync with the manifest.

Implementation details:

* **Startup hook timing.** `utils/middleware.py` imports `CODE_INTERPRETER_PYODIDE_PROMPT` by value with `from open_webui.config import CODE_INTERPRETER_PYODIDE_PROMPT`. The hook runs right after `open_webui.config` executes, before middleware binds the value, so the patched value takes effect.
* **Hooks run on import.** Python runs `sitecustomize.py` in every process in the image, before it adds the working directory to `sys.path`. It imports no Open WebUI module. `image/site-packages/post_import_hooks.py` runs each hook right after the module it patches is imported (`open_webui.config` for this prompt, `open_webui.retrieval.loaders.main` for Docling, `open_webui.utils.oauth` for Entra). Importing Open WebUI in `sitecustomize.py` instead would only work when `/app/backend` is on the path, and would make every `python3 -c` in the container load Open WebUI's config, which exits without `WEBUI_SECRET_KEY`.
* **Frontend auto-install list.** `src/lib/components/chat/Messages/CodeBlock.svelte` (`executePythonAsWorker`) scans generated Python code with a regex and triggers `micropip.install()` for matching packages. Because the worker does not use `loadPackagesFromImports`, `FRONTEND_AUTOLOAD` in `generate-pyodide-prompt.py` mirrors that list so prompt categories match runtime behavior.
* **Validation against disk.** Every advertised package is verified against both the lock and local wheel files. If a frontend auto-install entry has no wheel file, the generator drops it with a warning. If a manifest entry with `"prompt": true` is missing its wheel, the build fails.
* **Deduplication.** Packages present in both tier 2 and the frontend auto-install list (such as `seaborn`) are advertised as direct imports.

Verify a build with:

```bash
docker run --rm <image> python3 -c \
  "from kdkp_pyodide_prompt import PROMPT; print(PROMPT)"
```

### Upstream upgrade checklist

When updating the base Open WebUI image, verify:

* **Missing `packages.micropip`.** If upstream stops booting with `packages: ['micropip']`, the tier 1 preload strategy must be adjusted.
* **ABI or Python version mismatch.** Check `info.abi_version` and `info.python`. Pure Python wheels remain compatible, but WebAssembly wheels (`lxml`, `pillow`) require matching versions. Update `cdn_base` and `pyodide_version` in the manifest if Pyodide updated.
* **Lock entry removals.** If an upstream lock package is removed, pin it with `source: "pypi"`, URL, and sha256.
* **Version drift.** If an upstream lock version changes, the lock's sha256 takes precedence.
* **Prompt constant changes.** If upstream renames `CODE_INTERPRETER_PYODIDE_PROMPT`, verify the log shows `Installed image-specific CODE_INTERPRETER_PYODIDE_PROMPT`.
* **Frontend auto-install changes.** If `CodeBlock.svelte` modifies its package list, update `FRONTEND_AUTOLOAD` in `image/build/pyodide/generate-pyodide-prompt.py`.
* **Upstream bundle.** Compare the `packages` and `pypiPackages` lists in `scripts/prepare-pyodide.js` with the `upstream_bundle` entries in the manifest. Upstream adds `pypiPackages` to the lock only in the standard image, so they need `source: "pypi"` here.

Also check if upstream fixed `scripts/prepare-pyodide.js`. If the official image includes these wheels directly, this overlay can be reduced.

At v0.12.3, v0.12.4 and v0.12.5 (`scripts/prepare-pyodide.js` has no diff between them, nor has `CodeBlock.svelte` or the worker between 0.12.4 and 0.12.5, whose only dependency change is `prosemirror-view`; `pyodide` stays `^314.0.3`, the worker still boots with `packages: ['micropip']`, `CodeBlock.svelte`'s auto-install list is unchanged) the slim build still rewrites every lock `file_name` to the CDN and ships no wheel (`USE_SLIM === 'true'` branch of `prepare-pyodide.js`). The standard image's new bundle entries (`lxml`, `python-docx`, `python-pptx`, `xlsxwriter`, added in v0.12.0) are therefore marked `upstream_bundle` here but cannot be dropped from the manifest. v0.12.5 in the built image: the verification script above prints `OK`, the Pyodide prompt is generated, no frontend patch is applied (the Dockerfile rebuilds nothing of the frontend, so no patch can silently stop matching).

### Checked at v0.13.3

Built `open-webui:v0.13.3-kdkp-local`; Python 3.12.16 / trixie as before, `pip check` clean. Started against Postgres+pgvector and SeaweedFS S3 with `DCC_HOOKS_STRICT=True`: `/health` 200 and every startup hook logs `installed` (docling and sub-agent sources install on first import; both checked by importing the modules in the container). The Pyodide verification script prints `OK` (lock `abi_version` 2026_0, Pyodide 314.0.3, unchanged; `scripts/prepare-pyodide.js`, the worker's `packages: ['micropip']` boot and the auto-install list of `CodeBlock.svelte` have no change relevant to us). In a browser (built-in browser pane, signed in), `/pyodide/pyodide.js` loaded, `import openpyxl, pypdf, xlsxwriter, xlrd, tabulate` ran with no request outside the origin, and `micropip.install("python-docx")` resolved from the local lock. No patch of the built frontend exists any more (since 0.12.4), so none can stop matching.

### Checked at v0.13.4

Built `open-webui:v0.13.4-kdkp-local` (Python 3.12.16 / trixie, `pip check` clean, `markdown-it-py` 4.2.0, `mcp` 2.3.0, `httpx2` 2.16.0, all as at 0.13.3). Started against Postgres+pgvector, SeaweedFS S3 and Redis with the production-shaped env and `DCC_HOOKS_STRICT=True`: `/health` 200, every hook of `HOOKS` logs `installed` (the Docling, text limit and sub-agent hooks on first import, checked by importing the modules in the container). `scripts/prepare-pyodide.js`, the worker and `CodeBlock.svelte` have no change relevant to us; the verification script prints `OK` (lock `abi_version` 2026_0, Python 3.14.0, same as 0.13.3). No patch of the built frontend exists, so none can stop matching. The unit tests of `kdkp_office` and the PDF rendering pass inside the image (169 passed).

### Checked at v0.13.5

Built `open-webui:v0.13.5-kdkp-local` (Python 3.12.16 / trixie, `pip check` clean; `pip list` against `ghcr.io/open-webui/open-webui:v0.13.5-slim`: the same 18 added packages, none changed or removed). Started against Postgres+pgvector, SeaweedFS S3 and Redis with the production-shaped env and `DCC_HOOKS_STRICT=True`: `/health` 200, every hook of `HOOKS` logs `installed` (the text limit and sub-agent hooks on first import, checked by importing the modules in the container), no import error although `asyncssh` 2.24.1 is new in the base image (it imports; the log has no line naming it). Our `docling_async` hook is gone (see [Docling conversions](#docling-conversions)); the migration `5e7a2c9d4b13` moved the chat history into `chat_message` rows, and our readers are checked against the real models by `tests/e2e/image/chat_history.py` ([Chat history](#chat-history-since-0135)). `scripts/prepare-pyodide.js`, `src/lib/workers/pyodide.worker.ts` and `src/lib/pyodide/` have no diff against 0.13.4; `CodeBlock.svelte` only changes classes (`base-*` colour names) and loads highlight.js lazily, its package list is unchanged. The verification script prints `OK` (lock `abi_version` 2026_0, Python 3.14.2). In a browser (Playwright, headless Chromium), `loadPyodide({indexURL: '/pyodide/', packages: ['micropip']})` followed by `import openpyxl, pypdf, xlsxwriter, xlrd, tabulate` works without a request to any other host. No patch of the built frontend exists, so none can stop matching; `check-tether.py` passes in the build. Final build of the review fixes: `docling_limits` installs on first import of the loader module; a real 3-page PDF through docling-serve 1.39.0 (CPU) gives pages 0-2, a 125-page (100 A4 pages of text plus 25 tables) PDF took 62 s on 32 cores; stub servers stuck at `started`, never answering a poll or answering 502 end after the configured limit (8 s, 3 s timeout with two repeats, 9 s). `tests/e2e/image/background_badges.py` (live Gemma, normal user, with and without a knowledge model) and `background_badges_browser.py` (Playwright) check the badges of a background sub-agent ([rag-citations](rag-citations.md)).

## Chat history (since 0.13.5)

Migration `5e7a2c9d4b13_move_chat_history_to_chat_message` moves `chat.chat['history'].messages` into `chat_message` rows (100 chats per batch) and strips `history` and `messages` from the blob; `chat.current_message_id` holds the current message. `Chats.get_chat_by_id`, `get_chat_by_id_and_user_id` and `GET /api/v1/chats/{id}` rebuild `chat.history = {messages, currentId}` from the rows (`models/chats.py` `_with_history`), so code that reads a `ChatModel`'s `chat['history']` keeps working: `kdkp_office.chat_files` (`chat_files`, `reply_files`), `rag_subagents.child_sources` and the browser script `loader.js` (`data.chat.history.messages[id].files`). Code that reads `chat.chat` as raw SQL JSON, or that lists chats with `get_chat_list_*` (their `chat` has no history), does not. What we call and how it stores:

| Call | Where | 0.13.5 |
|---|---|---|
| `Chats.get_chat_by_id(id)` | `chat_files`, `reply_files`, `rag_subagents.child_sources`, `dr_delivery` | history rebuilt from rows; `None` on any error (also on a bad row) |
| `Chats.get_message_by_id_and_message_id(id, mid)` | `dr_delivery` | one row as a message dict (`ChatMessages.get_messages_map_by_message_ids`) |
| `Chats.upsert_message_to_chat_by_id_and_message_id(id, mid, fields)` | `dr_delivery`, `chat_files.attach` | writes only the columns of `fields` into the row, keeps the rest |
| `Chats.add_message_files_by_id_and_message_id(id, mid, files)` | `chat_files.attach` | appends to the row's `files`, returns the merged list |
| `Chats.get_message_metadata(id, mid, "sources")` | `kdkp_web_utils.collect_source_keys` | reads the column directly |
| `Chats.insert_new_chat(...)` | wrapped by `rag_subagents` | takes `history` in the form and writes rows |

`tests/e2e/image/chat_history.py` (owui-image stack, needs `e2e_files.py` first) creates a chat through the API as the frontend does and asserts: no `history` in the blob and one row per message (raw SQL), `loader.js`'s read of the API, each call above, and that our writes do not put history back into the blob. It runs the real Open WebUI code in the container, so a change of what `get_chat_by_id` returns or where messages are written fails there; the fakes of the unit tests could not show that.

## Base model picker (Hidden Models permission)

Knowledge admins pick the hidden provider base models (Gemma 4, Qwen) when they create a model in Workspace → Models. Open WebUI 0.12.4 and 0.12.5 have this as the group permission «Hidden Models» (`workspace.models_hidden`, env `USER_PERMISSIONS_WORKSPACE_MODELS_HIDDEN`, default off). `seeder/content/groups/permissions.json` grants it to the Entra group `AP_PD-StatA_OpenWebUi-KnowledgeAdmin`; nobody else holds it. Until 0.12.3 a build-time patch of the compiled frontend (`image/build/patch-base-model-picker.py`) did this; it is deleted, and `tests/e2e/seeder/base_model_picker.py` fails if it comes back or if the group loses the permission.

The base models cannot simply be shared with that group only: Open WebUI checks read access along the whole `base_model_id` chain (`has_base_model_access`), so every user of a curated model needs read access to its base model. They stay publicly readable and hidden. The chat model selector has its own filter, so users still do not see the base models there.

When updating the base image: run `tests/e2e/seeder/base_model_picker.py` against the new image before rollout (passed on 0.12.5: all checks, knowledge admin and plain user, Playwright); it fails if a knowledge admin cannot pick the hidden base model or if users see it in the chat dropdown. Passed on the built 0.13.4 image (Playwright, all checks); the sign-in form's email field is `input#email` since 0.13.4 (a `type=text inputmode=email` input), which the script now uses. Passed on the built 0.13.5 image on a private stack (project `owui-image-picker`, ports 18136-18138, so it does not meet the seeder stacks): every browser check (knowledge admin lists and saves the hidden base model, creates and edits; plain user and knowledge admin do not see it in the chat dropdown). The script's own first check, "seeded the real content", failed there on `ERROR configs evaluations.json`: that is the seeder's `content/configs/evaluations.json` (arena config, gone with 0.13.5), not the picker. If upstream renames the permission, the group file and the janitor/seeder permission keys follow.
