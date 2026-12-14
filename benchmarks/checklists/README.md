# Checklist benchmark

Measures how well Bebbi Bot checks a dossier against the «Leitfaden § 8-Prüfung» with the skills `checkliste-pruefen` (method) and `checkliste-paragraf-8-pruefung` (items), see [docs/checklists.md](../../docs/checklists.md).

## Fixtures

Five fictional dossiers in `fixtures/`, each two Word files and one presentation, built from the markdown and DeckCraft command files in `src/` with WordCraft and DeckCraft ([fixtures/SPEC.md](fixtures/SPEC.md) has the rules and the commands). Each was modelled on a real Grosser Rat Geschäft (structure, tone, plausible amounts), with every name, amount, date and number invented. Every file starts with «Fiktives Testdokument – Benchmark Checkliste § 8».

| Fixture | Dossier | Sections | Planted gaps |
|---|---|---|---|
| `digitale-baubewilligung` | Ausgabenbericht, HERMES-Projektinitialisierungsauftrag, RR presentation | A | none (control: every item met) |
| `zahlungsverkehr` | Ratschlag, HERMES-Projektinitialisierungsauftrag, Steuerungsausschuss deck | A | 7c savings only qualitative; 7p deck says CHF 210'000 Betriebskosten, Word files 180'000; 8 no Benchmarking |
| `turnhalle` | Ratschlag, Beilage Kostenvoranschlag (eBKP-H), BRK presentation | A | 3 Schulgesetz without paragraph; 5 Projektierungskredit without date or number; 7p eBKP-H lines add up to 18.35 Mio, total says 18.6 Mio, no Folgekosten; 9 Beschluss without Dienststelle or Konto |
| `liegenschaft` | Ratschlag (purchase into the Finanzvermögen), external valuation report, FKom presentation | A, B | 10 no Mitbericht or staff statement; 13 Bruttoschulden not mentioned; 14 deviations price/valuations (14.8 / 13.2 / 13.9 Mio) never stated, internal value only on a slide |
| `tagesbetreuung` | Ratschlag with a Gesetzesänderung, Vernehmlassungsbericht, BKK presentation | A, C | 4 neu/gebunden not stated; 15 «kantonale Aufgabe» without reason although Riehen/Bettingen raised it; 16 JSD only redaktionell/gesetzestechnisch |

`reference.json` per fixture is the answer key: for each scored item (1–10 with 7a–7d and 7p for plausibility, 12a–16) the expected status, the statuses a careful reviewer could defend, and where the evidence sits; and the planted gaps with their location and fix.

## Running

```bash
# stack of benchmarks/skills (Open WebUI seeded from this repo + gateway, ENABLE_SUBAGENTS=true)
uv run python -m benchmarks.checklists.run --start --base-model bebbi-bot-thinking --runs 2
uv run python -m benchmarks.checklists.run --no-seed --base-model bebbi-bot --only turnhalle
uv run python -m benchmarks.checklists.run --out <folder> --rescore # re-score saved answers
uv run python -m benchmarks.skills.stack down                       # tear down
```

One chat per fixture and run, as the admin (the § 8 skill is seeded `shared: false`). The three files are uploaded and the message is the `/checkliste-pruefen` prompt filled in with «Checkliste aus den Skills» and «Leitfaden § 8-Prüfung». `--base-model` picks the seeded model (`bebbi-bot` or `bebbi-bot-thinking`, cloned with `ask_user` off because a headless run cannot answer it). Passing no `--env-file` talks directly to `http://vllm-gemma:8000/v1`, so `bebbi-bot` (`enable_thinking: false`) and `bebbi-bot-thinking` (`enable_thinking: true`) each control thinking mode cleanly.

### Variants: entry prompt or a workspace model with attached skills, eager or lazy

`--variants` (default `prompt`) runs the same fixtures in more than one setup; each variant other than `prompt` writes to its own sub-folder of `--out`, and the report gets a «By variant» table.

| Variant | Model | Message | `ENABLE_SKILL_LAZY_LOADING` |
|---|---|---|---|
| `prompt` | `bench-checklist` (clone of `--base-model`) | the `/checkliste-pruefen` prompt; the model loads both skills itself | off |
| `attached-eager` | `bench-checklist-attached`: the same plus `skillIds` [method, § 8], as the optional «model per checklist» in [docs/checklists.md](../../docs/checklists.md) | a short request naming the checklist | off: both skills sent in full with every request |
| `attached-lazy` | `bench-checklist-attached` | the same | on: the attached skills are listed and loaded on demand |

Per chat `record.json` holds `variant` and `usage`: number of requests, size of the first request and of all requests (characters, from the gateway log), and whether the method skill was in the first request. The question is whether lazy loading keeps the scores of `attached-eager` with smaller requests, which decides whether a checklist model can carry its skills without the 4k-token cost per message.

```bash
uv run python -m benchmarks.checklists.run --start --base-model bebbi-bot-thinking --runs 2 --variants prompt attached-eager attached-lazy
```

## Scoring

`score.py` reads the markdown tables in the answer: the first cell is the item number, the first cell after it naming a status is the status. An item rated only as a whole (`7`) stands for its sub-items.

- **Items right**: the status is one the reference accepts. Unrated items count as wrong.
- **Planted gaps found**: the gap's item is rated anything but `erfüllt`.
- **False alarms**: items only `erfüllt` is defensible for, rated `teilweise` or `fehlt`.

The score does not judge the findings' text (whether the bot names the right location or wording). Read `answer.md` per run for that.

Output in `results/<name>/` (git-ignored): `report.md`, `results.json`, per run and fixture `answer.md` and `record.json` (tool trace, message).

Known limit: an item rated as one row with its sub-items in the finding (`| 7 | … | teilweise | 7a: … 7c: nicht beziffert |`) passes the row's status to every sub-item, which can show as a false alarm.

## Results

Gemma 4 31B NVFP4 (local vLLM, served id `gemma-think`), Open WebUI `v0.13.4-kdkp-local`, 2026-11-25. 13 planted gaps over five fixtures; v1 ran once per fixture, the others twice. All runs scored on the current answer keys (`--rescore`).

| Method skill version | Planted gaps found | False alarms | Seconds per chat |
|---|---|---|---|
| v1: as first written | 7/13 (54 %) | 3 | 130–270 |
| v2: read every file, criterion part by part, «zu beurteilen» only when nothing is missing | 14/26 (54 %) | 0 | 140–220 |
| v3: + every finding lists each part of the criterion with ✓/✗ | 16/26 (62 %) | 4 | 150–230 |
| v4: + the main agent coordinates, sub-agents check packages of items in parallel (`delegate_task`), a review sub-agent | 16/26 (62 %) | 0 | 95–260 |
| v5: + review and re-check as own numbered steps and tasks; the runner answers when the model asks first | **19/26 (73 %)** | **0** | 190–320 |

What the versions changed:

- **Reading every file** (v2) let it see the Beilagen and slides; before, it often read only the main document.
- **✓/✗ per part** (v3) made it catch missing parts (Beschluss without Dienststelle, JSD only redaktionell) but also raised false alarms when it checked alone.
- **Sub-agents** (v4, v5) kept the ✓/✗ strictness without false alarms: each sub-agent reads all files for two to four items. The turnhalle sum mismatch (eBKP-H lines 18.35 vs total 18.6 Mio) is found by the «Zahlenabgleich» package.
- **The review sub-agent is never started.** In all 20 chats of v4 and v5 the model creates the «Review der Befunde» task, then reads the files itself and writes the table. The skill text alone does not make Gemma run a step after the parallel packages.

Still missed in v5: liegenschaft 10 (no Mitbericht, rated erfüllt once), turnhalle 5 (a Projektierungskredit without date in an otherwise dated list), zahlungsverkehr 7p (210'000 on a slide vs 180'000 in the Word files), tagesbetreuung 15 (a «kantonale Aufgabe» with a consequence read as a reason).

### GLM-5.3-Flash (OpenRouter), skill v5

`z-ai/glm-5.3-flash` through OpenRouter (`RA_LLM_BASE_URL=https://openrouter.ai/api/v1`, `--endpoint-model z-ai/glm-5.3-flash`), same stack and skill v5, 2 runs per fixture, 2026-11-25: **22/26 planted gaps found (85 %), no false alarm**, 43–470 s per chat (one outlier, 1,400 s).

- It never delegates: every chat checks all items itself, reads every file and calls `execute_code` one to five times. The sub-agent steps of the skill are ignored, as the review step is by Gemma.
- Missed: tagesbetreuung 16 twice (JSD «redaktionell und gesetzestechnisch» taken as both Hinsichten) and 15 once; liegenschaft 10 once.
- One chat (liegenschaft, run 2) chose the output on its own, tried to put the findings as comments into the Ratschlag with `edit_docx` (11 failed calls, wrong arguments) and ended with prose and no table, so its items score 0.
- In zahlungsverkehr run 1 it applied section B (Finanzvermögen) to an IT investment in the Verwaltungsvermögen.

### Baseline: Claude Haiku 5.5 and Sonnet 5.5 (OpenRouter), skill v5

Same stack and skill, 2 runs per fixture, 2026-11-25. All rows scored on the audited answer keys below.

| Model | Planted gaps found | Unplanned flaws flagged | False alarms | Seconds per chat | Sub-agents |
|---|---|---|---|---|---|
| Gemma 4 31B (local) | 19/26 (73 %) | 0/10 | 0 | 190–320 | packages, never the review |
| GLM-5.3-Flash | 22/26 (85 %) | 0/10 | 0 | 43–470 | never |
| Claude Haiku 5.5 | 24/26 (92 %) | 4/10 | 9 | 85–233 | never |
| Claude Sonnet 5.5 | 23/23 (100 %) in 9 chats | 9/9 | 7 | 58–107 | never |

One Sonnet chat (zahlungsverkehr, run 2) failed on an OpenRouter credit limit (HTTP 402, `in_flight_budget_exhausted`) and is left out of its gap and flaw counts.

**Answer-key audit.** The Claude models flagged 19 items the keys rated erfüllt. A separate reviewer checked each against the source text and the item's criterion: 1 real flaw (liegenschaft 7b: the risk table leaves out the write-down to the Verkehrswert, CHF 13.2 Mio. against Anlagekosten of 15.0 Mio.), 4 debatable (liegenschaft 9: the Beschluss words the Anlagekosten differently from the text and cites the Ratschlag with the wrong date; digitale-baubewilligung 7p: depreciation without an amount; tagesbetreuung 7p: the wage indexation is not in the Finanzplan; zahlungsverkehr 5: «Verabschiedung» vs «Kenntnisnahme» of the PIA), 10 wrong (the criterion was met, or a planted gap filed under the wrong item), 4 parse artifacts (a whole-item row whose finding marks the sub-items ✓). The 5 real and debatable ones are now `incidental_gaps` in `reference.json`: their items accept erfüllt and teilweise and are counted apart from the planted gaps. The parser now reads ✓/✗ for sub-items inside a whole-item row.

So the strong models are better at finding gaps, including ones nobody planted (Sonnet flagged all of them), and they are also stricter than the criteria: their remaining false alarms are mostly over-reading (a reserve that does not cover every worst case, a plan that is named but not attached) or a planted gap reported under a neighbouring item.

No model used the sub-agent steps except Gemma. For Gemma they were what made the ✓/✗ check strict without false alarms; the strong models are strict without them.

Answer-key correction after v5: tagesbetreuung item 8 was planted as a gap (one canton, no figures), but the criterion only asks that a comparison exists. It now accepts erfüllt and is no longer counted as a gap.

### Real sub-agents, Docling Markdown and `execute_code` (Gemma 4 31B, 2026-11-27)

Tracing `run4` and `run5` revealed that `ENABLE_SUBAGENTS` was unset in `benchmarks/skills/stack/docker-compose.yml` (default `False` in Open WebUI), so **every `delegate_task` call in v4 and v5 had failed with `Error: Tool "delegate_task" not found.`** (0/46 succeeded in `run5`). That is why GLM/Haiku/Sonnet never called `delegate_task` and why Gemma fell back to reading the files itself and never started the review step.

With `ENABLE_SUBAGENTS=True` enabled in the benchmark stack (matching production) and talking directly to `http://vllm-gemma:8000/v1` so `bebbi-bot` (thinking off) and `bebbi-bot-thinking` (thinking on) are controlled cleanly:

| Experiment (Gemma 4 31B NVFP4) | Items right | Planted gaps found | False alarms | Not rated | Seconds per chat | Sub-agents |
|---|---|---|---|---|---|---|
| v5 baseline (`run5`, `ENABLE_SUBAGENTS` off, 10 chats) | 80 % | 19/26 (73 %) | 0 | 33 | 190–320 | failed (`not found`) |
| Exp 1: v5 + real sub-agents (`bebbi-bot-thinking`, 5 chats) | 83 % | 9/13 (69 % scored; 12/13 found) | 1 | 11 | 608–801 | packages + review + re-checks |
| Exp 2: v6 skills (`bebbi-bot`, thinking off, 5 chats) | 65 % | 10/13 (77 %) | 5 | 28 | 226–355 | packages + review + re-checks |
| Exp 3: v6 skills (`bebbi-bot-thinking`, 5 chats) | 81 % | **13/13 (100 %)** | 8 | 11 | 595–778 | packages + review + re-checks |
| Exp 4 (discarded): bespoke `check_figures` parser (`bebbi-bot-thinking`, 10 chats) | 95 % | 25/26 (96 %) | 8 | 0 | 394–752 | packages + review + re-checks |
| **Exp 5 (fast)**: Docling Markdown + `execute_code` (`bebbi-bot`, thinking off, 5 chats) | 78 % (91 % appl.) | 10/13 (77 %; 3/3 figure gaps) | 2 | 14 | **196–295** | packages + Zahlenabgleich + review + re-checks |
| **Exp 5 (thinking)**: Docling Markdown + `execute_code` (`bebbi-bot-thinking`, 5 chats) | **97 %** (102/105) | **12/13 (92 %)** | **0** | **0** | 562–714 | packages + Zahlenabgleich + review + re-checks |

What moved the numbers:

- **Real sub-agents (`ENABLE_SUBAGENTS=True`)**: Gemma ran all three waves (parallel packages, review sub-agent, and targeted re-checks) in every chat. In Exp 1 it already found 12/13 planted gaps; 3 were missed only by scoring/schema artifacts (`7p` unnumbered in the skill, `nicht erfüllt` parsed as `erfüllt` in `score.py`).
- **Skill fixes (v6)**: numbering `7e. Plausibilität und Folgekosten`, separating Verwaltungsvermögen from Finanzvermögen in Section B, clarifying item 14 precedence (missing from main doc → `teilweise`), requiring per-entry checks on item 5 and real justifications on item 15, switching location citations from bare `[n]` to `Abschnitt / Zeile n` and `Folie n` (preventing `rag_citations.py` from stripping paragraph numbers and triggering spurious re-checks), and dropping redundant `grep_files` calls inside sub-agents.
- **Docling Markdown (`read_file`) + `execute_code` instead of a bespoke figure parser (Exp 5)**: Exp 4 tested a custom heuristic parser (`check_figures`), which was discarded as over-specialized to the test fixtures. Instead, `files_tool.read_file` and `grep_files` now read Open WebUI's Docling-extracted Markdown by default for `.docx` and `.pptx` uploads (preserving real 2D Markdown tables and headings), reserving `read_docx`/`read_pptx` for editing. A dedicated «Zahlenabgleich» sub-agent checks table totals and cross-file amounts using `execute_code`. Combined with narrow anti-bleed review rules (challenge only `erfüllt`/`zu beurteilen`, no multi-item cascading of `7e` mismatches, no invented attachment requirements, no Mitbericht required for offices marked «nicht betroffen»), `bebbi-bot-thinking` reached **97 % items right (102/105), 12/13 (92 %) planted gaps, 0 false alarms, and 0 unrated items** (three perfect 21/21 fixtures: `digitale-baubewilligung`, `turnhalle`, `zahlungsverkehr`; only miss: `tagesbetreuung` item 16). Even `bebbi-bot` (thinking off) caught all three planted figure gaps (`turnhalle 7p`, `zahlungsverkehr 7p`, `liegenschaft 14`) with only 2 false alarms in 196–295 s.
- **Caveat on thinking mode**: one `tagesbetreuung` chat during Exp 4 on `bebbi-bot-thinking` hit an 18-minute generation loop on vLLM before restarting the container and re-running cleanly (the `repetition_detection` window of 1–2 tokens in `default_thinking.json` does not catch multi-sentence thinking loops).

### Entry prompt or attached skills, lazy (Gemma 4 31B, 2026-12-03)

`bebbi-bot-thinking` on `gemma-4-31b` (vLLM), Open WebUI `v0.13.4-kdkp-bench`, skills v6 as in Exp 5, five fixtures, two runs each. `attached-eager` was not run.

| Variant | Items right | Planted gaps found | False alarms | Not rated | Requests per chat | Input per chat (chars) | Median s |
|---|---|---|---|---|---|---|---|
| `prompt` | 195/210 (93 %) | **26/26** | 6 | 7 | 23 | 1'605'230 | 572 |
| `attached-lazy` | 166/210 (79 %) | 20/26 (77 %) | 0 | 38 | 6 | 362'053 | 96 |

Lazy loading is not a cheaper way to the same result. With both skills attached and only listed, Gemma loaded the § 8 checklist but the method skill (`checkliste-pruefen`) in 1 of 10 chats. Without the method it checked the items alone in 6 requests instead of starting sub-agents, and finished in about 100 seconds instead of 570. It stopped early in 4 chats (7 to 19 items not rated) and missed turnhalle 9 and tagesbetreuung 16 in both runs. The one chat that loaded the method (liegenschaft run 1) scored 21/21 in 567 s, like `prompt`.

The entry prompt `/checkliste-pruefen` loads both skills by name and stays the route for checklists. A model per checklist would need the method in its system prompt or attached with lazy loading off (`attached-eager`, about 4k tokens per message).
