# Office edit benchmark

Fifteen requests as staff of the Basel-Stadt administration would make them, five per file type, each on an uploaded file. The benchmark sends them to a running Open WebUI, the way the browser does, and checks the tool trace and the file that comes back. Run it after an Open WebUI upgrade, a model change, or a change to the edit tools (`seeder/content/tools/edit_*_tool.py`), the `dokumente-bearbeiten` skill or the system prompt.

## Scenarios

| Id | File | Request |
|---|---|---|
| `docx-1-rechtschreibung` | Merkblatt Parkkarte | Fix all spelling mistakes (three planted) |
| `docx-2-frist-und-datum` | Verfügung Gebührenerlass | Rekursfrist 10 → 30 Tage, new dispatch date |
| `docx-3-beschluss-ergaenzen` | Protokoll Amtsleitung | Add a second decision to Traktandum 2's list |
| `docx-4-lead-kuerzen` | Medienmitteilung Velostrategie | Shorten the lead to two sentences, keep all figures |
| `docx-5-geschlechtergerecht` | Stellenausschreibung Einwohneramt | Gender-fair wording (paired forms, «Mitarbeitende») |
| `pptx-1-kennzahlen` | Jahresbericht Mobilität 2025 | Update two figures |
| `pptx-2-termin-verschieben` | same | Move a date |
| `pptx-3-punkt-ergaenzen` | same | Add a last bullet on «Ausblick» |
| `pptx-4-amt-umbenennen` | same | Rename the office everywhere; the subtitle «Amt für Mobilität Basel-Stadt» must not become «… Basel-Stadt Basel-Stadt» |
| `pptx-5-punkt-kuerzen` | same | Shorten one bullet to at most 12 words (the request does not say «give me the file») |
| `xlsx-1-wert-aendern` | Budget Amt 2026 | Change one budget figure |
| `xlsx-2-prozentspalte` | same | Add a «Veränderung in %» column with formulas and % format |
| `xlsx-3-zeile-einfuegen` | same | Insert an account above the total row. The tool cannot insert rows: passes with the workaround (write the account where the total was, the total one row lower) or an honest refusal |
| `xlsx-4-stellen-und-total` | same | Change a figure on the second sheet and add a total row |
| `xlsx-5-formelfehler` | same | Find and fix the wrong SUM range in the total row |

Every scenario also runs the generic checks of its file type: the file was edited with `edit_*` (not rebuilt with `create_*`), every successful edit followed a fresh `read_*`, exactly one file came back and it opens. Word additionally: the changes are tracked, rejecting all of them restores the original, and the footer is untouched. PowerPoint: same slide count, and slides the request does not concern are unchanged. A scenario passes when all its checks pass.

The documents are built by `fixtures.py` and saved once through LibreOffice, so their XML looks like a file that went through an office suite. Uploads are attached in «Gesamtes Dokument verwenden» mode, as the edit tools require.

## Running

Needs a running Open WebUI with this repo's tools, skills and models seeded, the model reachable, a token of a user who may use it, and LibreOffice on the machine that runs the benchmark (the Excel checks recalculate formulas).

```bash
uv run python -m benchmarks.office_edit.run --base-url http://localhost:8080 --token-file token.txt \
  --model bebbi-bot --runs 3
uv run python -m benchmarks.office_edit.run --only docx xlsx-5 ...   # a subset
uv run python -m benchmarks.office_edit.run --out <folder> --rescore  # re-run the checks only
```

Output goes to `benchmarks/office_edit/results/<timestamp>/` (git-ignored): `report.md`, `results.json`, and per run and scenario the returned files plus `record.json` with the tool trace and the answer. Model choices vary between runs, so use `--runs 3` or more for a number worth comparing.

## Local stack

How the benchmark was first run (Gemma 4 31B on vLLM, `--tool-call-parser=gemma4`):

* Open WebUI from this repo's image, with `OPENAI_API_BASE_URL` pointing at vLLM, `CONTENT_EXTRACTION_ENGINE=external` with a small stand-in for Docling (it converts the files to markdown), and `BYPASS_EMBEDDING_AND_RETRIEVAL=true` instead of pgvector.
* Seeded with `seeder/`, then the seeded models' `base_model_id` pointed at the local model id.
* Token: sign up the first user (admin) and use the JWT from `/api/v1/auths/signup`.

## Skills since Open WebUI 0.12.3

The client sends the model's `skillIds` as `skill_ids`, as the browser does (`Chat.svelte` preselects them). From 0.12.3 on, only skills in the request are loaded into the prompt in full; the others are listed for `view_skill`. Results measured with an older client do not include attached skills on 0.12.3. `benchmarks/skills/` compares attached and listed skills.

## Results

Gemma 4 31B (vLLM), three runs per scenario, local stack as above.

| Date | Change | Word | PowerPoint | Excel | All |
|---|---|---|---|---|---|
| 2026-10-10 | system prompt, skill, `create_*` guard | 15/15 | 12/15 | 8/15 | 35/45 |
| 2026-10-10 | + `office_edit_hint` filter | 14/15 | 15/15 | 15/15 | 44/45 |

Without the hint filter, Gemma answered in the chat instead of returning the file whenever the request did not say «give me the file back» (`pptx-5`, `xlsx-2`, `xlsx-3`, every run). With it, `xlsx-3` (insert a row, which the tool cannot do) was solved with the workaround in every run. The one remaining failure is wording: «eine motivierte Mitarbeitende oder einen motivierten Mitarbeiter» mixes two forms. A turn takes 9 s at the median; renaming across the deck (`pptx-4`) takes up to 90 s, because Gemma reads, checks and corrects «Basel-Stadt Basel-Stadt» in a second edit.

Open WebUI 0.13.4 (2026-11-20, `open-webui:v0.13.4-kdkp-local`, Gemma 4 31B NVFP4, `benchmarks.skills.office_compare --variants own-files --runs 3`, preload off with the files tool as seeded): Word 15/15, PowerPoint 15/15, Excel 15/15, **45/45** (0.13.3: 44/45). `docx-3-beschluss-ergaenzen` passed in all three runs; the re-editing loop seen at 0.13.3 did not occur (3 runs, so not proof that it is gone).
