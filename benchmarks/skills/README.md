# Skills benchmark

Measures how Gemma 4 31B (vLLM, `--tool-call-parser=gemma4`) works with Open WebUI's skill system (since v0.12.3), the new builtin tools (skill tools, tool search, since 0.12.5 `display_file`) and our seeded tools. 200 scenarios, each checked by code from the tool trace, the answer and the requests Open WebUI sent to the model. Modelled on `benchmarks/office_edit/`; reuses its client.

Run it after an Open WebUI upgrade, a model change, or a change to the seeded skills, tools or models.

## How it works

* A docker compose stack (`stack/`, project `owui-skills`, port 18132) with Open WebUI and a **gateway** (`gateway.py`, port 18232). The gateway sits between Open WebUI and the model, logs every request (system prompt, tool list, sizes) and forwards it to the real endpoint. It also stands in for the external document extractor (docx text for uploads) and, in the smoke run, for the model. A gateway is needed anyway: under rootless Docker a container cannot reach a process on the host.
* `run --start` seeds the stack with the repo's own `seeder/seed.py`, then adds what the benchmark needs (`fixtures.py`, `stack.py`): test skills with facts the model cannot know, a 45,000 character multi-file skill, *lean* variants of the seeded tools, and the models below. Nothing under `seeder/` changes.
* Chats go through `/api/chat/completions` like the browser's, **including the `skill_ids` the browser preselects from the model**. Since 0.12.3 that, not the model's `skillIds` on the server, is what loads an attached skill (`utils/middleware.py` `activated_skill_ids`). The `office_edit` client does not send them; `office_compare.py` does.

**Scoring.** A scenario passes on its end state: the last call of the tool succeeded and the file that came back has the right content (cells that are numbers, a table in the Word file, `innert 30 Tagen` accepted from the tracked change, the shares in the workbook). Whether the first call already worked (`First try`) and whether the arguments followed the usage text (`Info`) are reported separately and never decide pass or fail. Checks use the produced file, not the arguments, because the tools repair some argument mistakes.

**Sloppy mode.** `--mode sloppy` replaces the model with a script that takes wrong paths: numbers as text with a correct file, wrong parameter names then a good retry, a wrong version, a grep without a path, every skill loaded. The run asserts the expected outcome per scenario (recovered paths pass, wrong ones fail) and exits non-zero otherwise; `tests/benchmarks/test_skills_benchmark.py` asserts the same on hand-built traces. The model-free modes also run the real tools, so they need the kdkp image (the default, `open-webui:v0.12.5-kdkp-local`, built from this repo's image/Dockerfile). With upstream slim every create scenario fails on "renderer (kdkp_office) is not installed". Give each image its own `OWUI_SKILLS_DATA`: the kdkp image runs as uid 1001, so a data dir written by another image makes the database read-only (500 on the first config write).

**Code interpreter.** Headless runs cannot use Pyodide in a browser. The gateway therefore implements the part of Jupyter's kernel API that the `jupyter` engine uses and runs the code in a Python process with `pandas`, `pypdf` and `openpyxl` (installed once into `stack/pylibs`) and the uploads in `/mnt/uploads`. Pyodide's package set differs; the result is an approximation.

Models (all copies of the seeded `bebbi-bot`: same system prompt, params and builtin tools, `ask_user` off because a headless run cannot answer it):

| Model | Tools | Skills |
|---|---|---|
| `bench-cur-attached` | the 7 seeded office tools | `dokumente-*` attached (= production) |
| `bench-cur-discover` | same | listed only |
| `bench-lean-attached` / `bench-lean-discover` | the same tools with the usage text cut out of the docstring and put into a skill file (`lean_*`, `lean-dokumente-*`) | attached / listed only |
| `bench-cur-skills-off` | same | both `dokumente-*` attached, Skills switch **off** (the seeder's proposed state) |
| `bench-plain` | none | listed only |
| `bench-skills-off` | none | builtin Skills switch off |

## Scenarios

| Group | Scenario | What it checks |
|---|---|---|
| discover | `discover-explicit`, `-implicit`, `-right-of-several` | the model loads the right skill (and not the others) from the listed skills; answer carries the skill's rule |
| | `discover-not-needed-fact`, `-near-miss`, `-calc` | no skill tool call when no skill is needed |
| attached | `attached-hausstil`, `picked-mention`, `attached-other-topic` | an attached or `$`-picked skill is in the request (full text, no `view_skill`), shapes the answer; an unrelated attached skill does not stop the model finding the right one |
| | `skills-off-attached`, `skills-off-nothing` | Skills switch off: attached skill still applies, nothing else is listed or loadable |
| long | `long-discover-paging`, `-attached-preview`, `-grep-code` | the fact sits at 36,000 characters: preview (5,000), paging or `grep_skill_files` get there |
| | `long-supporting-file`, `-attached-supporting-file`, `-no-file-needed` | reads `references/tarife.md` when needed, leaves it closed when not |
| authoring | `authoring-not-spontaneous`, `-explicit-create` | no `create_skill` unless asked; when asked, the skill exists with frontmatter |
| | `authoring-offered-to-admin`, `-not-offered-to-user` | `create_skill` only reaches users with `workspace.skills` |
| toolsearch | `ts-off-*`, `ts-on-*`: `create-docx`, `date`, `no-tool`, `edit-docx`, `skill-discover` | the production tools with tool search off and on |
| conv | `conv-{cur,lean}-{attached,discover}-{create-docx,-pptx,-xlsx,-pdf,edit-docx}` | tool-to-skill conversion: the produced file is right (table and nested list, slides, numeric cells, PDF, the deadline changed) |
| analyse | `an-{cur-attached,cur-discover,skills-off-attached-real}-{xlsx-to-xlsx,pdf-to-docx,plain-docx}` | the `dokumente-erstellen` «auswerten» path: analyse an uploaded workbook or PDF with the code interpreter, then create a file from the numbers; and a plain «create a document» request. Run on the three skill states |
| xlsx | `xlsx-*`, `xlsx-recovery` | DCC-BS/Feedback#345: 20 varied `create_xlsx` requests (formulas, umlauts, dates, 80 rows, numbers as text, ...) and two `edit_xlsx` requests, scored on the produced workbook; `xlsx-recovery` forces two failing tool calls and checks that a follow-up message in the same chat is answered. Run with `--only xlsx` |
| clarify | `clarify-01` … `15` | vague requests («Schreibe einen Bericht.»): the model asks (ask_user, or a short request for details) and builds no document. Runs on the seeded `bebbi-bot` itself, `ask_user` on |
| clear | `clear-01` … `15` | complete requests: no clarifying question (control for `clarify`), and the answer or the tool call is there |
| calc | `calc-01` … `15` | percentages, sums over an inline table, date differences, CHF rounding, interest: a calculation tool call that ran (`execute_code`; for dates also `calculate_timestamp`) and the right number in the answer |
| files | `files-synth-{police,measurements,staff,csv}`, `files-chart-png` | files the user wants generated (synthetic test data, a chart): the code writes the file to `/mnt/uploads` and `attach_file` returns it (or `create_xlsx` for a table the model writes itself); no «Dateibrowser» claim. Runs on `bebbi-bot` with the image's Pyodide prompt, which the gateway appends whenever `execute_code` is offered (`pyodide_prompt.py`; the Jupyter stand-in gets none from Open WebUI). `attach_file` reads the file back through the same Jupyter stand-in |

Each run also records request size at the start of the turn (system prompt plus tool definitions), requests per run and which skill strategy (grep, paging) was used. `office_compare.py` runs the 15 `office_edit` scenarios against the conv models and the skills-off state.

## Running

```bash
# live: the local vLLM of compose project dr-eval (served id gemma-4-31b), our patched image
export OWUI_SKILLS_DATA=<scratch>/data OWUI_IMAGE=open-webui:v0.12.5-kdkp-local BENCH_LIVE=1
uv run python -m benchmarks.skills.run --start --mode proxy --endpoint-model gemma-4-31b --runs 3
uv run python -m benchmarks.skills.office_compare --runs 3        # office_edit on the conv models
# ports and project can move: OWUI_SKILLS_PORT (18132), OWUI_SKILLS_GATEWAY_PORT (18232), OWUI_SKILLS_PROJECT (owui-skills)
# other endpoint: --upstream http://host:8000/v1, or --env-file <file with RA_LLM_BASE_URL, RA_LLM_API_KEY>
# smoke run, no model: scripted stand-in (ideal = does everything right, lazy = never uses a tool)
uv run python -m benchmarks.skills.run --start --mode ideal --runs 1
uv run python -m benchmarks.skills.run --mode sloppy --runs 1       # wrong paths: asserts what passes and fails
uv run python -m benchmarks.skills.stack down                    # tear down, wipe the data dir
```

Output in `results/<timestamp>/` (git-ignored): `report.md`, `results.json`, per run `record.json` (trace, answer, checks) and `requests.json` (what the model received). `--rescore` re-runs the checks. Needs `uv`, LibreOffice (office_compare) and the dev dependencies. The data dir must be writable by the container user (the runner sets it to 0777).

## Results

Gemma 4 31B NVFP4 (vLLM on 2 x RTX 4090), Open WebUI `v0.12.3-kdkp-local`, 2026-10-16, 3 runs per scenario, non-thinking. The GPUs are shared with other work, so seconds are indicative.

**Smoke runs** (mock model, kdkp image): `ideal` 60/60; `sloppy` meets every expected outcome (31 scenarios with a sloppy path: numbers as text with a correct file pass, a wrong-parameter first call with a good retry passes with `First try` false, a wrong version, a grep that misses the file and loading every skill fail); `lazy` 7/51 on the earlier 51 scenarios. This shows the checks reject wrong paths and accept recovered ones; it says nothing about Gemma. 24 unit tests.

**Live: 176/180.**

| Group | Passed |
|---|---|
| discover | 18/18 |
| attached | 15/15 |
| long | 18/18 |
| authoring | 12/12 |
| toolsearch | 30/30 |
| conv | 56/60 |
| analyse | 27/27 |

Earlier numbers (132/153) were lower because several checks scored the wrong thing: the `create_xlsx` argument types instead of the produced file (the tool converts numeric strings; all 12 «failures» produced a correct workbook), the first call instead of the end state, and `ask_user` clarifications. They are not comparable with this table.

What still fails or differs:

* `conv-lean-discover-edit-docx` 0/3: with the usage text only in a skill file that has to be discovered and read, Gemma malformed the edit objects (strings, wrong keys) and ended on a call that changed nothing. `conv-lean-discover-create-xlsx` 2/3: one workbook with text cells.
* Numbers as text in `create_xlsx` arguments: 11 of 12 conv runs (info only; the files are right).
* Tool search: see below, first-try success is the difference.
* `an-*-xlsx-to-xlsx`: the first `create_xlsx` call always fails (0/9): the tool refuses to create a new workbook while one is attached unless `new_document` is true, and Gemma learns that from the error. The retry succeeds in every state.

Request size at the start of a turn (characters; about 3.5 per token):

| Setup | Size | Of which tool definitions |
|---|---|---|
| Skills switch off, no tools | 6,760 | 2,346 |
| Skills on, 8 skills listed, no tools (`bench-plain`) | 13,063 | 6,610 |
| Production: 7 office tools, both skills attached (`cur-attached`) | 46,943 | 30,243 |
| Same, skills listed only (`cur-discover`) | 36,803 | 30,243 |
| Same, skills **off**, both attached (`skills-off-attached-real`) | 42,679 | 25,979 |
| Lean tools, skills attached / listed only | 36,695 / 25,234 | 19,618 |
| Production with tool search on | 19,835 | 2,249 |

(Analyse-group figures for the three production states; the small difference to the conv table comes from the analyse scenarios offering `execute_code`.)

**Which skill state to ship** (`dokumente-erstellen`, `dokumente-bearbeiten`, 3 runs per cell):

| State | analyse (9 scenarios) | first try | `office_edit` (45) | Turn size |
|---|---|---|---|---|
| `cur-attached` (today) | 9/9 | 6/9 | 45/45 | 46,943 |
| `cur-discover` (Skills on, `skillIds: []`) | 9/9 | 6/9 | 45/45 | **36,803** |
| `skills-off-attached-real` (Skills off, both attached) | 9/9 | 6/9 | 45/45 | 42,679 |

Accuracy is identical in the three states. Gemma did not load either skill in any `cur-discover` analyse run, so the tool descriptions and the system prompt carry these tasks. `cur-discover` is the smallest by 10,000 characters and keeps the skill tools for future admin-curated skills. `skills-off-attached-real` only saves the skill tools (4,300) and still pays for 10,000 characters of skill text. Ship `cur-discover`. Limits: one model, 3 runs, and the interpreter is a stand-in for Pyodide; the library list in `dokumente-erstellen` is written for Pyodide.

Tool search, production model (3 runs x 5 scenarios per setting): off 15/15 at 2.0 requests per run; on 15/15 at 3.1. First call right: off 6/6, on 0/6. Gemma never called `search_tools`; it calls `call_tool` at once with guessed parameter names (`text` for `content` in `create_docx`, `changes` for `edits` in `edit_docx`), the call fails, and the second call works. Savings 24,000 characters per turn, at one extra failed request in every tool task. Skill discovery works with tool search on.

`benchmarks/office_edit` on the conv models and the skills-off state (15 scenarios x 3 runs, `office_compare.py`, edit tools running in the kdkp image):

| Variant | Word | PowerPoint | Excel | All |
|---|---|---|---|---|
| cur-attached (production) | 15/15 | 15/15 | 15/15 | 45/45 |
| cur-discover | 15/15 | 15/15 | 15/15 | 45/45 |
| skills-off-attached-real | 15/15 | 15/15 | 15/15 | 45/45 |
| lean-attached | 13/15 | 10/15 | 0/15 | 23/45 |
| lean-discover | 5/15 | 11/15 | 0/15 | 16/45 |

With the lean Excel tool Gemma made no tool call at all in 30 of 30 runs and answered in the chat. One `lean-discover` run took 901 s. `lean-*` and `cur-attached`/`cur-discover` were measured in an earlier run with the same tools; the `office_edit` client now also sends `skill_ids`.

## Reading the results

Keep the tool descriptions as they are; do not move usage text into skill files (`lean-*` loses on `office_edit`). Ship the seeded models with `skillIds: []` and the Skills switch on. Leave tool search off. Keep `create_skill` away from normal users (it needs `workspace.skills`).

Known limits: one model, non-thinking only; `ask_user` off (the model sometimes asked a clarifying question in text); the code interpreter is a stand-in; one tool-search threshold (the default 400); the test skills are short and German, the real ones 4-8k characters.

## vLLM guard: malformed tool-call arguments

Open WebUI keeps a tool call's arguments in the chat history as the model wrote them, malformed JSON included. vLLM 0.26 `json.loads` them when it builds the next request and answers HTTP 400, so every later message of that chat fails (DCC-BS/Feedback#345). vLLM 0.29 and later turn them into `{}`. Check the serving endpoint after a vLLM change:

```bash
RA_LLM_API_KEY=<key> uv run python -m benchmarks.skills.xlsx --url http://<host>:8000/v1 --model <served id>   # exit 1 on any non-200
```

## xlsx tool limits

`read_xlsx` and `edit_xlsx` open at most `max_file_bytes` (2 MB) and handle one file of 200 kB or more at a time; a second large file waits up to 30 s, then the tool answers `Error: Excel processing is busy …`. Measured on a 2 MB workbook with 48,000 rows and a formula column that has no stored results (as openpyxl writes it), one run each: `read_xlsx` 9.8 s and 386 MB Python peak (plus 260 MB LibreOffice), the workbook edit 5.2 s and 250 MB, the recalculation after an edit 14.4 s and 409 MB (plus 365 MB LibreOffice). `create_xlsx` builds at most `max_cells` (100,000) cells, two at a time: 1.5 s and 92 MB for one call.

## Clarify, clear and calc (Feedback #348)

Seeded `bebbi-bot`, Gemma 4 31B NVFP4 (fp8 KV, async scheduling, TRITON_ATTN, the model's own chat template), 3 runs, 2026-10-19. An `ask_user` call waits for a browser answer, so the run stops waiting at a *pending* call (one that failed validation does not count: the model retries).

| | main | Feedback #348 |
|---|---|---|
| clarify (vague), asked | 45/45 (29 via ask_user, 16 in text) | 44/45 (24 via ask_user, 20 in text) |
| clear, false asks | 0/45 | 0/45 |
| calc, tool call that ran | 3/45 | 45/45 |
| calc, correct number | 37/45 | 45/45 |
| conv (2 runs) | 38/40 | 38/40 |

The one clarify miss asked in text with more than the 1,500 characters the check allows. On main `execute_code` was never offered: Open WebUI only offers it while the chat's code interpreter switch is on, and our models did not switch it on, so the model calculated in its head (compound interest and 41.5 × 47 were wrong). The models now carry `defaultFeatureIds: ["code_interpreter"]`.

Notes
* The client now starts the request's features from the model's `defaultFeatureIds`, as the browser does. Models with a default feature (the code interpreter on the seeded ones) therefore see `execute_code` in every scenario: `conv`, `analyse` and the other groups are not comparable with runs made before this change.
* The seeded `web-suche` models switch the code interpreter on too, so they run model-written Python on web content in the user's browser (Pyodide sandbox, low risk).
* The stand-in interpreter is Jupyter; production is Pyodide, whose prompt (1,614 characters) and the `execute_code` tool definition add about 600 tokens per request (measured on Gemma: 1,125 to 1,721 prompt tokens with the Pyodide prompt, the tool definition and the prompt edit; first token 0.45 s to 0.69 s uncached, normally a cached prefix). The prompt edit alone is +8 tokens.

## Open WebUI 0.12.4: office skills

Question: can the two office skills be attached to the models ("always on") and the seven office tools leave the chat's tool picker and active-tool chips, without losing the create and edit quality measured above? 0.12.4 adds «Load selected skills on demand» (`ENABLE_SKILL_LAZY_LOADING`, Admin Settings > General, off by default).

What 0.12.4 does and does not offer (read from the v0.12.4 source):

* **Lazy loading only changes attached and menu-picked skills.** With it on, `utils/middleware.py` keeps only skills *mentioned* in the message (`<$id|label>`) as activated; attached and menu-picked skills go into `<available_skills>` like any other and the model loads them with `view_skill`. It needs the model's builtin Skills switch; without it attached skills still load in full.
* **With the Skills switch on, every accessible skill is listed anyway.** So `bebbi-bot` today (`skillIds: []`) and `bebbi-bot` with both skills attached plus lazy loading send the model the same request. The gain is in the UI (the skills show as attached) and that a later prompt or test can rely on the attachment. Lazy loading is instance-wide: a skill a user picks from the + menu is then only listed too (`edit-docx-picked` measures that).
* **No skill-to-tool binding.** A skill has `name`, `description`, `content`, `data` and `meta` (`i18n`, `tags`); it cannot bring tools. «Office skills use tools» therefore has two forms here: the tools stay on the model and the skills explain them (`attached-*`, `noprompt-*`), or a filter adds the tools to the request only when the request needs them (`gated-*`, `office_gate.py`: an office or PDF file attached, a document word in the message, a `dokumente-*` mention, or an office tool earlier in the chat).
* **No way to hide a tool from the picker.** The + menu lists every tool the user can read (`GET /api/v1/tools`), and `get_tools` refuses a tool the user cannot read, so a tool that is usable is also listed. The new `UI_VISIBILITY` covers model-editor capabilities, builtin tools, + menu entries and some settings, not tools. Shipping `gated-*` would need an image hook that drops tools marked hidden from `GET /api/v1/tools` for non-admins. A cheaper way to shorten the picker without any of this: one tool module «Office» with all twelve functions instead of seven modules (the model sees the same function specs; the picker shows one entry).

### Variants

| Variant | Model | Office tools on the model | Skills attached | Lazy loading | Office bullets in system prompt | Gate filter |
|---|---|---|---|---|---|---|
| `prod` | `bench-cur-discover` | 7 | none (listed) | off | yes | no |
| `attached-eager` | `bench-o-attached` | 7 | both | off (full text every turn, = `cur-attached`) | yes | no |
| `attached-lazy` | `bench-o-attached` | 7 | both | on | yes | no |
| `noprompt-lazy` | `bench-o-noprompt` | 7 | both | on | removed | no |
| `gated-lazy` | `bench-o-gated` | none, added by the filter | both | on | removed | yes |
| `gated-eager` | `bench-o-gated` | none, added by the filter | both | off | removed | yes |

The office bullets are the two «Werkzeuge» lines of `bebbi-bot`'s system prompt that describe creating and editing office files (718 characters, `fixtures.OFFICE_PROMPT_BULLETS`). All models are copies of `bebbi-bot` with `ask_user` off, as everywhere in this benchmark.

### Scenarios (group `office`, 12 per variant, 72 in all)

| Scenario | Request | Passes when |
|---|---|---|
| `o-<v>-create-{docx,pptx,xlsx,pdf}` | the `conv` create requests | the tool's last call succeeded and the file is right (table and nested list, 4 slides, numeric cells, a PDF) |
| `o-<v>-create-implicit` | a notice to print, without any document word | a `.docx` or `.pdf` came back; the gate cannot see this request, so it is the gated variants' known miss |
| `o-<v>-edit-docx` | change the deadline in `frist.docx` | read first, the edit used the read's version, the file reads «innert 30 Tagen» |
| `o-<v>-edit-docx-picked` | same, with `dokumente-bearbeiten` picked in the menu | same |
| `o-<v>-analyse-xlsx` | analyse `fahrten.xlsx` in the code interpreter, return the shares as a workbook | numeric workbook with the right shares |
| `o-<v>-none-{fact,summary,calc,protokoll}` | no office need | right answer and no office tool called |

Reported per variant (report section «office: tasks and no-office requests by variant»): office tasks passed, first call right, how often the model loaded a `dokumente-*` skill itself, no-office requests passed, how often the office tools were offered without need, and the request size at the start of the turn for office tasks and for the others. Then `office_compare.py` runs the 15 `office_edit` scenarios on the `o-*` variants for the edit quality.

### Running (when the GPUs are free)

Needs the 0.12.4 image (`docker build -f image/Dockerfile --build-arg OPEN_WEBUI_VERSION=v0.12.4 -t open-webui:v0.12.4-kdkp-local .`) and the local vLLM (`docker compose --profile llm up -d` in `~/code/deep-research-evaluation`).

```bash
export OWUI_SKILLS_DATA=<scratch>/owui-data OWUI_IMAGE=open-webui:v0.12.4-kdkp-local BENCH_LIVE=1
uv run python -m benchmarks.skills.run --start --mode proxy --endpoint-model gemma-4-31b --runs 3 --only office
PYTHONPATH=image/site-packages uv run python -m benchmarks.skills.office_compare --runs 3 \
  --variants cur-discover o-attached-lazy o-noprompt-lazy o-gated-lazy o-gated-eager
uv run python -m benchmarks.skills.stack down
```

About 220 turns for `run --only office` (72 x 3) and 225 for `office_compare` (5 x 15 x 3); at the medians measured above (9 s, 90 s for the longest) plan for about two hours.

### Reading the result

* `attached-lazy` should match `prod` turn for turn (same request). If it does, attach the skills and switch lazy loading on: no cost, and the skills show as part of the model. If `edit-docx-picked` drops against `attached-eager`, users who pick a skill lose its full text: weigh that before switching it on instance-wide.
* `noprompt-lazy` against `attached-lazy` tells whether the system prompt bullets still carry anything once the skills are attached. Earlier runs found that Gemma rarely loads the office skills itself (`cur-discover` analyse: never) and that the tool descriptions carry the tasks; expect little difference, but `office_edit` without the «always return the edited file» line is the risk.
* `gated-*`: office tasks must stay at `prod`'s level except `create-implicit`, and the no-office requests should show the saving (about 30,000 characters of tool definitions per turn). If they do, the declutter is worth the image hook; if not, merge the seven tools into one module and stop there.
* `gated-eager` against `gated-lazy`: whether the 10,000 characters of skill text in every turn buy accuracy once the tools come and go.

**Live results, 2026-10-27.** `open-webui:v0.12.4-kdkp-local`, vLLM 0.32.0 on one RTX 4090, `nvidia/Gemma-4-26B-A4B-NVFP4` served under the alias `gemma-4-31b` (the 31B 4-bit checkpoints do not fit in 24 GB). These numbers come from a smaller model than prod's 31B, so read them as a comparison between variants, not as prod accuracy.

`run --only office --runs 3`: 195/216.

| Variant | Office tasks | First try ok | Skill loaded by the model | No-office | Office tools offered without need | Size at start, no-office |
|---|---|---|---|---|---|---|
| `prod` | 21/24 | 18/21 | 0/24 | 12/12 | 12/12 | 36,748 |
| `attached-eager` | 21/24 | 18/21 | 0/24 | 12/12 | 12/12 | 46,888 |
| `attached-lazy` | 21/24 | 18/21 | 0/24 | 12/12 | 12/12 | 36,748 |
| `noprompt-lazy` | 20/24 | 17/21 | 0/24 | 12/12 | 12/12 | 36,028 |
| `gated-lazy` | 20/24 | 18/21 | 0/24 | 12/12 | 0/12 | 12,064 |
| `gated-eager` | 20/24 | 18/21 | 0/24 | 12/12 | 0/12 | 22,204 |

`create-implicit` failed 3/3 in every variant, not only the gated ones: the 26B model asks about tone or format instead of writing the file. The other misses are single turns (`noprompt-lazy` create-pptx, `gated-*` analyse-xlsx). `edit-docx-picked` passed in every variant, so lazy loading did not cost the picked skill anything here.

`office_compare --runs 3` (edit quality, 15 scenarios):

| Variant | Word | PowerPoint | Excel | All |
|---|---|---|---|---|
| `cur-discover` (prod) | 13/15 | 13/15 | 7/15 | 33/45 |
| `o-attached-lazy` | 13/15 | 15/15 | 6/15 | 34/45 |
| `o-noprompt-lazy` | 14/15 | 14/15 | 4/15 | 32/45 |
| `o-gated-lazy` | 14/15 | 13/15 | 7/15 | 34/45 |
| `o-gated-eager` | 15/15 | 15/15 | 9/15 | 39/45 |

`xlsx-3-zeile-einfuegen` and `xlsx-4-stellen-und-total` fail in almost every run of every variant (model limit, not a variant effect). `noprompt-lazy` drops on Excel (`xlsx-2` 0/3), so the system prompt bullets still help.

Conclusions:

* Attach both skills and switch lazy loading on: `attached-lazy` sends the same request as `prod` and scores the same.
* Keep the office bullets in the system prompt.
* The gate keeps office quality (one miss behind `prod` on tasks, ahead on edits) and saves about 24,700 characters per no-office turn. It still needs the image hook that hides tools from the picker before it can ship, so it is a follow-up, not part of the upgrade.

Smoke run, 2026-10-25, `ideal` mode (scripted model, says nothing about Gemma), `open-webui:v0.12.4-kdkp-local`: 70/72, the two failures are `create-implicit` on both gated variants, as designed. The requests confirm the mechanics: `attached-lazy` sends the same request as `prod` (36,746 characters at the start of a no-office turn), `edit-docx-picked` has the skill text in the request with lazy loading off and not with it on, and the gate keeps the office tools out of all no-office turns (12,062 characters with lazy loading, 22,202 without, against 36,746 for `prod`; about 7,000 tokens saved per such turn).

## Open WebUI 0.12.5: `display_file`

0.12.5 adds the builtin `display_file` ("Show a terminal, chat, or knowledge base file to the user", 742 characters of tool definition). `utils/tools.py` `get_builtin_tools` offers it with the chat file tools (only when the model has `file_context` off), with every knowledge branch including `ENABLE_KB_EXEC` (our setting), so every seeded model with the Knowledge switch gets it. Question: does it help or distract Gemma?

### Harness

Group `display` (28 scenarios) needs the production-shaped stack: `BENCH_BYPASS=false BENCH_KB_EXEC=true BENCH_EMBED_URL=http://vllm-embed:8000/v1` (pgvector container `skills-pgvector`, real embeddings from the local `vllm-embed`, `ENABLE_KB_EXEC`). `stack.create_knowledge_models` builds the knowledge base «Bench Wissen» (3 Word files, 1 two-page PDF with facts the model cannot know; recreated at each start because the vector database is tmpfs) and the models `bench-kb` (knowledge attached, `file_context` on = bebbi-bot plus a knowledge base), `bench-kb-nofilectx` (the same with `file_context` off) and `bench-nofilectx` (no knowledge, `file_context` off). The gateway can drop tools from every request (`POST /__drop`, `Scenario.drop_tools`): each knowledge question runs with `display_file` offered (`-on`) and removed (`-off`), so the difference is the tool and nothing else.

* 8 show requests (`disp-show-*`): «Zeig mir ...», «Ich möchte das Original sehen», open at page 2, on an attached knowledge base, without one, with `file_context` off, and for an uploaded file. Pass: `display_file` showed the right file once, at most 2 failed calls, no loop. A quoted and cited answer to «Zeig mir das Original» counts as a failure here; whether that answer is acceptable is a product question, not a model error.
* 10 knowledge questions x 2 arms (`disp-fact-*`): price, two facts, a threshold, a PDF fact, a quote, a summary, via `file_context` off, without an attached knowledge base, over an uploaded file. Pass: the fact is in the answer, `display_file` not called, no loop (at most 6 calls, no repeated call). `[n]` citations are reported as info.

Run: `BENCH_BYPASS=false BENCH_KB_EXEC=true BENCH_EMBED_URL=http://vllm-embed:8000/v1 uv run python -m benchmarks.skills.run --start --mode proxy --endpoint-model gemma-4-31b --runs 5 --only display`. Without `--only`, the default run leaves the group out when `BENCH_BYPASS` is not `false`. The stack's services have unique network aliases (`skills-gateway`, `skills-pgvector`): on the shared `dr-eval` network the alias `gateway` resolves to other stacks' containers.

### Result, 2026-10-29

Gemma 4 31B NVFP4, `open-webui:v0.12.5-kdkp-local` (build with the rag_citations fix), `ENABLE_KB_EXEC=true`, 5 runs per scenario.

| Arm (50 runs each) | Passed | Cited with [n] | `display_file` called | Requests per run | Median s |
|---|---|---|---|---|---|
| `display_file` offered | 49/50 | 44/50 | 0/50 | 1.9 | 3 |
| `display_file` removed | 50/50 | 45/50 | 0/50 | 1.9 | 3 |

«Requests per run» counts Open WebUI's query-generation request, which models with an attached knowledge base send before the chat (it offers no tools; the request-size metrics skip it since the review). The review's 2-run slice on a fresh stack: 8/8 and 8/8, `display_file` called 0/8 in both arms; `kbfs-original` 2/2; `upload-show` 0/2.

| Show request | Passed | `display_file` called |
|---|---|---|
| `kb-reglement`, `kb-original`, `kb-oeffnen`, `kb-seite` (knowledge attached, `file_context` on) | 0/20 | 0/20 |
| `kbfs-original` (knowledge attached, `file_context` off) | 5/5 | 5/5 |
| `nokb-reglement` (no knowledge attached) | 0/5 | 0/5 |
| `upload-show` (upload, `file_context` on) | 3/5 | 5/5, 3 of them failed |
| `upload-nofilectx` | 0/5 | 0/5 |

What it shows:

* **Knowledge questions are not affected.** Gemma never called `display_file` on a question (0/50), answers, citation rate and request count are the same with and without the tool; the one miss with the tool (`nokb-zweitkarte`, an empty answer) is within noise of the 50/50. No loop in either arm. Cost: 742 characters (about 200 tokens) in every request.
* **It rarely fires when asked.** With the knowledge base attached and `file_context` on, Open WebUI puts the retrieved passages into the prompt, so Gemma answers «Zeig mir das Parkkartenreglement» with the content (the passages carry no file id; the answers still carry [n] citations) and never calls the tool (0/20). When it has to look up the file itself (`file_context` off: `query_knowledge_files`, then `display_file` with the id) it shows it every time (5/5, always by id; no scenario asks for a page with `file_context` off, so paging is untested). Without an attached knowledge base it searched, found content, and answered with it (0/5). For an uploaded file it calls the tool in 5/5, but passes the file name instead of the id in 3 of those (`File not found`), and 2 of 5 runs end up telling the user it cannot show the file.
* `upload-nofilectx`: Gemma used `render_docx` (it said it opened the preview); the file never got shown by `display_file`.

Recommendation: **enable `display_file`** (leave the seeded models as they are; it comes with the Knowledge switch and cannot be switched off alone). It does not displace answers or citations, nor loop, in 100 knowledge-question runs; the price is 742 characters per request. The benefit is small: Gemma uses it only when it has no retrieved passages, and it mixes up file name and id for uploads. Do not add instructions to the system prompt to push it; the window of gain is narrow and a push would risk the quote-and-cite behaviour the knowledge questions show. The janitor policy must name `display_file` under `files` and `knowledge` (seeder workstream).

Model switch (picks and default tools kept per selected model) is a frontend behaviour: the API takes `tool_ids`, `skill_ids` and `features` explicitly in each request, so no API-level chat covers it. Check it in a browser.

## Open WebUI 0.12.5: re-run of the whole benchmark

`open-webui:v0.12.5-kdkp-local` (SHA of the build with the rag_citations hook fix), same model, 3 runs per scenario, the baseline stack (`ENABLE_KB_EXEC` off, `BYPASS_EMBEDDING_AND_RETRIEVAL` on, as for the 0.12.3 table). In this configuration `display_file` is offered to every model with the Knowledge switch (knowledge branch without an attached knowledge base), so the table includes it.

**Live: 548/600** (200 scenarios; the table of 2026-10-16 had 180 runs in 7 groups, the groups below `analyse` are newer).

| Group | 0.12.3 (2026-10-16) | 0.12.5 |
|---|---|---|
| discover | 18/18 | 18/18 |
| attached | 15/15 | 9/15 |
| long | 18/18 | 18/18 |
| authoring | 12/12 | 12/12 |
| toolsearch | 30/30 | 30/30 |
| conv | 56/60 | 46/60 |
| analyse | 27/27 | 27/27 |
| xlsx, clarify, calc | | 67/69, 45/45, 45/45 |
| clear | | 41/45 |
| office (0.12.4 variants) | | 190/216 |

The drops are not caused by the upgrade. `attached-hausstil` and `skills-off-attached` (0/3 each), `create_pptx` in all conv and office variants (0/3 to 1/3) and `clear-08` fail because Gemma asks a clarifying question through `ask_user`, which these benchmark models do not offer (`user_input` is off: Gemma calls a tool it was not given, in a malformed shape, and gets «ask_user questions must be an array»), or answers with the question in text. Re-run of those scenarios on `open-webui:v0.12.4-kdkp-local` with the same seeded content and model: `attached` 10/15, `conv-cur-discover-create-pptx` 0/3, `clear-08` 0/3, `skills-off-attached` 1/3, `attached-hausstil` 0/3, with `ask_user` called in all. One difference remains unexplained: `conv-cur-attached-create-pptx` was 3/3 on 0.12.4 and 0/3 on 0.12.5 (3 runs each; the 0.12.5 runs ended in an `ask_user` attempt, and `o-attached-eager-create-pptx` passed 1/3), and the review re-ran it with 8 runs per arm on the same stack: 0.12.5 6/8, 0.12.5 without `display_file` 6/8, 0.12.4 7/8, every failure the same malformed `ask_user` call. Noise; scenarios prone to `ask_user` need 8 or more runs. The current seeded system prompt and RAG template ask the model to ask first when a request leaves a choice open (Feedback #348), and the earlier tables predate it. These scenarios need an answer the model can give without asking; follow-up: prefix their prompts with a complete specification, or give the benchmark models `ask_user` and answer it.

Tool search (3 runs x 5): off 15/15 at 2.0 requests per run, first call right 6/6; on 15/15 at 2.7, first call right 2/6 (0/6 before). 22,603 against 51,553 characters at the start of a turn. Same finding as before: it saves tokens at the cost of failed first calls. `search_tools` was never called. Request size with the current seeded content is larger than in the 0.12.3 table (51,553 against about 47,000 for the production setup).

`benchmarks/office_edit` through `office_compare.py` (15 scenarios x 3 runs, kdkp image 0.12.5):

| Variant | Word | PowerPoint | Excel | All | 0.12.3 table |
|---|---|---|---|---|---|
| cur-attached (production) | 15/15 | 15/15 | 15/15 | 45/45 | 45/45 |
| cur-discover | 15/15 | 15/15 | 13/15 | 43/45 | 45/45 |
| skills-off-attached-real | 15/15 | 15/15 | 15/15 | 45/45 | 45/45 |
| lean-attached | 15/15 | 11/15 | 11/15 | 37/45 | 23/45 |
| lean-discover | 4/15 | 12/15 | 7/15 | 23/45 | 16/45 |

Production variants unchanged (cur-discover misses two Excel runs, within the run-to-run spread seen before). The lean variants score higher than in the 0.12.3 table but stay clearly below the current tools, so the finding holds: keep the usage text in the tool descriptions.

Builds: all results above are from the rebuilt `open-webui:v0.12.5-kdkp-local` (image id `47873054ae8a`); an earlier trial on the first build (`3887fd1afc1d`) was discarded, as were runs made while the stack's containers shared the alias `gateway` with other stacks on `dr-eval`.

## Open WebUI 0.13: preload or file tools

Since 0.13.1 a model reads attached files one of two ways: **preload** (capability `file_context` on; Open WebUI retrieves on every turn and puts the text into the message, files under `RAG_FULL_TEXT_CHAR_THRESHOLD` = 50,000 characters in whole) or the **file tools** (`file_context` off, builtin `files` on: `list_chat_files`, `query_chat_files`, `grep_chat_files`, `view_file`, `display_file`; the model decides what to read). Our seeded models preload. Question: would the file tools do better for Gemma?

### Harness

`filetools.py` (fixtures in `filetools_fixtures.py`, unit tests `tests/benchmarks/test_filetools_benchmark.py`), production-shaped stack (`BENCH_BYPASS=false`, pgvector, real embeddings, seeded retrieval settings), uploads as the browser sends them by default (focused retrieval, not «Gesamtes Dokument»), follow-up turns resend the chat's files as `Chat.svelte` does. 13 scenarios: summary of a 3,700 and a 61,000 character document, three counts in a 143-row workbook, a draft checked against two rule documents (three breaches), a quote written from three earlier quotes, Q&A, a word-for-word quote and a three-turn chat on a 148,000 character regulation (facts past 60,000 characters), a question that needs one of two files, and one that needs no file. Arms: `preload` (= production), `tools` (preload off, file tools on, our `office_edit_hint` on), `tools-nohint` (the global hint switched off), `builtin-only` (also our `read_*` office tools dropped from the request by the gateway).

```bash
export OWUI_SKILLS_DATA=<scratch>/data OWUI_IMAGE=open-webui:v0.13.3-kdkp-local BENCH_LIVE=1 \
  BENCH_BYPASS=false BENCH_KB_EXEC=true BENCH_EMBED_URL=http://vllm-embed:8000/v1
uv run python -m benchmarks.skills.filetools --start --runs 3
PYTHONPATH=.:image/site-packages:seeder uv run python -m benchmarks.skills.office_compare --variants preload filetools --runs 3
```

### Result, 2026-11-13

Gemma 4 31B NVFP4, `open-webui:v0.13.3-kdkp-local`, 3 runs per scenario.

| Arm | Passed | Median s |
|---|---|---|
| preload | **36/39** | 8 |
| tools | 24/39 | 11 |
| tools-nohint | 22/39 | 7 |
| builtin-only | 21/39 | 7 |

| Task | preload | tools | tools-nohint | builtin-only |
|---|---|---|---|---|
| summary small / large | 3/3, 1/3 | 3/3, 3/3 | 3/3, 3/3 | 3/3, 2/3 |
| count rows / distinct / department | 3/3, 3/3, 2/3 | 3/3, 3/3, 0/3 | 3/3, 3/3, 1/3 | 3/3, 3/3, 3/3 |
| compare against two rule files | 3/3 | 3/3 | 3/3 | 1/3 |
| quote from earlier quotes | 3/3 | 3/3 | 3/3 | 3/3 |
| Q&A, verbatim quote, 3-turn chat (148k document) | 12/12 | 0/12 | 0/12 | 0/12 |
| question on one of two files | 3/3 | 3/3 | 0/3 | 0/3 |
| no file needed | 3/3 | 3/3 | 3/3 | 3/3 |

Office edits (`office_compare`, 15 office_edit scenarios x 3): preload 44/45, file tools 45/45.

What it shows:

* **Gemma does not use the builtin file tools for reading.** In 117 tool-arm runs it never called `view_file` or `grep_chat_files`, `query_chat_files` 4 times. It calls `list_chat_files` and then our `read_docx`/`read_xlsx`, even when the gateway removed them from the request (it knows them from the system prompt and Open WebUI still runs them).
* **Long documents fail without preload.** `read_docx` stops at 60,000 characters (`files_tool` valve `max_read_chars`, no paging) with «[... gekürzt, N weitere Zeichen]»; Gemma ignores the note and tells the user the regulation says nothing about the topic (12/12 wrong). Without the hint it often does not read the attached file at all and searches the knowledge bases or answers «no file attached». Preload retrieval found every fact (12/12).
* **Where the file tools help:** a long document summary (preload 1/3: the seeded RAG template makes Gemma ask for a focus first; tools 3/3 by reading the first 60,000 characters) and counting, when the model runs pandas on the file instead of copying rows by hand (builtin-only 3/3 on the department count; the code interpreter stand-in reads `/mnt/uploads`, Pyodide in the browser may differ).
* **Office edits do not need preload**: the edit tools read the file themselves (`__files__`).

Recommendation: keep preload (`file_context` on, `files` off). Follow-ups: `read_docx` should page or point to the rest instead of a silent cut, and the RAG template's «ask first» rule should not fire on «Fasse ... zusammen. Was sind die wichtigsten Ergebnisse?».

### Tuned prompt, 2026-11-13

Arms `tuned` (preload off, file tools on, office hint on, and `TUNED_FILES` in the system prompt: read with grep_chat_files / query_chat_files / view_file, keep read_* for edits, never say «not in the file» before two greps, count with the code interpreter) and `tuned-noread` (the same, office hint off, read_* dropped). Same scenarios, 3 runs.

| Arm | Passed | Median s | Median prompt chars |
|---|---|---|---|
| preload (from above) | 36/39 | 8 | 22,589 |
| tuned | **36/39** | 8 | 13,680 |
| tuned-noread | 21/39 | 7 | 14,658 |

* **The prompt changes the tool choice.** `tuned` answers every long-document question, verbatim quote and chat turn (12/12) with `grep_chat_files`, in 3 s instead of 5 s, and the largest request is 40 % smaller than with preload. Without the prompt the same model scored 0/12 there.
* **The office hint is what makes Gemma notice an attachment.** Without it (`tuned-noread`, `tools-nohint`) Gemma often ignores the `<attached_files>` block and searches the knowledge bases instead (0/12 on the long document). Keep a hint; let it name the reading tools, not only read_*/edit_*.
* **Still weak:** the long summary (1/3; view_file returns 10,000 characters and Gemma stops after the first page despite `truncated`), one department count (2/3).
* **Office edits on the tuned model: 42/45** (Word 15/15, PowerPoint 15/15, Excel 12/15). All three misses are `xlsx-5-formelfehler`: Gemma computed the total with the code interpreter (the new «count with the code interpreter» line) and passed `formula` and `value` to edit_xlsx, which wrote the value. Scope the line to answers, and let edit_xlsx keep the formula when both are given.

### Own files tool, preload off, 2026-11-13

Arm `own`: preload off, Open WebUI's chat file tools off, files read only through the seeded `files_tool` (`list_files`, `read_file`, `grep_files` with RE2, paged `read_*`), `open-webui:v0.13.3` with our image. Same 13 scenarios, 3 runs.

| Arm | Passed | Median s | Median prompt chars |
|---|---|---|---|
| preload (with files_tool) | 36/39 | 8 | 23,222 |
| own | **37/39** | 6 | 13,456 |

Long-document Q&A, quotes and the 3-turn chat 12/12 via `grep_files` (3 s per answer); long summary 3/3 through paged `read_docx`. After the `read_xlsx` note («run execute_code on the file itself») and the prompt rule «count with tools», the three count scenarios went to 9/9 (department count via `grep_files`). Office edits (`office_compare`, 15 x 3): own 45/45, preload 45/45 (after the `edit_xlsx` formula fix and the gender-fair skill rule). Decision: the seeded chat models run preload off with the files tool (user, 2026-11-13).

## Open WebUI 0.13.4 (2026-11-20, reduced scope)

`open-webui:v0.13.4-kdkp-local` (image id `4425a8c0895c`, the rebuild of 2026-11-20 ~14:50; all runs below were made on it; a first pass of the mock smoke runs on `ff0e8a39b538` gave the same results). Scope (dossier `ai-model-evaluation-results/open-webui/upgrades/v0.13.4.md`, decision «reduced skills»): only the slices 0.13.4 touched, each against its 0.13.3 number, at least 3 runs: files tool eval, `disp-fact`, `office_compare --variants own-files`, citations e2e (single and multi-turn), compaction on a long chat, end of the tool loop on vLLM.

### Live results (Gemma 4 31B NVFP4, vLLM, 2026-11-20, image `4425a8c0895c`)

Direct to `vllm-gemma` (served id `gemma-4-31b`, non-thinking as in the earlier tables), real `vllm-embed`, Qwen3-Reranker-0.6B with its template for the citations runs; production-shaped stack (`BENCH_BYPASS=false`, pgvector, `ENABLE_KB_EXEC`).

| Slice | 0.13.3 | 0.13.4 |
|---|---|---|
| Files tool eval, arm `own`, 3 runs | 39/39 | **39/39** (median 7 s, 14.8k chars) |
| `disp-fact` (10 questions x 2 arms), 3 runs | 39/40 (2 runs) | **60/60** |
| `office_compare --variants own-files`, 3 runs | 44/45 | **45/45** (Word 15/15, PowerPoint 15/15, Excel 15/15; `docx-3` did not loop) |
| Citations `kb-chat`, 3 runs, 114 facts | 105/114 | **105/114** (3 wrong, 4 uncited, 2 missing) |
| Citations `kb-model`, 3 runs, 114 facts | 102/114 | **107/114** |
| Citations `subagent` (`--only m-`), 3 runs, 48 facts | 44/48 | **46/48** |
| Citations `kb-chat`, 3-turn chats, 1 run, 38 facts | 16/38 (v0.13.3-slim, no kdkp hooks) | 20/38 |
| Citations `kb-model`, 3-turn chats, 1 run, 38 facts | 34/38 (v0.13.3-slim) | **22/38**: regression, see below |
| Compaction `compact-facts`, 3 runs | none | **3/3**: 4 checkpoints each, the first fact in every summary 3/3 |
| Loop end `loop-within-limit`, 3 runs | none | 3/3 |
| Loop end `loop-limit-hit`, 3 runs | none | **0/3**: request fine, **answer empty**, see below |
| `discover` (6 scenarios), 3 runs | 18/18 (0.12.5) | 15/18; the loaded-skill checks pass, the misses are `ask_user` |
| `attached` (5 scenarios), 3 runs | 9/15 (0.12.5) | 8/15; same `ask_user` cause |

Single-turn citations, files tool, `disp-fact` and office edits are at or above the 0.13.3 numbers, so the 0.13.4 changes do not hurt them. Two findings need a decision.

**1. A later turn of a chat on a model with attached knowledge often skips the search (0.13.4 regression).** `kb-model` in 3-turn chats (the two earlier questions are other cases): 22/38 facts right against 34/38 on 0.13.3, and in 15 of 30 chats Gemma answered the last question without calling `query_knowledge_files` (0.13.3: 0 of 30). Cause: 0.13.3 added the `list_attached_knowledge` result after the question on every turn; 0.13.4 adds it only when it changed (`middleware.py` `manifests`), so on turn 2 and 3 the history holds earlier searches and no fresh reminder, and Gemma answers from the chat («keine Angabe in den Dokumenten») or from memory. Not the citation hook: with `DCC_ENABLE_RAG_CITATIONS=False` the same run gives 22/36 and 13 of 30 chats without a tool call; not noise, the 30 chats of each side differ by 15 versus 0. Request shapes of the last turn: `system, user, assistant:list_attached_knowledge, tool, assistant:query_knowledge_files, tool, assistant, user, assistant:query_knowledge_files, tool, assistant, user` (reminder once, at the top). A system-prompt rule on the model («Suche bei jeder neuen Sachfrage erneut mit query_knowledge_files, auch wenn frühere Antworten im Chat bereits Quellen enthalten. Beantworte Sachfragen nie allein aus dem bisherigen Gespräch.») lifts it to 27/38 and 9 of 30 chats without a search: better, not fixed. `kb-chat` (knowledge attached with `#`, classic retrieval) is poor in later turns on both versions (20/38 and 16/38), because the retrieval of the first turn is not repeated: a separate, older weakness. Proposal for the seeder or system prompt: the rule above in the default system prompt, and a decision whether a knowledge model should force a search per turn.

**2. At the tool-call limit Open WebUI sends a valid request now, but Gemma answers with nothing.** `loop-limit-hit`: the final-answer request has `tool_choice: none`, the tool list and status 200 (the 400 of 0.13.3 is gone: the gateway log shows 200 on all requests), the reply is saved as done without an error, **with empty text** (3 of 3). Cause: `final_answer_payload` appends the instruction «Tool use has stopped ...» as a system message, then `normalize_messages_for_model` (`middleware.py:242`, called right after at line 6270) merges all system messages into the first one, away from the tool results. Probed directly against vLLM with the same history: instruction merged into the top system message, tools plus `tool_choice: none`: empty content 5 of 5 (15 tokens, a tool call that the parser drops); the same instruction as the last system message or as a last user message: a proper German explanation 6 of 6. For us this matters when a chat hits `CHAT_RESPONSE_MAX_TOOL_CALL_ITERATIONS` (256 in values.yaml) or the repeated-failure stop: the user sees a finished, empty reply. Proposal for the image workstream: a hook on `final_answer_payload` / `normalize_messages_for_model` that keeps the final-answer instruction as the last message for this model. The scenario stays red until then and guards it.

**Skill list as a hidden tool result.** Gemma finds and loads the right skill from the list the hidden `list_available_skills` result carries: `discover-explicit` 3/3, `discover-right-of-several` 3/3 (it greps the skill files), `discover-implicit` loads the skill 8 of 8 runs (3 + 5), no skill tool call in the three «not needed» scenarios (9/9). The failures in `discover-implicit`, `attached-hausstil`, `picked-mention` and `skills-off-attached` (re-run with 5 more runs each: 0/5, 0/5, 1/5, 2/5) are all `ask_user` calls or an answer without the «MM:» title line that follow, the cause already found at 0.12.5 (these benchmark models do not offer `ask_user`; Gemma calls it anyway); the 0.12.5 table had the same scenarios at 0/3 to 1/3. No sign that the hidden result is read worse than the system prompt.

Run notes: `office_compare` needs `PYTHONPATH=.:image/site-packages:seeder` (`kdkp_office`). The citations stack needs a reranker next to it (`docker run -d --name ragcit-rerank --gpus '"device=1"' --network dr-eval -v ~/.cache/huggingface:/root/.cache/huggingface -e HF_HUB_OFFLINE=1 vllm/vllm-openai:v0.32.0 Qwen/Qwen3-Reranker-0.6B --served-model-name qwen3-reranker --runner pooling --gpu-memory-utilization 0.15 --max-model-len 4096 --chat-template /vllm-workspace/examples/pooling/score/template/qwen3_reranker.jinja --hf-overrides '{"architectures":["Qwen3ForSequenceClassification"],"classifier_from_token":["no","yes"],"is_original_qwen3_reranker":true}'`), `DCC_ENABLE_RAG_CITATIONS=True`, and a Playwright Chromium matching the `e2e` group's version. The 0.13.3 multi-turn baseline ran on `ghcr.io/open-webui/open-webui:v0.13.3-slim` (no kdkp hooks; the hook only labels sources, and the 0.13.4 run with the hook off matches the run with it on).

### What changed in the harness

* **`longchat.py`** (new, `tests/benchmarks/test_longchat_benchmark.py`): the two scenarios 0.13.4 added behaviour for and nothing else covered. `compact-facts`: 12 turns on a model without tools, a per-chat `compact_token_threshold` (request param, 1,600 tokens) so that the chat is compacted more than once; three facts at turns 1, 5 and 9, the last turn asks for all three. Pass: all three in the answer, at least two checkpoints (`contextSummary` on two saved messages), the last request holds fewer messages than the chat, no error. Info: the first fact is still in every summary (the model writes the summary, so this measures Gemma too). `loop-limit-hit`: `CHAT_RESPONSE_MAX_TOOL_CALL_ITERATIONS=3` (`BENCH_MAX_TOOL_ITER`), a 9-step checklist tool; pass: a text answer without error arrives, the request after the third tool result has `tool_choice: none`, the tool list and status 200. `loop-within-limit` (2 steps) is the control: the answer has the code, no final-answer request. Needs a separate stack for the loop group (the limit is an environment variable); `--start` sets it.
* **Gateway**: logs `tool_choice`, the upstream status and the message shape of every request; answers `stream: false` requests with JSON (Open WebUI's compaction summary is one); the mock refuses tool results without a tool list with HTTP 400, as vLLM does for the 0.13.3 request (`final_answer_payload` set `'tools': []` until 0.13.3).
* **Citations e2e**: `suite --earlier-turns N` asks the questions of the N cases before each case first, in the same chat (UI turns), and scores the last answer. 0.13.4 sends attached knowledge, skills list and memories only when they changed, so a later turn is the case that could lose citations.
* **Skills groups read 0.13.4's context** (see the next section): without this change 15 of the 31 scenarios of the five skill groups failed in the mock smoke run on the new image.

### The skill list and activated skills are hidden tool results (since 0.13.1; 0.13.4 sends them only when changed)

Since 0.13.1 (`utils/middleware.py` `list_available_skills` at v0.13.3 line 2608; 0.13.4: `manifests`, `hidden_tool_result`, `preload_skills`, lines 2163, 2622 to 2628 and 3006 to 3023; the skills groups were last run at 0.12.5, so the harness drift went unnoticed): with the model's skill tools on, the `<available_skills>` list is no longer appended to the system message. It is added after the last user message as a hidden tool call `list_available_skills` with its result, and only when the last such result in the history differs (same for `list_attached_knowledge` and `recall_memories`). A skill the request activates (`skill_ids`, a `$` mention) is no longer an `<skill id=...>` block in the system prompt either: Open WebUI calls `view_skill` for it itself (hidden, id `fc_` plus 24 hex characters) and the model sees the JSON result. The saved reply's `output` marks these items `hidden: true`. What this means for us:

* **The model sees the same text, in a different place** (a tool result before its own turn instead of the system prompt). It also stops repeating on later turns of a chat: the request of turn 2 holds the list once, not again. This is where the saving of «fewer repeated context lists» comes from, and what costs `kb-model` its later-turn searches (finding 1 above). Gemma reads the skill list as well from there as from the system prompt (see «Skill list as a hidden tool result»).
* **The benchmark read the wrong place**: the checks `listed`, `injected`, `no_skill_list`, `preview_truncated` and the mock scripts looked in the system prompt, and the trace counted the hidden calls as the model's own. `gateway.context_of` now treats the results of hidden calls as system text and keeps them out of `calls`; `office_edit.client.calls` skips `hidden` output items; `checks.skill_in_text` accepts both forms. Smoke run `ideal` on 0.13.4 before the change: discover 3/6, attached 2/5, long 2/6, authoring 3/4, toolsearch 6/10; after: 31/31 on those five groups. `tests/benchmarks/test_longchat_benchmark.py` covers `context_of` and `skill_in_text`.
* **Tool search and `execute_code` are unaffected**; the seeded `dokumente-*` skills are not attached to a prompt block any more, they come as a hidden `view_skill` result. The size table above counted the system prompt only; request sizes from 0.13.4 on include the hidden results (`messages_chars` always did).

### Smoke runs on the real image (mock model, 2026-11-20)

These prove the harness and the Open WebUI mechanics on `open-webui:v0.13.4-kdkp-local`; they say nothing about Gemma.

| Run | Result |
|---|---|
| `longchat --mode longchat-mock --group compaction` | `compact-facts` pass: 4 checkpoints, summaries 92, 166, 166, 221 characters, all three facts in the answer, the first fact in every summary, last request 8 messages for a 24-message chat |
| `longchat --mode longchat-mock --group loop` | both pass: `loop-limit-hit` made 3 tool calls, then one request with `tool_choice: none` and the tool list, a text answer, no failed request |
| the same on `ghcr.io/open-webui/open-webui:v0.13.3-slim` (`--minimal`) | `loop-limit-hit` **fails** (the final-answer request carries no tool list, the mock answers 400, the reply ends with the error and no text); `loop-within-limit` passes; `compact-facts` passes but with 10 checkpoints against 4 on 0.13.4 (steadier compaction) |
| `run --mode sloppy` | expected outcomes all met |
| `run --mode ideal` (full, build `ff0e8a39b538`) | 181/200: all groups pass except `clarify` 0/15 (needs a model that asks), `calc` 13/15 and the two designed `office` failures (70/72). Rerun of the skill, conv, analyse and xlsx groups on `4425a8c0895c`: 83/83 |

### Docling Markdown default in `files_tool` (2026-11-27)

`files_tool.read_file` and `grep_files` were changed to read Open WebUI's Docling-extracted Markdown (`file.data["content"]`) for original `.docx` and `.pptx` uploads by default, reserving `read_docx` and `read_pptx` for editing (`edit_docx`, `edit_pptx`) and keeping `.xlsx` on `read_xlsx`. Re-run on `open-webui:v0.13.4-kdkp-local` with Gemma 4 31B NVFP4 (`BENCH_BYPASS=false`, `BENCH_KB_EXEC=true`, `vllm-embed`):

| Slice | Before (0.13.4 baseline) | After (Docling Markdown default) | Notes |
|---|---|---|---|
| Files tool eval, arm `own`, 3 runs | 39/39 (median 7 s, 14.8k chars) | **39/39** (median 7 s, 15.2k chars) | Summaries and quotes now use `read_file` (0 errors, 100 % `[n]` cited) |
| `office_compare --variants own-files`, 2 runs | 45/45 (3 runs) | **30/30** (Word 10/10, PowerPoint 10/10, Excel 10/10) | Every edit still goes straight to `read_docx`/`read_pptx`/`read_xlsx` |
| `disp-fact` (10 questions x 2 arms), 2 runs | 60/60 (3 runs) | **39/40** (uploads 8/8, KB 31/32) | Single miss on `nokb-zweitkarte-on` (KB search without upload) |

## Generated files and the Pyodide prompt (2026-12-03)

Bug report: Bebbi Bot was asked for an Excel file of synthetic police data, wrote a CSV to `/mnt/uploads` in Pyodide and said it could be downloaded from the file browser. Without `ENABLE_PYODIDE_FILE_PERSISTENCE` that directory lives in the browser's memory only: nothing is attached to the reply, and the file is gone after a reload. The old Pyodide prompt said output files written there could be downloaded from the file browser. The fix (`fix/pyodide-file-downloads`) says the file system is browser-only and sends files through `create_xlsx` / `create_docx` / `create_pptx` / `create_pdf`, with the download path (Tabs > Dateien) only for formats without a tool; the model prompts and the office skill (`erzeugen.md` of `dokumente`, then `dokumente-erstellen`) say the same for synthetic data.

Gemma 4 31B NVFP4 (vLLM 0.32, dr-eval), image `v0.13.4` built from the branch, 3 runs, same benchmark code in both arms (`before` = origin/main prompts):

| | before | after |
|---|---|---|
| `files-synth-police` | 2/3 (one run: no tool call, «Die Datei steht Ihnen nun zum Download bereit») | 3/3 |
| `files-synth-measurements` | 3/3 | 3/3 |
| `files-synth-staff` | 3/3 | 3/3 |
| `files-synth-csv` | 0/3 (CSV in `/mnt/uploads`, twice a dead link to it) | 3/3 (always as `.xlsx`) |
| `an-cur-discover-*` (regression) | 9/9 | 9/9 |

The bug reproduces on the old prompt. After the change Gemma called `execute_code` then `create_xlsx` in all 12 runs and never pointed at `/mnt/uploads`. For CSV it chose `.xlsx` every time, so the Tabs > Dateien instruction was never exercised. 100 rows through `create_xlsx` arguments take about 130 s (both arms).

### attach_file (same day)

The routing above made Gemma copy the generated rows into `create_xlsx`: 5,115 output tokens for 100 rows, 93 s of the 126 s run at 55 tokens/s, and the model retypes what the code already produced. `attach_file(path)` instead fetches the file the code wrote from the user's interpreter (a second `execute:python` event call to the browser's Pyodide, or Jupyter), checks it (`kdkp_office/attach_check.py`: .xlsx, .docx, .pptx, .pdf, .csv, .txt, .md, .png, .jpg only; no macros, ActiveX, embedded objects, external links or connections, DDE, PDF JavaScript or launch actions; CSV formula cells made literal) and attaches it like the create tools. The stand-in now has matplotlib.

| | copied into `create_xlsx` | `attach_file` |
|---|---|---|
| `files-synth-*` (4 × 3 runs) | 12/12, police 126-141 s | 12/12, police 12-33 s, the others 6-17 s |
| `files-chart-png` | — | 3/3, 7-13 s |
| `an-cur-discover-*` | 9/9 | 9/9 (xlsx-to-xlsx now attaches the workbook the code saved; the check accepts either tool) |

Gemma called `execute_code` once and `attach_file` once in every `files` run and never `create_xlsx`.

## One office skill with sub-files (2026-12-03)

Question: can the two seeded office skills (`dokumente-erstellen`, `dokumente-bearbeiten`) become one multi-file skill (Open WebUI 0.12.0 and later: `data.files`, read with `read_skill_file` and `grep_skill_files`) without losing tasks, and what does it cost per request?

The benchmark skill `dokumente` (`fixtures.merged_office_skill()`) is built from the seeded skills, so it stays in step with them:

| Part | Content |
|---|---|
| `SKILL.md` (the body, `fixtures.MERGED_BODY`) | A router table (erzeugen, auswerten, bearbeiten: when, which tools, which file to read) and the three rules that always apply (edit an upload instead of creating a new file, `read_*` before `edit_*`, no links to the file) |
| `erzeugen.md` | The body of `dokumente-erstellen`, with the reference to `dokumente-bearbeiten` pointing to `bearbeiten.md` |
| `bearbeiten.md` | The body of `dokumente-bearbeiten` |

It is seeded inactive (`is_active: false`), so the other groups still see only the two seeded skills; `set_skill_active` turns it on for the merged variants and turns the two seeded skills off.

| Variant (`office` group, `o-` in `office_compare`) | Model | Skills active | Loading |
|---|---|---|---|
| `prod` | `bench-cur-discover` (production shape) | the two seeded skills | listed, the model loads with `view_skill` |
| `merged-discover` | `bench-cur-discover` | `dokumente` only | listed, the model loads `dokumente` and then reads one file |
| `merged-eager` | `bench-o-merged` (`dokumente` in `skillIds`) | `dokumente` only | the router is sent with every request, the model reads one file |
| `merged-lazy` | `bench-o-merged` | `dokumente` only | `ENABLE_SKILL_LAZY_LOADING=true`: listed as attached, loaded on demand |

Each variant gets the same twelve requests as the 0.12.4 comparison (create docx, pptx, xlsx, pdf, implicit; edit docx, edit docx with the skill picked by `$`; analyse xlsx; four requests that need no office tool). The info columns of the office table say whether the model loaded `dokumente` (`view_skill`) and read the file of the right way (`read_skill_file` with `erzeugen.md` or `bearbeiten.md`).

```bash
# twelve requests per variant, Gemma via the gateway
uv run python -m benchmarks.skills.run --start --mode proxy --runs 3 --only o-prod o-merged
# real edits and files: the office_edit suite per variant
uv run python -m benchmarks.skills.office_compare --runs 2 --variants cur-discover o-attached-lazy o-merged-discover o-merged-eager o-merged-lazy
```

How to read it: the merged skill is worth switching to when `merged-discover` or `merged-lazy` pass as many office tasks as `prod`, the «Skill file read (merged)» column shows the model reading the right file, and the no-office requests stay clean. The request size at start shows the saving (one listed skill instead of two). If the model loads `dokumente` but skips the file, the router table is too thin and the rules it needs belong in `SKILL.md`.

Smoke run (`--mode ideal`, mock model, `open-webui:v0.13.4-kdkp-bench`, 2026-12-03): 48/48 for `o-prod` and `o-merged`. Request size at start, office tasks: `prod` 48,644 characters, `merged-discover` 47,572, `merged-eager` 49,695, `merged-lazy` 47,268. The mock does not load skills, so the skill columns are 0 there; this proves the harness, not the model.

### Result (Gemma 4 31B NVFP4, `open-webui:v0.13.4-kdkp-bench`, 2026-12-03, 3 runs, compact `files_tool` 1.1.0)

| Variant | Office requests (36) | First try | `office_edit` (45) | Request at start, office task | No-office request |
|---|---|---|---|---|---|
| `prod` (two skills listed) | 30/36 | 15/21 | 45/45 (earlier today) | 39,045 | 37,786 |
| `merged-discover` | 30/36 | 15/21 | 45/45 | 37,973 | 37,434 |
| `merged-eager` | 30/36 | 15/21 | 45/45 | 40,096 | 39,862 |
| `merged-lazy` | 30/36 | 15/21 | 45/45 | 37,669 | 37,434 |

The same six chats fail in every variant: `create-implicit` and, this time, `create-pptx` (0/3 each): Gemma asks back with `ask_user` instead of writing the file (the `ask_user` noise described above; `create-pptx` passed 3/3 in the compact run earlier the same day).

Gemma loaded no office skill in any variant: «skill loaded by the model» 0/24 for `prod` and every merged variant, and `bearbeiten.md` was read 0/3 times even when the user picked `dokumente` with `$` (`edit-docx-picked`, the skill text is in the request). The tool descriptions carry the office tasks; the skills are not what makes them pass. So merging changes little: it is as good as the two skills and saves about 1,000 characters per request when listed or lazy, because one entry is listed instead of two; eager costs 1,100 more. Seeded anyway (2026-12-03): the merged skill is no worse, and models that use skills should profit from the router more than Gemma does. The seeder sends the folder `seeder/content/skills/dokumente/` as skill files (seeder/README.md, «Skill files») and deletes the two old skills (`removed.json`). The benchmark rebuilds the two from the sub-files for the `cur`, `lean` and `attached-*` variants (`fixtures.two_office_skills`), byte for byte as they were seeded.


## Compact office tool descriptions (2026-12-03, applied to `files_tool.py` 1.1.0)

The tool definitions are about 85 % of a request (40,259 of 47,517 characters for the first request of an office task on `bench-cur-discover`); the office tools of `files_tool` are 24,400 of them, the three `edit_*` tools alone 12,400. Moving their usage text into a skill lost quality (`lean-*` above: 23/45 and 16/45 on `office_edit`), and tool search costs a failed first call. So this variant keeps the text in the tool and shortens it.

The benchmark ran a temporary `compact_tool.py` that built the tool `compact_files` from `seeder/content/tools/files_tool.py` with only the docstrings replaced. After the result below the docstrings went into `files_tool.py` itself (version 1.1.0, code unchanged) and the variant was removed; `o-prod` and `cur-discover` now measure the compact text. Kept: when to use which tool, read first and pass the version, the edit object shapes with an example each, the rules Gemma needed (English formula names with commas, numbers as numbers, `column_types`, `new_document`, keep `[Bild/Objekt]`). Cut: repetition across the three edit tools, how the tools work inside (LibreOffice fonts), Markdown the model knows, «Cannot» items the tool refuses with its own message (spilling functions, workbooks with charts or macros, `.xlsm`), descriptions of what the result shows.

| Tool | Now | Compact |
|---|---|---|
| `edit_xlsx` | 4,262 | 2,301 |
| `edit_docx` | 3,581 | 2,332 |
| `edit_pptx` | 3,407 | 2,180 |
| `create_xlsx` | 2,231 | 1,512 |
| `create_pptx` | 1,702 | 1,207 |
| `create_docx` | 1,586 | 1,077 |
| `create_pdf` | 1,133 | 553 |
| read and render (5 tools) | 4,685 | 3,344 |
| `grep_files`, `read_file`, `list_files` | 2,656 | 2,196 |
| **all 15** | **25,243** | **16,702** |

(Characters per spec as Open WebUI 0.13.5 builds it, which strips the docstring indentation. 0.13.4 keeps it, 8 spaces per line, so there the saving is larger: tool definitions per request 40,259 → 30,660.)

| Variant | Model |
|---|---|
| `o-prod` / `cur-discover` | `bench-cur-discover`: `files_tool` as seeded, skills listed |
| `o-compact` / `compact-discover` | `bench-compact-discover`: `compact_files`, otherwise the same |

The seeded filter `office_edit_hint` adds a note naming the attached office file, but only when the tool with id `files_tool` is active. A variant with another tool id needs a global copy of that filter with its id; without it the compact variant called `list_files` before every edit (one request more), which had nothing to do with the docstrings (bisected: swapping the old docstrings back for the read tools or for `edit_docx` changed nothing).

### Result (Gemma 4 31B NVFP4, `open-webui:v0.13.4-kdkp-bench`, 2026-12-03, 3 runs)

vLLM ran next to another GPU service with `--gpu-memory-utilization=0.67 --max-model-len=36864` instead of 0.80 and 131,072; the requests here stay far below that.

| Suite | `prod` / `cur-discover` | `compact` / `compact-discover` |
|---|---|---|
| Twelve office requests (36 chats) | 33/36, first try 18/21 | 33/36, first try 18/21 |
| `office_edit` (Word, PowerPoint, Excel, 45 chats) | 45/45 | 45/45, and 45/45 again with the hint copy |
| Request at start of an office task | 48,644 | 38,789 (−20 %) |
| Request at start, no office need | 47,384 | 37,698 |

Both variants fail the same three chats: `create-implicit` 0/3, Gemma asks with `ask_user` instead of writing the file (known, see above). With the hint copy, `edit-docx`, `edit-docx-picked` and `analyse-xlsx` (9 chats) pass 9/9 with the same tool sequence as `prod` (`read_docx`, `edit_docx`).

Applied. If a later run misses something, the cause is probably a sentence that was cut: put that sentence back, not the whole old text (`git show` of the commit has the old docstrings).

## Open WebUI 0.13.5 (2026-12-04, skills slice)

Image `open-webui:v0.13.5-kdkp-local`. Live runs: Gemma 4 31B NVFP4 direct from `vllm-gemma`, non-thinking unless stated, real `vllm-embed` and Qwen3-Reranker-0.6B for the citations. The citation and sub-agent rows were made on the final image (`16ffab97`, de839f1, with the background sub-agent hooks); the first image (`d106c47b`) gave a different sub-agent result (answers without any source) and was discarded. Loop, compaction, skills and think rows ran on the first image; they do not touch citations or sub-agents.

| Slice | 0.13.4 | 0.13.5 |
|---|---|---|
| Citations `kb-model`, 3 runs, 114 facts | 106/114 | 104/114 (3 wrong, 3 uncited, 4 missing; first image 106/114) |
| Citations `kb-chat`, 3 runs, 114 facts | 105/114 | 105/114 |
| `kb-model`, 3-turn chats, 38 facts | 34/38 (hook), 22/38 (no hook) | 33/38; 2 of 30 chats without `query_knowledge_files` |
| `kb-chat`, 3-turn chats, 38 facts | 16-20/38 | 23/38 (first image 26/38) |
| Citations `subagent`, 3 runs, 48 facts | 46/48 | **1/48**: 45 uncited, 2 missing |
| `loop-limit-hit`, 3 runs | 0/3 (empty reply) | **3/3**; `loop-within-limit` 3/3 |
| `compact-facts`, 3 runs | 3/3, 4 checkpoints | 3/3, 4 checkpoints, first fact in every summary |
| `discover` / `attached` / `long` / `authoring` / `toolsearch`, 3 runs | 15/18, 8/15, -, -, - | 15/18, 8/15, 18/18, 12/12, 28/30 |
| Sub-agent group (`longchat --group subagents`), 3 runs | - | 9/9 |
| `think-followup`, 5 runs, provider none / `vllm` | - | 5/5 / 5/5 |
| Mock `ideal` (first image) | 181/200 | 217/236 (only the designed failures: `clarify` 15, `calc` 2, `office` gated 2); `sloppy` all expected outcomes; `compact-facts`, `loop`, `subagents`, `think` pass |

### What changed in the harness

* **`longchat.py` `loop-limit-hit`**: 0.13.5 ends the final-answer request with the stop instruction as a **user** message after the tool results, so the gateway's `tool_results` (results after the last user message) is 0 there. The check looked for `tool_results`, so the mock run failed although the request was right. `is_final_answer_request` reads the message shape instead.
* **`longchat.py` groups `subagents` and `think`** (`bench-sub`, `bench-think`, tool `bench_lookup`): `sub-asked` (three sites, delegation requested), `sub-single` (no delegation), `sub-implicit` (five sites, no mention of sub-agents). `settle()` waits for the background completions. `think-followup` is a 3-turn thinking chat; `--provider vllm` sets the connection's provider type. `settle()` also waits for the sub-agent chats to finish. The mock counts the report blocks of a merged completion message.
* **`tests/e2e/rag_citations/e2e.py`** (not this workstream's file, patch for the image workstream to merge): numbers are conversation-wide since 0.13.5 and a message saves them as `citation_ids`; the scorer assumed the n-th unique source of the message. Before the fix the 3-turn chats scored 0/38 (every `[6]` pointed past the message's five sources); after, 33/38. `chat_message` merges the sources of all replies on the branch, `numbered_sources` indexes by `citation_ids`. `wait_for_answer` also had to follow background delegation: the lead's first reply ("I wait") is `done` long before the answer.
* `stack/docker-compose.yml`: image default, `SUBAGENTS_BACKGROUND_ENABLED` replaced by `SUBAGENTS_MAX_ASYNC=20`; `stack.seed` honours a preset `CONTENT_ROOT` (the seeder still posts to the removed evaluations config at this base; the seeder workstream deletes `evaluations.json`).

### Findings

**1. Citations hold except in sub-agent answers.** Single-turn and 3-turn `kb-model` are at the 0.13.4 level with the `knowledge_reminder` hook on; conversation-wide numbering works (a source keeps its number, the harness just has to read `citation_ids`). `kb-chat` 3-turn is better than at 0.13.4 (23/38 against 20/38), still the weakest case (knowledge attached with `#` is retrieved once).

**2. Sub-agent answers lose their inline `[n]`.** `delegate_task` is always a background task in a saved chat (only an unsaved chat is foreground, `utils/subagents.py` `delegate`: `background = is_saved_chat_id(...)`). The lead replies "I wait", the sub-agent's report arrives as a user message `[ASYNC SUBAGENT COMPLETE - ...]` with its own `[label]` markers, and the lead writes the answer in a new reply. On the final image the sources are attached to the parent message (the badge list is there, 5 to 10 sources, labels right), but Gemma writes «Quelle: `SG_162.200.md`, § 24» under each block instead of `[n]`: 45 of 48 facts uncited, 1 right. The retrieval is fine (47/48 facts present). The first image attached no sources at all (0 sources, same uncited answers). Proposal for the image workstream: carry the sub-agent's markers as the parent's numbers into the completion message (as `delegate` did for the foreground path) and put the citation rule (`SUBAGENT_CITATION_NOTE`) there; or a system-prompt line in `subagents.json`.

**3. Sub-agents with Gemma are sensible.** Asked for three parallel lookups it makes three `delegate_task` calls (3/3 runs), then answers once the reports are in; for one lookup it calls the tool itself (no delegation, 3/3); with five sites and no mention of sub-agents it looks them up itself with one reply (0 delegations in 3 runs). `send_message` was never called in the 9 group runs (not checked in the citation chats). Sub-agents do see `send_message` in their tool list (and `search_users`, because the benchmark models copy a base that has no `users: false` yet).

**4. Completions that arrive together are merged into one message.** `process_pending_internal_messages` (`utils/subagents.py`, v0.13.5 lines 330 to 384) joins the pending reports of one parent into ONE user message (`combined_content`; `meta.delegation_ids` and `subagent_chat_ids` list all of them). A lead that delegated three sites can therefore get two or three reports in a single message, and the model has to read every `[ASYNC SUBAGENT COMPLETE` block in it. Gemma did (9 of 9 runs of the group, all codes in the answer). My first reading, that a completion is lost, was wrong: the mock counted messages instead of blocks. The mock now counts blocks and the sub-agents run unstaggered; a chat with 2 delegations and 1 completion message in the citation runs is the same merge.

**5. `loop-limit-hit` is fixed upstream** (3/3, answer a proper German explanation, `tool_choice: none`, tool list kept, 200). #34750 can be closed on our side; the `FINAL_ANSWER` instruction is now the last message.

**6. vLLM provider type: no gain demonstrated, leave it unset.** `"provider": "vllm"` on the `OPENAI_API_CONFIGS` entry of the connection (entry 0 in the deployment `values.yaml`, which serves both `bebbi-bot` and `bebbi-bot-thinking`, so it cannot be limited to the thinking model) makes Open WebUI send each earlier assistant message's reasoning back as `reasoning` (request 3 of the thinking chat carried 2 reasoning blocks; without the provider 0). The 3-turn thinking scenario (tool call, tool call, answer from the chat with a digit sum) scored 5/5 with and without it, so it shows no effect. Cost in tokens was not measured. Set it only if a 3-turn `kb-model` run on the thinking model (`--earlier-turns 2` with the thinking model) shows a gain.

**7. Compaction and long chats** work on the new storage: `compact-facts` 3/3 with 4 checkpoints, request of the last turn 8 messages for a 24-message chat. The chat API still returns `chat.history.messages` (`GET /api/v1/chats/{id}`), so no client in this directory needed a change for the `chat_message` migration.
