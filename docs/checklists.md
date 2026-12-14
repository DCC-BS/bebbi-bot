# Checking documents against a checklist

A user uploads a draft (Ratschlag, Bericht, Antrag) and wants it checked against a checklist such as the «Leitfaden § 8-Prüfung» before handing it in. Bebbi Bot walks the checklist item by item, looks for evidence in the uploads and in an attached knowledge base, asks the user for what is missing, and returns the filled checklist plus a list of gaps to close in the draft.

The workflow is two kinds of skill on top of the chat models' existing tools:

| Piece | File | Role |
|---|---|---|
| Method skill | `seeder/content/skills/checkliste-pruefen.md` | How to check: sources and their roles, status values, task list, follow-up questions, output formats. Same for every checklist. |
| Checklist skill | `seeder/content/skills/checkliste-<name>.md`, name starting with `Checkliste:` | What to check: the items, when a section applies, when an item counts as met, search terms. One file per checklist. |
| Entry prompt | `seeder/content/prompts/checkliste-pruefen.md` (`/checkliste-pruefen`) | Lets the user pick a checklist and starts the method skill. Optional: asking in plain words works too, since the skills are listed to the model. |

Tools used (all already on the seeded chat models):

| Step | Tool |
|---|---|
| Load method and checklist | `view_skill` (builtin `skills`) |
| Evidence in the draft (Docling Markdown) | `list_files`, `grep_files`, `read_file` (`files_tool`), `read_xlsx` for spreadsheets |
| Table sums and cross-file figure reconciliation | `execute_code` (Python in the sandbox, including `python-docx`, `python-pptx`, `openpyxl`, `pandas`) |
| Requirements (limits, form rules, definitions) | `query_knowledge_files`, `search_knowledge_files` (builtin `knowledge`); the checklist skill names its knowledge base (§ 8: «Finanzverwaltung») |
| Progress across turns | `create_tasks`, `update_task` (builtin `tasks`): one task per item, ticked when its status is settled |
| Questions to the user | `ask_user` (builtin `user_input`) |
| Checking packages of items, figure reconciliation, review, re-checks | `delegate_task` (builtin `subagents`): the main agent coordinates, sub-agents read the files |
| Output | `create_docx` (report), `read_docx` + `edit_docx` (fill the checklist form, uploaded or from the knowledge base, or Word comments in the draft) |

## The method

The key rule: **the checklist checks the documents, not the user's knowledge.** An answer the user gives in chat fills the checklist, but the item stays a gap ("add to the draft") until the draft says it. That is what turns the chat into a list of things to fix before handing in.

Each item gets one status: *erfüllt* (only with a location: file and section, line or slide), *teilweise*, *fehlt*, *nicht anwendbar* (with the reason), or *zu beurteilen* for judgements that belong to the responsible office ("neu oder gebunden", "marktkonform"): the bot quotes the draft's reasoning and does not decide.

Flow: pick checklist → list uploads and knowledge base → settle which sections apply (via `grep_files` or one `ask_user`, without loading all files into the coordinator) → one task per item, plus «Review» and «Beanstandungen nachprüfen» → sub-agents check packages of two to four items in parallel, plus a dedicated «Zahlenabgleich» sub-agent that verifies table totals and cross-file figures with `execute_code` → an adversarial review sub-agent challenges only the items rated *erfüllt* or *zu beurteilen* → new sub-agents re-check what it disputes → status table (including explicit rows or lines for non-applicable sections) → up to three questions per turn → output.

The main agent only coordinates, so its context holds the table, not the full documents. Every sub-agent gets the section «Prüfregeln» of the method skill word for word: read every file once with `read_file` (Docling Markdown with real 2D tables, avoiding redundant `grep_files` calls that inflate citation blocks), cite locations as `Dateiname, Abschnitt / Zeile n` or `Folie n` (never bare `[n]`, which collides with citation badges), take the criterion apart and mark each part ✓ or ✗, and verify sums and cross-file amounts with `execute_code`. Without `delegate_task` the main agent checks every item itself by the same rules.

Outputs, chosen by the user:

1. **Prüfbericht** (`create_docx`, default): table Nr. | Prüfpunkt | Status | Befund und Fundstelle, then «Vor der Abgabe zu erledigen» with every gap, where it belongs in the draft and a suggested wording.
2. **Filled checklist**: the form comes from the knowledge base or an upload (.docx or .doc). `read_docx` shows each empty answer cell as `(leeres Feld)`; `edit_docx` rewrites that paragraph with status and finding, as a tracked change. A form without answer cells gets a paragraph inserted after each question.
3. **Comments in the draft**: when the draft is a .docx, `edit_docx` with `"action": "comment"` at each place to fix.

## The knowledge base and the form

A checklist skill can name a knowledge base as its standard. The § 8 skill names «Finanzverwaltung» (owned by the client; laws, guidelines and the blank form `ChecklisteParagraph8Pruefung.docx`; the skill searches for that name). Skills cannot carry ids (they differ per stage) or files (a skill is Markdown only), so the skill names it and the model finds it:

* **Model with the knowledge base attached** (the client's Fachmodell): Open WebUI gives the model `list_knowledge`, `search_knowledge_files`, `query_knowledge_files` and `view_knowledge_file` over the attached knowledge only. Sub-agents run on the same model and get the same tools.
* **No knowledge attached** (Bebbi Bot): the model gets `search_knowledge_bases` and searches every knowledge base the user can read; the skill tells it to find «Finanzverwaltung» and pass its id in `knowledge_ids`.
* **Another knowledge base attached with `#`**: only that one is searchable; the skill tells the model to ask for the Fachmodell or to attach «Finanzverwaltung».

The office tools (`read_docx`, `edit_docx`, `render_docx`, also `read_file` and the other formats) take a file id as `file_name` when no chat file matches (`chat_files.file_by_id`); the model gets it from `search_knowledge_files`. Reading needs the user's read access (`load_file` → `has_access_to_file`, which counts knowledge base grants). The filled form is this chat's edited copy (keyed by the source id), so the template in the knowledge base never changes. A new form version only needs to replace the file in the knowledge base.

## Adding a checklist

Copy `checkliste-paragraf-8-pruefung.md` and keep its shape:

```markdown
---
name: Checkliste: <Titel>            # the "Checkliste:" prefix is how the method skill finds it
description: <wofür, für welche Vorhaben>. Wird mit dem Skill «Unterlagen anhand einer Checkliste prüfen» abgearbeitet.
---
## Anwendbarkeit
| Abschnitt | Punkte | Gilt für |

## A. <Abschnitt>
**1. <Frage wörtlich aus der Checkliste>**
- Erfüllt, wenn: <prüfbares Kriterium>
- Massstab: <was in der Wissenssammlung nachzuschlagen ist>   (optional)
- Rückfrage: <was die Person typischerweise weiss, die Vorlage aber nicht sagt>   (optional)
- Suchen: <Begriffe, Synonyme, Abschnittstitel>
```

- Keep the questions word for word, so the filled checklist matches the original form.
- "Erfüllt, wenn" is what makes results consistent between runs; without it the model judges by feel. The criteria in the § 8 checklist are derived from the wording of the form and should be reviewed by the office that owns the checklist.
- Items with sub-questions get one line per sub-question (7a–7e); the method rates each and the item only counts as met when all are.
- Put the rules themselves (spending limits, form rules) in a knowledge base, not in the skill: they change, and the bot should cite them.
- `shared: false` in the frontmatter keeps a checklist admin-only (see [seeder/README.md](../seeder/README.md#sharing)). The § 8 checklist has it until the Finanzverwaltung has reviewed it; the method skill and the prompt are public.
- Once a checklist is shared, it can get its own option in the `select` of `prompts/checkliste-pruefen.md`; «Checkliste aus den Skills» lets the model offer the «Checkliste:» skills the user can see.

Without git: knowledge admins (`AP_PD-StatA_OpenWebUi-KnowledgeAdmin`, see [seeder/README.md](../seeder/README.md#group-permissions-knowledge-admins)) can create the same Markdown as a skill in Workspace → Skills. It is private to them until they share it with users or groups; sharing with every user is not possible, so a canton-wide checklist still goes through git. Other users have no skill rights; they can carry a checklist in a shared prompt instead.

## A model per checklist (optional, set up in the UI)

For a department that runs one checklist often, a workspace model saves the setup per chat: Workspace → Models → new model on Bebbi Bot's base model, system prompt copied from Bebbi Bot plus one line ("Prüfe Unterlagen nach dem Skill «Unterlagen anhand einer Checkliste prüfen» mit der Checkliste «…»"), the knowledge base with the guidelines attached, and both skills in `skillIds`. Attached skills are sent in full with every message (see [seeder/README.md](../seeder/README.md#skills-attached-to-seeded-models)), about 4k tokens for these two, which is fine for a dedicated model but not for the general bots. It is not seeded from git because knowledge base ids differ per stage.

## Limits

- `.doc` files: `read_docx`/`edit_docx` convert them to .docx with LibreOffice, so the filled checklist comes back as a .docx (see [office-documents.md](office-documents.md)).
- `edit_docx` fills empty answer cells and adds paragraphs, but cannot tick checkboxes, fill legacy form fields or add table rows.
- Without a knowledge base the bot checks only whether something is in the draft, not whether it meets the rules, and says so.
- State lives in the chat (task list and messages). A long session can push early findings out of the context window; the report is the durable result.
- Measured on five fictional dossiers in [benchmarks/checklists](../benchmarks/checklists/README.md): with real sub-agents enabled (`ENABLE_SUBAGENTS=True`), Docling Markdown reading (`read_file`), `execute_code` in the «Zahlenabgleich» sub-agent and the refined skills, Gemma 4 31B on `bebbi-bot-thinking` reaches **97 %** of items right (102/105), **12 of 13 planted gaps (92 %)**, **0 false alarms** and **0 unrated items** (562–714 s per chat). On `bebbi-bot` (thinking off), it finds **10 of 13 planted gaps (77 %)** including all three figure/reconciliation gaps, with **2 false alarms** in 196–295 s per chat. For thorough checklist audits, recommend `bebbi-bot-thinking`.

## Possible next step: a checklist state tool

If the benchmark shows the model losing items over long chats, move the state out of the conversation: a tool `checklist_state` (in `files_tool` or its own) that stores per chat a JSON record per item (status, finding, location, open question), returns the current table on demand, and renders the report and the filled .docx deterministically from that record. The checklist skill format above would then also be parsed by code, which is why it keeps a fixed shape.
