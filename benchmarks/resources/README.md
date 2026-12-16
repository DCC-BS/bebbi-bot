# Resource budgets

Measures what everything we add to Open WebUI costs inside the pod, so Bebbi Bot keeps working for thousands of users: wall time, CPU time, peak memory, concurrency and the longest stall of the event loop, for realistic and worst-case input. No model is called.

    uv run python -m benchmarks.resources.run --out "$AI_EVAL_RESULTS_DIR/open-webui/resources/results.json" --capacity-profile "$AI_EVAL_RESULTS_DIR/open-webui/resources/capacity_profile.json"      # everything: about 55 minutes in the image with 2 CPUs (the worst-case scenarios of the unfixed components run into their timeouts)
    uv run python -m benchmarks.resources.run --only create_docx,dr_delivery --quick        # concurrency 1 only
    uv run pytest -m resources                                                             # the budgets as tests (quick measurement)
    RESOURCES_RESULTS="$AI_EVAL_RESULTS_DIR/open-webui/resources/results.json" uv run pytest -m resources         # check a full run instead of measuring

The `resources` tests are excluded from a plain `uv run pytest` (they take minutes). `AI_EVAL_RESULTS_DIR` is a checkout of the private `DCC-BS/ai-model-evaluation-results` repository, which keeps our full run and our deployment profile; any other path works for a run of your own.

## What is measured

| Component | Entry point | Runs in | Untrusted input |
|---|---|---|---|
| `create_docx`, `create_pptx`, `create_pdf`, `create_xlsx` | `seeder/content/tools/generate_*_tool.py` | worker thread (`create_xlsx` in main: event loop), `create_pdf` also a LibreOffice process | markdown / rows written by the model |
| `edit_docx`, `edit_pptx`, `edit_xlsx` | `seeder/content/tools/edit_*_tool.py` (read, edit, render) | worker thread, LibreOffice process for render and recalculation | the attached office file, edits written by the model |
| `web_search_rewrite` | `seeder/content/tools/web_search_rewrite_tool.py` | event loop | scraped web pages |
| `context_usage`, `office_edit_hint`, `image_limit` | `seeder/content/functions/*.py` | event loop, every message | the chat itself |
| `kdkp_office_md` | `image/site-packages/kdkp_office/md.py` | worker thread | markdown |
| `dr_delivery` | `image/site-packages/dr_delivery.py` | event loop | an authenticated POST body (shared secret) |
| `entra_sync` | `image/site-packages/entra_group_sync.py` | event loop, once per login | Microsoft Graph responses |
| `post_import_hooks` | `image/site-packages/post_import_hooks.py`, `image/site-packages/sitecustomize.py` | every Python process | none |
| `pyodide_bundle`, `seeder_job`, `tool_server_opencaselaw` | build time, browser, own pod, external | not in the pod | listed with a note, not measured |

`slim_storage` and `i18n_locale` do not exist on `main`; they are not part of the inventory.

## How a cell is measured

One cell is one scenario at one concurrency (1, 4 or 8), in a fresh process (`worker.py`), so memory from one cell never leaks into the next. A cell starts N calls at once on one event loop (like parallel tool calls in the single uvicorn worker of a pod) and repeats it for 2 or 3 rounds. The first round is the cold one: it counts for memory, not for p50 and p95.

* **p50 / p95**: wall time of each call. With few samples p95 is the slowest.
* **cpu_ms**: CPU seconds of the process (all threads) and its children, per call.
* **peak_rss_mb**: highest resident memory above the level before the first call, sampled every 2 ms and checked against the kernel's high-water mark. For LibreOffice scenarios the largest child's RSS is added once per parallel LibreOffice (at most 2).
* **loop_lag_max_ms**: a task sleeps 5 ms and records how late it wakes up; the maximum is how long the event loop was blocked for everyone on the pod.
* **ok**: the outcome is the expected one. "over the cap" scenarios expect a clean refusal; "worst" ones expect either a result or a refusal, within the budgets.
* **linearity**: the component's pathological input at 100 kB and at 1 MB, one call each; the time ratio should be about 10. Above 15 (`LINEAR_LIMIT`) the component fails.

Inputs are built from fixed text (`fixtures.py`). Open WebUI's storage, database and events are not touched (the tools' `persist`, `attach` and `store_copy`, imported from `kdkp_office.chat_files`, are replaced by in-memory stand-ins), so S3 and database time is not in the numbers. Docling-serve and Microsoft Graph are replaced by local fake servers (`fake_servers.py`, own process); the Graph stand-in adds 30 ms per request.

## Budgets

`budgets/<component>.toml`, one file per component:

    [budget]
    p95_ms = 3000          # realistic scenarios, concurrency 1
    worst_p95_ms = 10000   # worst-case scenarios, concurrency 1
    peak_rss_mb = 300      # any scenario, concurrency 1
    loop_lag_ms = 200      # any scenario, concurrency 1
    required_limits = ["max_input_chars", "concurrency"]   # also: "timeout_s"
    linearity = true

    [known_gaps]           # optional: checks that fail until another branch lands
    checks = ["limits.max_input_chars"]
    branch = "fix/feedback-345-word-latex-bold"
    reason = "md.py is being changed there"

Where the numbers come from (set from the image run, or from the owner branch for components with a known gap): p95 5 times the slowest realistic call, worst-case p95 5 times the slowest capped worst case, memory 3 times plus 20 MB, event-loop lag 5 times with a floor of 100 ms. The first version used round policy numbers, up to 400 times the measurement. `run --reassess results.json` evaluates stored measurements against changed budgets.

The earlier policy: a tool call is something a person waits for, so a normal call may take 3 s (20 s with LibreOffice), and the worst input a model or an upload can produce at most 10 s of CPU (60 s with LibreOffice). A call may add 300 MB of memory (700 MB with LibreOffice): with the open-webui base of about 1.1 GB, a 2 GiB pod holds one such call next to it (test now has 4 GiB per pod). No call may block the event loop longer than 200 ms, because the pod serves every user's chat with it.

A required limit is read from the real module (`limits()` in `components.py`): an input cap constant, a semaphore or a timeout. A limit that is not there reads as missing and fails `limits.<name>`. `known_gaps` turns the listed checks into `xfail(strict=True)`: when the other branch lands, the test fails until the entry is removed.

## Capacity model

`capacity.py` turns the measurements, a deployment profile and explicit load assumptions into the safe number of parallel calls per tool and pod, and the headroom at the profile's user count. The profile (pod sizes and replicas, users, the idle working set, measured notes, and the limits of the shared model server, embedding and Docling) is a JSON file passed with `--capacity-profile` or `RESOURCES_CAPACITY_PROFILE`; without one the model uses `capacity_profile.example.json`, whose figures are placeholders. Bebbi Bot's own profile, with the figures measured on uat, is in the private results repository next to its results (`open-webui/resources/`). Every assumption is written to `results.json` (`assumptions`) and to the reading of each entry (`capacity[].assumption`).

## In the image

The numbers that count come from the built image (its Python, its libraries, its LibreOffice):

    docker build -f image/Dockerfile -t open-webui:resources .
    docker run --rm --cpus 2 --memory 8g --user 1001 -e RESOURCES_ENVIRONMENT=image:open-webui:resources \
      -v "$PWD:/work" -w /work -e PYTHONPATH=/work -e RESOURCES_GIT_REF=$(git rev-parse --abbrev-ref HEAD)@$(git rev-parse --short HEAD) --entrypoint python3 open-webui:resources \
      -m benchmarks.resources.run --out /work/benchmarks/resources/results.json

The harness uses only the standard library and the packages the tools themselves need. Inside the image `kdkp_office`, the hooks and the tools' libraries come from the image; `--cpus` and `--memory` apply the pod's limits, so wall times include CPU throttling and a cell that exceeds the memory limit is OOM-killed and reported as a crash.

## Other branches

`KDKP_ROOT=<worktree> uv run python -m benchmarks.resources.run --branch-of <branch> --only create_pdf --merge benchmarks/resources/results.json --out benchmarks/resources/results.json` measures a branch's tools and `kdkp_office` and adds the entries as `<id>@<branch>` (the branch needs its own environment, e.g. `UV_PROJECT_ENVIRONMENT`, when it adds dependencies).

Our full run (`results.json` in the private results repository) is the image run above (`open-webui:resources`, built from this branch, `--cpus 2 --memory 8g` = the uat pod) on an AMD Ryzen 9 7950X; the `@fix/...` entries were measured on the same host outside the image (the PDF branch needs WeasyPrint, which the image does not have). The harness replaces `_fetch`/`_open` of the edit tools; it still runs `kdkp_office.chat_files.check_archive` for the Word and PowerPoint tools, which `load_file(checked=True)` calls after reading the bytes.
