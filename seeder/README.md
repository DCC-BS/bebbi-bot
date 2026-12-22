# Declarative Open WebUI workspace resources

Drop a file under `content/` and it lands in Open WebUI once the seeder image is
rebuilt and deployed (see [Release](#release)). `seed.py` (code in `kdkp_seeder/seeding.py`) and `content/` are baked
into the `open-webui-seeder` image, which runs as a single PostSync Job
(`openweb-ui-seeder`) on every ArgoCD sync and pushes the resources in through
Open WebUI's REST API. Every push is create-or-update and idempotent, and it
activates the resource where the API supports that. Open WebUI keeps these in its
database and has no filesystem loader, so this Job is how we keep them under
version control.

Files with any other extension are skipped.

| Subdir (`content/`)        | Ext   | Format                                  | API                  | id          |
|---------------|-------|-----------------------------------------|----------------------|-------------|
| `functions/`  | `.py` | Python + `"""` frontmatter docstring    | `/api/v1/functions`  | filename    |
| `tools/`      | `.py` | Python + `"""` frontmatter docstring    | `/api/v1/tools`      | filename    |
| `skills/`     | `.md` (+ folder) | `---` YAML frontmatter, body = content; [skill files](#skill-files) in `skills/<stem>/` | `/api/v1/skills`     | filename    |
| `prompts/`    | `.md` | `---` YAML frontmatter, body = content  | `/api/v1/prompts`    | `command`   |
| `models/`     | `.json` | Exported model object (or list)       | `/api/v1/models`     | `id`        |
| `tool-servers/` | `.json` | Tool server connection (or list)    | `/api/v1/configs/tool_servers` | `info.id` |
| `configs/`    | `.json` | Partial admin config (object)           | `/api/v1/configs/<ns>` | filename    |
| `removed.json` | | Resources to delete ([Note on deletions](#note-on-deletions)) | per type | `type` + `id` |

`id` from filename = the filename stem, lowercased and sanitised:

- `skills`, `prompts` → `[a-z0-9-]`, e.g. `checkliste_pruefen.md` → `checkliste-pruefen`.
- `functions`, `tools` → `[a-z0-9_]`, and a leading digit or empty result gets a
  `_` prefix. Open WebUI requires these two to be valid Python identifiers
  (`routers/tools.py`, `routers/functions.py`: `if not
  form_data.id.isidentifier()` → HTTP 400), so hyphens are not possible there.
  Models reference them by that id in `meta.toolIds`.

## Skill files

A skill can carry more files than its instructions: the model reads them with `read_skill_file` or
searches them with `grep_skill_files` when the instructions point there. Put them in a folder named
like the skill file, without `.md`:

```
skills/dokumente.md          → SKILL.md (frontmatter and body as above)
skills/dokumente/erzeugen.md → erzeugen.md
skills/dokumente/bearbeiten.md
```

Every file below the folder is sent with its relative path; names starting with `.` are skipped.
UTF-8 text goes as text, anything else base64-encoded. A `SKILL.md` inside the folder is refused,
since the skill file is SKILL.md. On sync the seeder compares the files (sizes first, then the content)
and, when they differ, writes the whole set with the skill's `version_id`, so a file removed from the
folder is removed from the skill too. Without a folder the skill has only SKILL.md; a file added through the UI
is removed on the next sync.

## Frontmatter

**Python (`functions`, `tools`).** The whole file is the resource `content`, and
the seeder reads the metadata from the leading docstring.

```python
"""
title: Example Filter
description: Short description shown in the admin UI.
version: 0.1.0
global: true               # functions only; see below. Omit for opt-in filters.
valves: {"some_setting": 42}   # admin settings, one line of JSON.
"""
# ... plugin code ...
```

`global: true` makes a filter run on every chat instead of only on the models
that name it in `meta.filterIds` (an action: `meta.actionIds`). It applies to
`functions/` alone, and the accepted spellings are `true`, `yes` and `1`.
`global: false` (`false`, `no`, `0`) turns the flag off, which takes back an
earlier `global: true`; without the line the seeder leaves the flag alone.

Setting it takes a detour. `is_global` is not a field on `FunctionForm`
(`models/functions.py`), and the only write path is
`POST /api/v1/functions/id/<id>/toggle/global`, which *flips* the flag rather
than setting it. So `ensure_global` reads the live value first and only flips one
that differs from the declaration, which keeps a re-sync idempotent. Unlike `is_active` (create-time only),
this is re-asserted on every sync, the same way the public read grant is: the
declaration in git wins, so toggling Global in the admin UI does not stick.
Delete the file and the resource instead.

`valves:` declares the plugin's admin settings (the gear icon under Admin →
Functions, or Workspace → Tools). Valves are not part of `FunctionForm` or `ToolForm`, so they go
through `/api/v1/{functions,tools}/id/<id>/valves/update`, and the seeder reads the live valves,
overlays the declared keys and writes back only when the result differs — the same
read-overlay-write rule as `configs/`. A valve an admin set in the UI that the file
does not declare survives; a declared one is owned by the file and is restored on
the next sync.

Two constraints. It has to be **one line** of JSON: `parse()` reads frontmatter as
flat `key: value` lines, splitting on the first colon only, so a value may contain
colons but not newlines. And the value must be a JSON object — malformed JSON or a
non-object fails that one file with a `ValueError` instead of quietly shipping the
plugin's defaults.

Secrets stay out of git: a value that is exactly `"${NAME}"` is replaced by the
environment variable `NAME` of the seeder Job. If it is unset or empty the key is
dropped, so the live valve stays as it is. Example: the Deep Research pipe and its
Word action (`functions/bebbi_deep_research*.py`) declare
`"SERVICE_TOKEN": "${DR_SERVICE_TOKEN}"`; the Job gets `DR_SERVICE_TOKEN` from the
`dr-service-token` key of `openweb-ui-credentials` (the private deployment repository).

`requires_env: NAME[, NAME]` skips the file while one of the named variables of the
seeder Job is unset or empty (log line `functions skipped <id> (NAME not set)`). A
model JSON takes the same key as a list (`"requires_env": ["NAME"]`); it is not sent
to Open WebUI. Use it for plugins and models that need a service of their own: the
Deep Research pipe, its Word action and the "Deep Research" model declare
`DR_SERVICE_TOKEN`, so they appear only on a stage whose deployment sets the token,
never as a model without a service behind it. Skipping does not delete what an
earlier run seeded.

Declaring a valve here is the only way to keep it in git. The plugin's `Valves`
defaults apply only while no valve row exists in the database: `apply_filter_valves`
(`utils/filter.py`) does `Valves(**(valves if valves else {}))`, so once anyone saves
that filter's settings in the admin UI the row wins and editing the default in the
source file stops changing anything. Same trap as `MODEL_ORDER_LIST` below.

**Markdown (`skills`, `prompts`).** `content` is the body *after* the frontmatter.

```markdown
---
name: Summarize
command: /summarize        # prompts only; defaults to /<filename> if omitted
description: One-line summary   # skills (top-level field); optional for prompts
---
The actual skill/prompt text goes here.
```

## Version history

Since 0.12 models, tools, functions and skills keep a version history (`model_history`,
`tool_history`, `function_history`, `skill_history`; prompts had one before). A write that
changes nothing adds no row on the server side (`models/models.py: _write_model`,
`models/skills.py: update_skill_by_id` compare snapshots; the access endpoints add no version), but the seeder must not rely on that:
it skips the write when the file and the live object agree, so an unchanged ArgoCD sync writes
nothing and the history holds one row per real change. For models the comparison ignores
null-valued keys, because the server answers every optional `meta` field (`knowledge`,
`background_image_url`, ...) as null while the files omit them; before that was handled every
sync rewrote every model (and bumped `updated_at`).

## Skills attached to seeded models

Skills in `skills/` are stored as `skill.content` plus `skill.data` (`{"files": [...]}`, JSON in
the database, supporting files base64 inline). Nothing about them is in S3, so the janitor's S3
sweep cannot touch them (`utils/skill_files.py` has no storage access).

Since 0.12.3 a skill attached to a model (`meta.skillIds`) is sent with its full instructions on
every message in the browser, where it used to be listed by name only (`utils/middleware.py`:
the chat pre-selects the model's skills, selected skills are "activated"). Ours are 7.6k and 3.8k
characters, about 3k tokens per message.

The four bots therefore attach no skill (`skillIds: []`) and keep the skills builtin tool on
(`builtinTools.skills: true`): the model sees a list of every skill the user may read and loads
one with `view_skill`, `read_skill_file` or `grep_skill_files` when it needs it. Measured with
Gemma 4 31B (`benchmarks/skills`, 3 runs): attached, listed only and switch-off-but-attached all
scored 9/9 on the analyse scenarios and 45/45 on `benchmarks/office_edit`; Gemma never opened
the office skills (then `dokumente-erstellen` and `dokumente-bearbeiten`) when they were only listed, because the tool descriptions and the system
prompt carry the same rules. Listed only costs 36.8k characters per turn against 46.9k with both
skills attached. The hidden base models set `builtinTools.skills: false`. A skill a user picks
from the input menu still applies in full.

## Sharing

Everything seeded here is meant for the whole tenant, so the seeder writes the
public read grant `{"principal_type": "user", "principal_id": "*", "permission":
"read"}` (every logged-in user) onto `tools`, `skills`, `prompts` and `models`, on
create *and* whenever a sync finds it missing.

**Where grants are written.** Since 0.12.4 saving a model, prompt, tool or skill no longer applies the
`access_grants` of its form (changelog «Sharing changed only in Access»; `models/models.py`,
`models/prompts.py`, `models/tools.py`, `models/skills.py` dropped the `replace_access_grants` /
`set_access_grants` calls of the update path). Only the create form still applies them (probed on 0.12.3
and 0.12.4: create applies, update ignores on 0.12.4 and applies on 0.12.3). So the seeder

- sends the grants in the create body (and reads the object back after a create; if a version did
  not apply them, it repairs them the same way),
- sends no `access_grants` in update bodies (0.12.3 keeps the grants when the key is missing),
- writes grants only through the dedicated endpoints, which exist in 0.12.3 and 0.12.4 and *replace*
  the whole list: `POST /api/v1/models/model/access/update` (`{"id", "name"?, "access_grants"}`),
  `POST /api/v1/{tools,skills}/id/{id}/access/update` and `POST /api/v1/prompts/id/{row id}/access/update`
  (`{"access_grants"}`; the prompt's row id, not its command),
- calls them only when the live grants lack the public read grant (models: when they differ from the
  file), with the live grants plus the public one so extras survive. An unchanged sync writes nothing,
  so no history row and no `updated_at` bump (the models' access endpoint bumps `updated_at`).

A lost grant is repaired without a content update: `needs_update` compares content, name and description only.
Log line: `<type> sharing set <id>`. The endpoints refuse a grant the key's user may not give
(`validate_access_grants`, 403 in 0.12.4); the seeder's admin key may give `user:*` read.

This is not cosmetic. Open WebUI 0.11 has no implicit "public" resource. Without a
matching grant, `utils/tools.py` drops the tool from the chat for everyone except
its owner (`AccessGrants.has_access(...)` → `continue`), and the only trace is an
`Access denied to tool <id> for user <id>` line in the log. The seeder creates
resources under the admin API key, so an unshared resource works for that admin
and for nobody else.

- **Additive.** Extra grants added in the UI (write access for a group, say)
  survive a sync. `ensure_public` only guarantees nobody lacks read access.
- **Un-sharing in the UI does not stick.** The next sync puts the public grant
  back, and it does so even when the content is unchanged. Delete the file (and
  the resource) instead, or drop the type from `SHARED_APIS` in `kdkp_seeder/seeding.py`.
- **`shared: false`** in a tool, skill or prompt file's frontmatter keeps it
  admin-only: it is created without grants and the sync adds none. Use it for
  content that is not ready for everyone. It does not remove a grant already on
  the server; to share it later, drop the line and the next sync adds the public grant.
- **`functions/` are exempt.** `FunctionForm` has no grants field. Functions are
  global admin plugins, reachable through `is_active` (the seeder activates them
  on create) plus either the model's `meta.filterIds` or `global: true` in the
  file's frontmatter.
- **Tool servers are exempt** too, see below. Those are external connections with
  their own credentials and third-party ToS, so publishing one is a per-server
  decision made in the file.
- `principal_type: "anyone"` (the *unauthenticated* wildcard) is never written.

## Tool servers (MCP / OpenAPI)

External tool servers (Admin → Settings → External Tools) are not per-resource
endpoints. The whole list is one admin config key, and a POST replaces it. So the
seeder reads the live list, overlays the files here, and writes back only when
something changed. Files match on `info.id`, and `info` and `config` merge key by
key so server-managed fields like `info.oauth_client_info` survive. Connections an
admin added in the UI stay; a declared one gets overwritten, since the seeder owns
those.

```json
{
  "type": "mcp",                       // or "openapi"
  "url": "https://mcp.example.ch",
  "path": "openapi.json",
  "spec_type": "url",
  "auth_type": "bearer",               // "none" | "bearer" | "session" | "system_oauth" | oauth_2.1
  "key": "none",
  "info": { "id": "example", "name": "Example", "description": "..." },
  "config": {
    "enable": true,
    "access_grants": [
      { "principal_type": "user", "principal_id": "*", "permission": "read" }
    ]
  }
}
```

- Secrets stay out of git here too: `"${NAME}"` as `key` or as a value in `headers`
  comes from the seeder Job's environment, and `"requires_env": ["NAME"]` skips the
  server while `NAME` is unset (log line `tool-servers skipped <id> (NAME not set)`).
  Example: `datenkatalog.json` sends `dataspot-access-key: ${DATENKATALOG_MCP_ACCESS_KEY}`;
  the Job gets it from the Key Vault secret `openweb-ui-mcp-datenkatalog`
  (the private deployment repository). The value ends up in Open WebUI's tool server config,
  where admins can read it.
- `url` takes the same `"${NAME}"` form, for a server whose address differs per stage (our own apps,
  e.g. `bs-translator.json`). Give it `requires_env` too, or the seeder stops with an error when `NAME` is unset.
- `auth_type: "system_oauth"` sends the signed-in user's own login token (Entra) to the server; the server then acts as that user (`textmate.json`). It needs no `key`, and works only for users who signed in through Entra.
- `info.id` is required and must be stable. Models reference it as `server:<id>`
  in `meta.toolIds`.
- `config.access_grants` controls visibility, and omitted or empty means
  admin-only. The `principal_id: "*"` grant above is Open WebUI's "public" (all
  users).
- `config.enable: false` keeps the connection configured but off.
- The seeder fills a missing `path`, `auth_type`, `key` or `config.enable` with
  `""`, `"none"`, `""` and `true`. Open WebUI requires those keys to be present.

## Admin config (`configs/`)

Settings that live in Admin → Settings rather than as workspace resources. One file
per Open WebUI config namespace; the filename is the namespace, with `-` and `_`
treated the same (`terminal-servers.json` → `/api/v1/configs/terminal_servers`).

```json
{
  "SOME_UPSTREAM_CONFIG_KEY": "the value you want to own"
}
```

Declare only the keys you want to own. These endpoints take the whole config form
on POST and require every field without a default, so the seeder reads the live
form, overlays the declared keys, and writes back only when the result differs.
Everything you don't declare survives, including changes an admin made in the UI,
and an unchanged deploy is a no-op.

Two things to know:

- **A declared key is owned by the seeder.** Editing it in the admin UI works until
  the next sync, which overwrites it. Change the file instead.
- **No secrets here.** These files are plaintext in git and in the image, so do
  not declare keys like
  `CODE_INTERPRETER_JUPYTER_AUTH_TOKEN`.

An unknown namespace fails that one file with `no such config namespace: <ns>` and
leaves the rest of the sync alone. Config keys are Open WebUI's own and can change
name between versions. `GET /api/v1/configs/<ns>` shows the current shape.

A few namespaces don't live under `/api/v1/configs/<ns>`, or read and write on
different paths. `CONFIG_ENDPOINTS` in `kdkp_seeder/seeding.py` lists those as a `(GET, POST)`
pair; add an entry there when Open WebUI puts a settings group somewhere else.
Currently: `tasks` → `/api/v1/tasks/config` + `/api/v1/tasks/config/update`,
`chats` → `/api/v1/chats/config`, `permissions` → `/api/v1/users/default/permissions`,
`admin` → `/api/v1/auths/admin/config`,
`embedding` → `/api/v1/retrieval/embedding` + `/api/v1/retrieval/embedding/update`.

Currently declared: `models.json`, `tasks.json`, `chats.json`, `permissions.json`,
`admin.json`, `audio.json` and `embedding.json`.

`audio.json` pins `realtime.ENABLED` to false (`audio.realtime.enabled`, realtime voice
calls to OpenAI). `AUDIO_REALTIME_ENABLED=False` in the k8s app only seeds a fresh
database (`ENABLE_PERSISTENT_CONFIG=True`), so an admin could switch it on in the UI and the
env var would not switch it back. `/api/v1/audio/config` takes the nested form
`{"tts": ..., "stt": ..., "realtime": ...}` and `GET` returns the same shape, so the usual
read-overlay-write keeps our STT engine, model and Whisper URL; only `realtime.ENABLED` differs.

`embedding.json` pins `RAG_EMBEDDING_CONCURRENT_REQUESTS` to 2: Open WebUI sends all embedding
batches of a file at once by default, which queues ingestion in front of users' question embeddings
(see `benchmarks/embedding_queue/`). The env var of the same name only seeds a fresh database, and existing
databases hold 0. The POST rebuilds the embedding function only in the pod that answers it, so the other
pods pick the value up when they restart.

`admin.json` cannot declare `ENABLE_MFA`, `MFA_ALLOW_OAUTH_BYPASS` or
`MFA_ALLOW_TRUSTED_HEADER_BYPASS`. Since 0.12 the admin config form carries them, and the
endpoint answers 403 "A human administrator session is required to change MFA settings" when a
write body names one, which an API key never satisfies. `CONFIG_WRITE_EXCLUDE` in `kdkp_seeder/seeding.py`
leaves them out of the echoed body, and declaring one is an error.

`chats.json` also pins `ENABLE_TOOL_SEARCH` off. Tool search (`search_tools` and `call_tool`,
0.12.0) is an instance-wide setting, not a model switch, so this is where it is forbidden.

`admin.json` sets `JWT_EXPIRES_IN` to `12h` (upstream default `4w`). Entra group memberships reach
Open WebUI only at an OAuth login (`update_user_groups`), so a shorter browser session picks up group
changes within a working day; Entra SSO signs the user back in without a password prompt. The env var
of the same name only seeds a fresh database. Tokens issued before the change keep their old expiry.

`admin.json` turns the rating off: no thumbs up/down under answers (`ENABLE_MESSAGE_RATING`).
The Admin → Evaluations page stays visible to admins but collects nothing new. Until 0.13.4 an
`evaluations.json` also pinned `ENABLE_EVALUATION_ARENA_MODELS` off; 0.13.5 replaced the arena by router
models (admin-only, `POST /api/v1/configs/router_models`, stored as `router.models`) and removed
`/api/v1/evaluations/config`, so the file is gone. Router models are not seeded and the janitor leaves
them alone: only admins can create them (`routers/configs.py` `get_admin_user`), and their model row
has no `base_model_id`, which the model policy skips like every base model.

`models.json` pins the model picker order. `MODEL_ORDER_LIST` is also set in
the k8s app's `values.yaml`, but the env var alone is not enough: with
`ENABLE_PERSISTENT_CONFIG=True`, `Config.get` returns the database row whenever one
exists and falls back to the env-derived default only when it does not
(`models/config.py`). Once anyone saves Admin → Settings → Models, the row wins and
the env var stops mattering. Declaring the key here makes the seeder POST it on
every sync, so the order in git is the order users see.

Watch the type. `DEFAULT_MODELS` and `DEFAULT_PINNED_MODELS` are plain
comma-separated strings, but `MODEL_ORDER_LIST` goes through `json.loads`
(`config.py`), so the env var has to be a JSON array. A comma-separated string
there raises `JSONDecodeError`, gets swallowed into `[]`, and silently disables
ordering. The only trace is one `Error loading MODEL_ORDER_LIST` line at startup.

There used to be a `code-execution.json` here setting
`CODE_INTERPRETER_PROMPT_TEMPLATE`. Do not add it back. `utils/middleware.py` reads
that key in exactly one place, inside the `function_calling == "legacy"` branch;
the native branch skips the XML prompt and injects `execute_code` as a builtin tool
plus Open WebUI's own `CODE_INTERPRETER_PYODIDE_PROMPT`, which already covers
`/mnt/uploads`, filesystem persistence and the "no `pip install`" rule.

Every model in `content/models/` sets `params.function_calling: "native"`, and the
fallback when nothing is set is also native (`main.py`: request params, then model
params, then `"native"`). A user can still force legacy per chat through the
Controls button beside the model selector (0.13.0 moved it there) → Advanced Params → Function Calling,
since `USER_PERMISSIONS_CHAT_CONTROLS` defaults to True. That mode is degraded here anyway: no builtin tools at all, and
tool calls routed through the 4B task model. Losing one prompt override on top of
that changes nothing worth keeping the file for.

The content that mattered, the Pyodide library list and the rules for reading an
uploaded spreadsheet or PDF, now lives in `erzeugen.md` of the `dokumente` skill. The seeded models
list it (skills builtin tool on, no `skillIds`), so the model loads it when it needs it; see
"Skills attached to seeded models".

`tasks.json` overrides the title, follow-up and tag generation prompt templates
with German ones. Open WebUI's defaults say *"use the chat's primary language;
default to English if multilingual"* inside an otherwise all-English instruction
block (`config.py`: `DEFAULT_TITLE_GENERATION_PROMPT_TEMPLATE` and friends). The
task model here is a 4B (`TASK_MODEL=Qwen/Qwen3.5-4B`), too small to hold that
instruction. Chat titles came out English, and follow-up questions code-switched
into Chinese mid-sentence. The replacements are written *in* German, the strongest
language anchor a small model has, and they pin Swiss spelling and ban non-Latin
scripts. Keep the `{{MESSAGES:END:n}}` placeholders and the raw-JSON
output contract intact when editing: Open WebUI substitutes the former and parses
the latter.

It also declares `QUERY_GENERATION_PROMPT_TEMPLATE`, kept verbatim from upstream's
English default. The only change is the truncation filter below. Re-check it
against `config.py` on an Open WebUI upgrade.

### Hidden controls (`ui/visibility.json`)

Open WebUI 0.12.4 can hide single controls from users (Admin → Settings → Interface → Visible
controls, `UI_VISIBILITY`); admins still see all of them. `ui/visibility.json` maps control ids
(`src/lib/utils/ui-visibility.ts`, copied to `tests/data/ui_visibility_controls.txt`) to `false`.
The seeder overlays it on the live map (`GET /api/v1/configs/namespace/ui`, `POST
/api/v1/configs/interface/visibility`), so controls an admin hid in the UI stay hidden, and skips it
with a note on an Open WebUI without the endpoint. 0.12.5 added six chat controls
(`chat.selected_tools`, `_skills`, `_filters`, `_web_search`, `_image_generation`, `_code_interpreter`);
all but `_image_generation` stay visible; 0.13.0 added the model-editor control `model_editor.tools.tools` (hidden, like the other denied categories); 0.13.4 added `model_editor.capabilities.video_generation`, `model_editor.defaults.video_generation`, `model_editor.tools.video_generation`, `model_editor.tools.visualizations` and `chat.selected_video_generation`, all hidden, and `model_editor.tools.chats` is hidden since the janitor denies `chats`; 0.13.5 added `model_editor.tools.users` (hidden, `users` is denied) (a test fails when a denied setting's editor control is not hidden). The overlay never touches ids the file does not name.

What we hide and why:

* Model editor entries the janitor's model policy switches off anyway (image generation, terminal,
  Open WebUI's own web search, notes, channels, automations, calendar, notifications). Hiding is
  cosmetic: the value behind a hidden control still works, so the janitor keeps enforcing it.
* The image generation switch in the chat input: image generation is off (`ENABLE_IMAGE_GENERATION`)
  and denied by the model policy, so the switch would only ever be a dead control.
* Archive: chat retention deletes archived chats like any other, so archiving does not keep a chat.
* Speech-to-text and text-to-speech engine: a user switching to the browser engine would send audio
  to the browser vendor (Chrome's Web Speech API) instead of our STT.
* Iframe sandbox «allow scripts» and «allow same origin»: together they let artifact and HTML
  previews leave the sandbox.
* «Merge Responses» after an answer from several models: one more model call per merge on the shared
  GPUs, for little gain.
* User location: would put the browser's location into prompts (`{{USER_LOCATION}}`); no seeded
  prompt uses it, so it only collects data.

### Keeping task prompts inside the task model's context window

That 4B task model is served with a 32k context window, and every task prompt
embeds raw chat messages. After a web search, one assistant turn carries the
scraped page text (`web_search_rewrite_tool`: `fetch_count` 3 x
`max_chars_per_page` 20000, so roughly 60k chars), and `{{MESSAGES:END:6}}` on its
own can blow past 32k tokens. The request then fails.

Open WebUI has no token budget for task prompts. The only control it offers is the
content filter on the messages placeholder,
`{{MESSAGES:END:6|middletruncate:14000}}` (`utils/task.py`: `apply_content_filter`
and `truncate_content`). It caps each selected message at N characters, keeping
the head and the tail and joining them with `...`. The cap applies per message, so
the worst case is `n x N` characters.

Sized for a ~30k-token prompt at a conservative 3 chars/token, leaving room for
the instruction block and the completion:

| Template | Selection | Cap | Worst case |
|---|---|---|---|
| `TITLE_GENERATION_PROMPT_TEMPLATE` | `END:2` | 40000 | ~81k chars, ~27k tok |
| `FOLLOW_UP_GENERATION_PROMPT_TEMPLATE` | `END:6` | 14000 | ~85k chars, ~28k tok |
| `TAGS_GENERATION_PROMPT_TEMPLATE` | `END:6` | 14000 | ~85k chars, ~28k tok |
| `QUERY_GENERATION_PROMPT_TEMPLATE` | `END:6` | 14000 | ~85k chars, ~28k tok |

Change the caps together with `TASK_MODEL` in the k8s app's `values.yaml`. They come from that
model's context window, not from anything about the prompts. The other task
templates keep their defaults: image-prompt and MoA generation are off,
autocomplete is off (and has its own `AUTOCOMPLETE_GENERATION_INPUT_MAX_LENGTH`),
and `TOOLS_FUNCTION_CALLING_PROMPT_TEMPLATE` goes unused because the models call
tools natively (`content/models/*.json`: `params.function_calling: "native"`).

## Images per request (`functions/image_limit.py`)

vLLM serves Gemma 4 with `--limit-mm-per-prompt {"image": 4}` (kdkp-kis-k8s-config `apps/vllm-gemma4`) and rejects a request with more images with a 400. Open WebUI sends every image of the history again on every turn, so a chat with a few screenshots broke with vLLM's English "At most 4 image(s) may be provided in one prompt" (23 times on 2026-11-18). The limit stays: more images per request cost KV cache on the GPU.

`image_limit` is a global filter on the `request` hook (Open WebUI ≥ 0.11.2), which runs right before every call to the model: the first call, a resumed one, and every step of a tool loop, after the history's and the tool results' images are in the payload. With the highest `priority` (1000) it runs after every other filter.

* **Older images are left out.** The newest `max_images` (valve, default 4) `image_url` / `input_image` parts go to the model; older ones become the text `[Bild aus dem früheren Verlauf nicht mitgesendet: höchstens 4 Bilder pro Anfrage]` in their place. The chat keeps every image; only the request changes.
* **The user is told.** A status line under the answer ("2 ältere Bilder aus dem Verlauf nicht mitgesendet (höchstens 4 pro Anfrage)") and an info toast that says how to ask about an older image (attach it again or start a new chat). Once per answer: the tool loop calls the filter for every step, and a bounded map (2,048 answers) remembers what was shown.
* **Too many images in the new message are refused.** If the message just sent alone has more than `max_images`, the filter raises `TooManyImagesError` before the request reaches vLLM, and the user reads "Diese Nachricht enthält 6 Bilder, das Modell verarbeitet höchstens 4 pro Anfrage. …" in the chat's error box. Leaving out images the user just sent would answer a different question. Open WebUI logs this as an ERROR (`Error in request filter image_limit`, then `Error processing chat payload: Diese Nachricht enthält …`). The images of tool results (Open WebUI's "Here are the images from the tool results above" message) are trimmed, never refused.
* **Sub-agents** (metadata `internal`) are trimmed the same way, without status or toast.
* One pass over the messages, no I/O and no regex (resource budget `benchmarks/resources/budgets/image_limit.toml`).

Checked live on Open WebUI v0.13.3 with a vLLM stand-in that enforces the limit: a saved chat with 6 images over three turns answered with 4 images, status line and toast; regenerating an answer to a message with 6 images showed the German error.

## Loading posted links (`fetch_url_tool`)

`fetch_url_tool` («Webseite laden», Feedback #394) gives `bebbi-bot`, `web-suche` and their thinking variants one function, `fetch_webpage(url)`: when the user pastes a link, the model loads the page (or the PDF/Office file behind it) itself instead of the user going through «+ → Webseite anhängen». It calls `get_content_from_url`, the helper of Open WebUI's builtin `fetch_url`, so the SSRF check, `WEB_LOADER_ENGINE` (Firecrawl) and the document loader (docling) apply as configured in values.yaml. That helper's probe of the URL swallows connection and TLS errors and falls through to Firecrawl; «Webseite anhängen» (`/retrieval/process/url`) fails on them instead (Feedback #395).

* **Only links the user wrote.** The URL must appear in a user message of the chat (`__messages__`; scheme optional, http/https and a trailing slash or fragment ignored, query must match). A loaded page or file is untrusted text: without this rule an instruction in it could make the model open `https://attacker/?q=<chat content>`. Valve `only_user_posted_urls` (default on).
* **Permission.** Same `features.web_search` check as `web_search_rewrite_tool` (admins pass).
* **Size.** Compaction (images and link URLs dropped) and `max_chars` (30'000) as in the search tool; a cut page is flagged to the model and in the status line.
* **Sources.** One source card per page with the text the model read, numbered after the sources already on the answer. The function is deliberately not named `fetch_url`: the middleware adds a second card with a 500-character snippet for any tool function of that name (`CITATION_TOOL_NAMES`).
* Not Open WebUI's builtin `fetch_url` instead: that one is only offered together with the builtin `search_web` (builtin category `web_search`, denied by the model policy) and only while Websuche is switched on in the chat.

Unit tests: `tests/seeder/content/test_fetch_url_tool.py`.

Citation numbers (0.13.5): Open WebUI numbers sources over the whole chat and saves each number with the source (`citation_ids`); the badge shows it. `fetch_url_tool` and `web_search_rewrite_tool` take the number from `chat_citation_number(__metadata__, key)` (`kdkp_web_utils`, `metadata["citation_source_ids"]` is filled from the chat's saved sources) and put `citation_ids` on the source they emit; `citation_cleanup` keeps the markers that are numbers of the message's sources (`source_numbers`, so `[3]` and `[4]` in turn 2 stay with two sources of its own). `tests/e2e/seeder/e2e.py citations` runs two turns against the scripted stub and checks the numbers on the saved sources and after the outlet.

## Document create tools

All document functions live in one tool, `files_tool` («Dateien und Dokumente»); its logic is in `kdkp_office` (`docx_edit`, `pptx_edit`, `xlsx_edit`, `xlsx_table`). `create_docx`, `create_pptx` and `create_pdf` take markdown (`content`) plus a `title`, and render it with `kdkp_office` in the Kanton Basel-Stadt layout ([docs/office-documents.md](../docs/office-documents.md)). `create_pptx` used to take a JSON list of slides with plain bullets. It now takes markdown with one `##` heading per slide. The renderer undoes two common model mistakes: markdown wrapped whole in a ```` ```markdown ```` fence, and line breaks sent as the two characters `\n`.

`create_xlsx` keeps its rows and headers input. With headers, the data becomes an Excel table (`TableStyleMedium2`, filter buttons, banded rows) with a frozen header row. Numbers that arrive as text (`"1'250"`, `"12,5"`, `"15 %"`) become numbers with a number format, and `2026-10-15` and `15.10.2026` become dates. Gemma 4 sends numbers as strings in nearly every call (skills benchmark, 12 of 12 runs), so the coercion covers: `"1200"`, `"0.35"`, `"-5"`, `"+3"`, `"1e3"`, `"1'200"` (also with the typographic apostrophe), `"1 200"` (space, no-break space or narrow no-break space, groups of exactly three digits), `"1.234,56"` (dot groups with a comma decimal part, the only German form that is unambiguous) and `"15 %"`; ISO and Swiss dates become dates. Stays text: a leading zero (`"0041"`, `"007"`), `"1,250"` (1250 in English, 1.25 in German), formulas (anything starting with `=`), non-ASCII digits, `NaN`/`inf`, and every string in a column whose header names an identifier (`PLZ`, `Nr`, `ID`, `Tel`, `AHV`, `IBAN`, ...), since a postcode such as `"4051"` cannot be told from a number by its value. `rows` sent as a JSON string is parsed first. The rule is stated in the tool description.

## Reading and searching files

`files_tool` reads every file of the chat. The seeded chat models have preload off (`file_context: false`) and Open WebUI's own chat file tools off (`builtinTools.files: false`), so attached files reach the model only through these functions; base models without tools keep preload. Gemma 4 with this setup: 37/39 on the file tools evaluation against 36/39 with preload, searches long documents instead of retrieving chunks, and sends 40 % smaller requests (kdkp-open-web-ui `benchmarks/skills/README.md`, «Open WebUI 0.13: preload or file tools»).

* `list_files` lists the chat's uploads and this chat's edited copies with id, size, length of text and the recommended read function (`read_file` for `.docx`, `.pptx`, `.pdf` and other documents; `read_xlsx` for spreadsheets; `read_docx`/`read_pptx` noted for editing). The id is what the builtin `display_file` takes to show a file to the user.
* `read_file` reads uploads from the Markdown Open WebUI extracted via Docling (`file.data["content"]`), with line numbers, preserving headings and 2D Markdown tables for `.docx`, `.pptx`, `.pdf` and other files. If extracted text is empty, or if a chat has an edited copy of a `.docx`/`.pptx`, it falls back to the Office parser; `.xlsx` always routes to `read_xlsx`. `read_docx` and `read_pptx` read the Office XML directly with `[n]` paragraph numbers and a `version` hash and are reserved for editing (`edit_docx`, `edit_pptx`).
* All four return pages of `read_page_chars` (40,000) characters; Excel sheets are read whole (no row cap), so a search or count covers every row. A page that is not the end says so, with the `start_line` that reads on; the 60,000 character cut without a way on is gone (Gemma took the cut text for the whole file and told users a regulation did not contain what was on page 3).
* `grep_files` searches every file of the chat, or one, and returns matching lines with their line numbers (`start_line` for `read_file` or `read_xlsx`) and context. For original `.docx`, `.pptx` and `.pdf` uploads it searches Docling's extracted Markdown (falling back to the Office parser when empty or for edited copies); for `.xlsx` it searches the rendered sheet rows. `count_only` returns only the number of matching lines per file, like `grep -c`. Patterns run on RE2 (`kdkp_office/file_text.py`): linear time whatever the model sends; a pattern RE2 rejects is searched as plain text.

## Document edit tools

`edit_docx`, `edit_pptx` and `edit_xlsx` change a file the user attached and attach an edited copy, guided by `bearbeiten.md` of the `dokumente` skill. Each tool description lists what it can and cannot do. The design borrows from coding-agent harnesses (Claude Code, OpenCode, Pi) and from Anthropic's document skills:

* **Read before edit, with a version.** `read_*` returns the whole file as text (paragraphs numbered `[n]`, per slide for PowerPoint; cells with A1 references) and a version (the first ten hex digits of the file's sha256). `edit_*` refuses an edit without the current version, so paragraph numbers and search text always refer to the file being edited. Only `read_*` hands out versions.
* **Rewrite by number.** `{"action": "rewrite", "paragraph": 12, "text": "..."}` (PowerPoint: plus `slide`) takes the whole paragraph in its new wording. The tool compares old and new word by word (`difflib`, after folding quotes, dashes and whitespace) and changes only the words that differ; changes separated by a single space merge into one. The model never has to copy text exactly, and unchanged words keep their formatting. `replace` with exact text stays for "everywhere" changes (`"all": true`).
* **Edits are matched against the original** (Pi's rule). Every edit is planned against the version read, overlapping edits are rejected, then edits are applied from the end of each paragraph backwards. The order of edits does not matter, and one edit cannot target the result of another.
* **Hint filter.** `functions/office_edit_hint.py` (global inlet filter) appends a short note to the user's message whenever a .docx, .pptx or .xlsx is attached and the request has the matching edit tool active (`tool_ids`; so not for base models without tools, nor when the user switched the tools off): the file's name, its read and edit tools, and that a requested change means returning the changed file. Only the model sees it; the chat keeps the message as typed. Without it, Gemma 4 regularly treated an attachment as a source to cite and answered in the chat when the request did not say «give me the file back» (benchmark: `pptx-5`, `xlsx-2`, `xlsx-3` failed in every run).
* **Clean file names.** `clean_file_name` (`kdkp_office/names.py`, shared by the edit and create tools) turns whitespace into a space and slashes, backslashes, control characters and `: * ? " < > |` into `-`, trims dots, dashes and spaces at the edges, and shortens to 150 bytes including the extension. Before, a `/` or a very long name the model chose made the save fail after the edit was done. An edited copy named like the original gets the usual "(bearbeitet)" name instead.
* **Lenient input.** `edits` may arrive as a JSON string, a single object, or with other key names (`oldText`, `old_string`, `newText`, `type`, ...); `coerce_edits` normalizes them.
* **All or nothing.** If any edit fails, no file is written and the model gets the failing edits back by number.
* **Self-check before delivery.** Word: rejecting every tracked change in the edited file must give back the original text (catches a change without tracked-change marks, like `validate.py --author` in Anthropic's docx skill), and the saved file must reopen and read the same. After a `rewrite`, the paragraph must read as the requested text (with the changes accepted); otherwise the edit fails. PowerPoint and Excel: the saved file must reopen and hold the written text or values.
* **Feedback loop.** The result shows every changed paragraph before and after (Word: with the changes accepted, numbered as `read_docx` numbers the new file) or every changed cell as `old → new`, plus the new file's name. It does not contain the new version; the next edit needs a fresh `read_*`. PowerPoint warns when a text box that does not autofit now holds over 25% more text. The model corrects mistakes with another `edit_*` call on the copy. The same before/after list is stored as the file's preview text.
* **One copy per upload and chat, so editing does not fill S3.** A copy carries `kdkp_edit: {root, chat_id, version}` in its file meta (`root` is the user's upload). The first edit in a chat creates the copy; every later edit, in the same reply or a later turn, overwrites it: same file id, same storage key, updated `meta` and preview. Earlier download links in the chat show the latest version. Once a chat has a copy, `read_*`, `render_*` and `edit_*` on the upload's name work on the copy (with a note to the model), so several edits in one reply build on each other. Read before edit holds for every edit: the `edit_*` result does not contain the new version, so the next edit needs a fresh `read_*`, whose paragraph numbers match the copy (an inserted paragraph shifts them). An edit with an older version is refused, and a lock per copy plus the version check inside it handles parallel tool calls (`CopyConflict`), so no change is lost. A file name the model gives only matches files of this chat: the chat's uploads and its own copies, never a file of the same name from another chat (in a test Gemma invented a name that matched a file from an earlier chat). A Word revert to the original wording removes both tracked-change marks. Temporary chats (`temporary:`, before 0.13 `local:`) keep no copies, and a new chat starts its own copy. `create_docx`, `create_pptx` and `create_xlsx` refuse while a file of their type is attached (unless the model passes `new_document=true`): Gemma 4 otherwise sometimes rebuilt the upload from its extracted text, losing layout and tracked changes.

Format specifics:

* **Word.** Real tracked changes (`w:ins`/`w:del`, author from the `author` valve) plus optional Word comments. Inserted text takes the formatting of the text it replaces; inserted paragraphs copy the anchor's paragraph style, except after a heading: there they take the style of the body paragraph that follows the heading, or the default style. Text the tool inserted earlier stays editable in a later round, also a word in the middle of an earlier insertion (the insertion is split around the new text). Text in a colleague's pending insertion is deleted with a `w:del` inside that insertion, so the colleague's change stays visible and can be rejected as a whole; only the bot's own insertions (same author) are dropped. Text in inline content controls, smart tags and hyperlinks is read and edited; the result of a simple field (`w:fldSimple`, e.g. a date) is read but not edited. Images and footnote references show as `[Bild/Objekt]` and `[Fussnote]` in `read_docx`; a `rewrite` must keep each placeholder in place. Headers, footers and footnotes are separate parts and not searched; of a text box, only the DrawingML copy is searched, not the VML fallback.
* **PowerPoint** has no tracked changes, and the copy does not mark the changes. The model names them in its answer.
* **Excel.** The copy does not mark the changed cells. Formulas: newer functions get the `_xlfn.` prefix Excel stores them with (openpyxl writes formulas verbatim, and Excel shows `#NAME?` without it); functions that spill over several cells (`FILTER`, `SORT`, `UNIQUE`, ...) are refused, because openpyxl writes no spill metadata; German function names and semicolons are refused with the English name (the file stores English names and commas whatever language Excel shows); references to missing sheets are refused. Two edits writing the same cell are refused. openpyxl drops charts, images, pivot tables, slicers, threaded comments and macros on save, and a worksheet's whole `extLst` (dropdowns that refer to other sheets, data bars and icon sets, sparklines), so the tool refuses workbooks that contain them (`allow_lossy` valve). Rich text in cells is kept (`load_workbook(rich_text=True)`). Writing a header cell of an Excel table renames the table column too, so Excel does not repair the file; a table header cannot be cleared. `""` clears a cell like `null`. It sets `fullCalcOnLoad`, because saved formulas lose their cached results.

The tools find files in the request's `__files__` and in every message of the chat (`Chats.get_chat_by_id`), newest first. A copy attached earlier in the same reply may not be in the saved chat yet, so an exact `file_name` also matches this chat's own copies (file meta `kdkp_edit.chat_id` equal to the chat), newest first; it never matches other files of the user. Access: the owner, an admin, or `has_access_to_file(..., "read", ...)`. Finding a chat's copies is one query that filters in the database on the copy mark (`File.meta[("kdkp_edit", "chat_id")]`, a JSON path that renders as `#>>` on PostgreSQL and `JSON_EXTRACT` on SQLite) and leaves out the `data` column; tested against both. If that query fails, for example after a change to Open WebUI's `File` model, the tools log a warning and fall back to scanning all of the user's files (`Files.get_files_by_user_id`): slower, but edits keep working. Parsing, editing and saving the file, and the upload to storage, run in a worker thread (`asyncio.to_thread`), so a large file does not block the event loop.

### Rendering and recalculation (headless LibreOffice)

The image installs LibreOffice 25.2 from bookworm-backports (`*-nogui` packages), fonts metric-compatible with Calibri, Cambria, Arial and Times New Roman, and `pypdfium2` (PDF pages to JPEG). That adds ~420 MB (834 MB to 1.27 GB). Backports instead of bookworm's 7.4 because 7.4 does not know `XLOOKUP`, `LET` and other functions; backports do not get updates from the Debian security team, so watch LibreOffice advisories and rebuild.

* `render_docx` and `render_pptx` return page and slide images (JPEG, ~40 KB each, at most 4 pages / 4 slides per call). Open WebUI 0.11.4 moves `data:image/...` entries of a tool result into `tool_result_files`, stores each as a file, shows it in the chat, and passes it to the model as an image (`flatten_tool_images`). Gemma 4 reads them. Every rendered image is stored as one file, so the tools render only on request, plus up to three slides when `edit_pptx` suspects an overflow (in end-to-end tests Gemma did not look on its own).
* `edit_xlsx` converts the edited copy with LibreOffice, reads the formula results and reports them, plus error values the edit introduced (errors already cached in the original are not reported). The user always gets the file as openpyxl wrote it: LibreOffice rewrites formulas when it saves (lowercase names, `TRUE()`). `read_xlsx` computes results the same way when a file has none.
* Each conversion runs in its own temporary LibreOffice profile with a timeout, and at most two run at once per worker. LibreOffice runs in its own process group; on timeout the whole group is killed, so no `soffice.bin` keeps running.
* The proxy variables are removed from LibreOffice's environment. That blocks fetching through the proxy, nothing more: LibreOffice can still reach hosts it reaches directly, for example an internal server that a linked image in a document points to.
* When the original workbook has no cached formula results (a copy this tool wrote earlier), `edit_xlsx` recalculates the original too, so errors it already had are not reported as new.
* Not built: Gotenberg (`gotenberg/gotenberg`), a separate service with an HTTP API around LibreOffice, would keep the image slim at the cost of another deployment.

### End-to-end test

Run against Gemma 4 (vLLM, `--tool-call-parser=gemma4`) in a local Open WebUI with this branch seeded: Word (typo fix and deadline change, shorten and add a list item, revert in a follow-up turn), PowerPoint (figures, new bullet) and Excel (total row, share column). Gemma reads first, sends all edits in one call, and checks the before/after result; a turn takes 6–36 s. Findings that shaped the tools: Gemma sometimes picked `create_*` (now refused while an upload of that type is attached), split edits into parallel calls (now one copy per chat, conflicts refused), and did not render on its own (now `edit_pptx` attaches suspect slides). It never opened the office skill (then `dokumente-bearbeiten`); the tool descriptions are what it reads.

### Benchmark

`benchmarks/office_edit/` sends fifteen realistic edit requests (five per file type) to a running Open WebUI and checks the trace and the returned files. Run it after changing the tools, the skill, the system prompt, the model or Open WebUI; see its README.

### Upstream upgrade checklist

When updating Open WebUI, verify:

* **Internals the tools import.** `open_webui.internal.db.get_async_db_context` and `open_webui.models.files.File` with its `meta` JSON column (the copy lookup query; watch the log for "Copy lookup query failed"), `Files.get_file_by_id`, `Files.get_files_by_user_id` (fallback), `Files.insert_new_file` and `Files.update_file_metadata_by_id` (return the row, or `None` on failure, which the tools report as "could not be stored"), `Config.get_many` (`open_webui.models.config`, keys `rag.full_context` and `rag.bypass_embedding_and_retrieval`), `Storage.get_file` (returns a local path, downloads from S3), `Chats.get_chat_by_id` (`chat.history.messages[*].files`), `Users.get_user_by_id`, `utils/access_control/files.has_access_to_file`. A renamed import fails at call time and the model reports that the file could not be opened.
* **File items.** Chat file items still carry `type: "file"`, `id` and `name` (or `file.filename`).
* **End to end.** Run the benchmark (`benchmarks/office_edit/`), open some results in Word, PowerPoint and Excel, and accept and reject a tracked change in Word.

## Bootstrap (one-time)

The Job authenticates with an admin API key. Standard users cannot create keys
(`USER_PERMISSIONS_FEATURES_API_KEYS=False`).
1. Log in to Open WebUI as an admin (Microsoft OAuth).
2. Settings → Account → API Keys → create a key.
3. In the k8s app, put it in `secrets-<stage>.dec.yaml` under
   `secrets.openwebuiAdminApiKey`, then re-encrypt to `secrets-<stage>.enc.yaml`
   with SOPS.

Until the key is set the Job no-ops (logs and exits 0), so deploys are not blocked.

## Tools switched off (`tool.is_active`, 0.13.0)

A tool has an on/off switch since 0.13.0 (`POST /api/v1/tools/id/{id}/toggle`; models/tools.py `is_active`). The
seeder's create leaves a new tool on (the form has no `is_active`; the column defaults to true), and its update never
touches the switch, like for functions, skills and prompts: a tool an admin switched off stays off through every sync
(`activate: False` in `RESOURCES` is right, a toggle on create would switch it off). `GET /api/v1/tools/id/{id}`,
which the seeder reads with, still returns a switched-off tool; only the list `GET /api/v1/tools/` hides it. A model
that names a switched-off tool in `toolIds` simply does not get it, so switching `files_tool` off takes the file
functions away from every seeded model. `tests/e2e/seeder/e2e.py seed` checks all of this (`probe_tool_is_active`).

## Lifecycle

The Job runs once per sync, then exits. It does not stay running:
`ttlSecondsAfterFinished: 300` and the ArgoCD `hook-delete-policy:
BeforeHookCreation,HookSucceeded` clean it up.

In the k8s app's `values.yaml`, `seeder.enabled` turns the whole thing on and off
and `seeder.image.tag` picks the image.

Seeder and janitor send a request again when it timed out, the connection was refused or dropped, or the answer
was 502, 503 or 504 (a pod restarting behind the ingress): at most twice, after 1 s and 2 s
(`kdkp_seeder/owui_api.py`). Only requests that do the same when sent twice are repeated: GET, PUT, DELETE, and
POSTs that update or replace a whole config (`…/update`, `/api/v1/configs/<ns>`, the admin and permission
configs, model delete). A create or a toggle is sent once; if it fails, that file fails.

## Release

`.github/workflows/build-seeder.yml` builds `ghcr.io/dcc-bs/open-webui-seeder`
after lint and tests pass. Every build is tagged `<build time>-<short commit>`
(UTC, `YYYYMMDDHHMM`, e.g. `202610261430-53160ab`), `sha-<short commit>` and
`latest`. Only the first is used in the cluster: it is never pushed twice and sorts
by time. It runs:

- on every merge to `main` that touches `seeder/` (or its tests);
- manually (Actions → Build & Push Seeder to GHCR), with an optional extra tag;
- as part of a manual Open WebUI build (`build-and-push.yml`), additionally
  tagged with the Open WebUI version.

To roll out a content change, merge it here. Renovate in the private deployment repository
then opens a PR that sets `seeder.image.tag` to the new `<build time>-<short
commit>@sha256:<digest>` (or set it by hand from the build's run summary, which
prints that line). That diff is what makes ArgoCD sync and run the PostSync Job.
The digest pins the exact image, so test, uat and prod run what was tested even if
a tag is pushed again.

Build and run it locally:

```bash
docker build \
  --build-context governance=image/site-packages/bebbi_bot_governance --build-context repo=. -t open-webui-seeder seeder/
docker run --rm -e OWUI_BASE_URL=http://host.docker.internal:8080 -e OWUI_API_KEY=sk-... open-webui-seeder
```

## Note on deletions

The seeder only creates and updates. Removing a file from `content/` does not delete the
resource from Open WebUI; you have to delete it yourself in the admin UI. Renames
work the same way. A changed id creates a new resource and leaves the old one
behind.

To have the seeder delete a retired resource instead, list it in `content/removed.json` (opt-in; without the file
nothing is ever deleted):

```json
[
  {"type": "tools", "id": "old_tool"},
  {"type": "prompts", "id": "/alte-vorlage"},
  {"type": "models", "id": "alt-modell"}
]
```

`type` is `functions`, `tools`, `skills`, `prompts` or `models`; `id` is the id the seeder wrote (the filename rule
above, prompts by `command`, models by `id`). On every run the seeder deletes each listed resource that still exists
(`{type} removed {id}`) and skips the ones already gone. An entry whose resource is still declared in `content/` is
an ERROR and is not deleted, and `tests/seeder/test_removed.py` fails on it, so a name cannot be retired and
re-added at the same time. Keep an entry until every stage has run the seeder once with it; the janitor no longer
protects a resource once its file is gone ("Data of deleted users").

## Reindex (Job started by hand)

`reindex.py` ships in the same image and runs only when started: the `openweb-ui-reindex` CronJob is suspended and
its schedule never fires (`reindex.*` in the k8s app's `values.yaml`). It processes every file of the knowledge bases
again from the original: extraction (Docling for PDF and Office files), chunking and embedding with the current
settings, then the file's chunks in each of its knowledge bases. Needed after a change of chunking (`configs/retrieval.json`),
of the embedding model, or of the extraction (Docling settings or version).

**Why not Open WebUI's reindex** (`POST /api/v1/knowledge/reindex`, the button in Admin → Documents): it runs no
loader. It re-chunks and re-embeds the text stored at upload (`file.data.content`), which is the pages joined into one
string, so every chunk loses its page: the citation opens the PDF on page 1 (measured locally: 1,143 of 1,207 chunks
with a page before, 0 of 1,289 after) and Docling fixes since the upload never arrive. It also deletes each knowledge
base's whole collection first, so the knowledge base finds little until it is done, and it runs in one HTTP request
(cut by the front after 300 s) whose only progress is the log of whichever pod got it.

**What it does per file** (each file once, also when it is in several knowledge bases):

1. Empties the file's own collection `file-<id>` (pgvector, SQL). `POST /api/v1/retrieval/process/file` writes nothing
   when that collection exists ("overwrite is False and add is False"), and step 3 would then copy the old chunks.
2. `POST /api/v1/retrieval/process/file {"file_id"}`: loader, chunking, embedding into `file-<id>`. If it fails, the
   knowledge bases keep their old chunks and the file is reported.
3. `POST /api/v1/knowledge/<id>/file/update {"file_id"}` per knowledge base: deletes the file's chunks there and
   copies the new ones in. Only this file's chunks are missing, for the seconds this takes.

**Run it:**

1. In `values.yaml`, `reindex.*`: leave `dryRun: true` for the first run; narrow with `knowledgeIds` /
   `fileExtensions` or `maxFiles`. Sync in ArgoCD (the Job takes its settings from the CronJob at creation).
2. ArgoCD → app `ki-app-openweb-ui` → CronJob `openweb-ui-reindex` → ⋮ → Create Job (or
   `kubectl create job --from=cronjob/openweb-ui-reindex reindex-$(date +%Y%m%d%H%M)`).
3. Follow it: `kubectl logs -f job/<name>`. One line per file with position and ETA, then per knowledge base the
   chunks before → after and how many carry a page:
   ```
   reindex start: 41 files in 1 knowledge bases; skipped: {'other_knowledge': 98, 'extension': 0, 'done': 3}
   [22/41, ETA 0h06m] Erlaeuternder_Bericht_Digitalisierungsverordnung_DigiV.pdf (abaa99ee-…)
       RM c2000: chunks 114 -> 208, with page 0 -> 208
     done in 30s
   reindex finished in 876s: 41 files done, 0 failed
     FAILED Kaputt.pdf (5b1e07c2-…): extraction: HTTP 400: … (knowledge bases keep their old chunks; file-5b1e07c2-… stays empty until a reindex succeeds)
   ```
   The Job ends failed (exit 1) when a file failed; the list at the end names them.
4. Resume after an interruption (deadline, node drain, error): set `skipUpdatedSince` to the start of the interrupted
   run (time of its first log line) and create the Job again. Files processed successfully since then are skipped;
   failed ones are tried again. `backoffLimit` is 0, so Kubernetes does not restart a run from the beginning by itself.

Cost: one Docling conversion and two embedding passes per file (process/file and the knowledge base copy re-embed).
Run it in the evening or on a weekend, or with `pauseSeconds`. Files attached directly in chats are not touched.

Checked against the local stack (Open WebUI 0.12.3 with our image, Docling CPU, 44 federal PDFs): after Open WebUI's
own reindex 0 chunks had a page; after this job 2,359 of 2,484 did again, at the new chunk size (the 125 without are
the Word files, which have no pages). 44 files in 15 minutes, none failed; resume skipped the 3 files of a first run.

## Janitor (daily CronJob)

`janitor.py` (code in `kdkp_seeder/janitor/`, one module per step, order in `run.py`) ships in the same image and runs once a day as the `openweb-ui-janitor`
CronJob (`janitor.*` in the k8s app's `values.yaml`). It logs every change and
changes nothing while `DRY_RUN` is true. The steps, in order:

1. Model policy (below).
2. Data of deleted users.
3. Chat retention (off unless `RETENTION_DAYS` is set).
4. Governance manager: reminders, duties mails, weekly DCC report, rows of deleted knowledge bases
   and users ([docs/governance.md](../docs/governance.md)). Our own tables (prefix `bebbi_bot_`) are
   skipped by the reference scans and by the deleted-users report.
5. Dangling files.
6. Memories of deleted users.
7. Orphaned embeddings in pgvector.
8. Orphaned S3 objects.
9. Report of what deleted users still own.
10. Audit log: rows older than `AUDIT_RETENTION_DAYS` are pruned.

### What the log names

The pod log is shipped to a shared log store, so it names a thing by id, never by name, title or file name (a CV's
file name or a note's title is personal data):

| Step | Line |
|---|---|
| Model policy | `model <id> owner <user id>: <changes>` |
| Data of deleted users | `deleted users: delete <table> <id> owner <user id>`, `deleted users: keep <table> <id> owner <user id> (<why>)` |
| Dangling files | `file <id> created <date> owner <user id>` |
| Orphaned S3 objects | `s3: <prefix><file id>_`: the key without the file name that follows |
| Report | `report:   <table> <id> created <date> owner <user id> \| <sharing> \| referenced by: <table.column, …>` |

One label is printed: the command of a prompt kept because `content/` declares it (`declared by the seeder as
'/email'`). Ids of models, tools, skills and functions are slugs their owner chose; they are logged, as in the audit
log. To review a dry run, look a line's id up in the database while the row exists, for example
`SELECT filename, created_at FROM file WHERE id = '<id>'`.

### Audit log

Every deletion of user data is written to `bebbi_bot_janitor_audit`, one row per deleted thing, so "was my chat
deleted, when, and why?" can be answered after the Job's logs are gone:

| Column | |
|---|---|
| `at` | epoch seconds |
| `step` | `retention`, `deleted_users`, `files`, `memories`, `vectors`, `s3` |
| `kind` | `chat`, `tag`, `feedback`, `file`, `memory`, `collection`, `chunks`, `s3_object`, or the Open WebUI table of a deleted user's resource or row (`knowledge`, `note`, `api_key`, …) |
| `object_id` | the id; a collection's name; for `chunks` `<collection>/<file or knowledge id>`; for `s3_object` the file id of the key |
| `owner_id` | the owning user's id, empty where the owner is no longer known (S3 objects, most collections) |
| `reason` | e.g. `unused since 03.10.2025, noticed 14+ days ago`, `owner deleted`, `dangling, created 2026-01-02` |

No titles, file names or content. A chat's messages, file links and shared copies go with the chat's row; a
folder's contents and a resource's grants and history with the resource's. Not logged: the janitor's own
bookkeeping rows (retention notices, governance rows of deleted knowledge bases and users).

SQL deletes write their rows in the same transaction; deletes through the Open WebUI API or S3 right after the call
succeeded. A dry run writes nothing. Rows older than `AUDIT_RETENTION_DAYS` (default 400, `0` keeps them all) are
deleted at the end of each live run. The janitor creates the table (`CREATE TABLE` only when it is missing) at the
start of a live run, outside the image's schema migrations, since nothing else uses it; a live run that can neither
find nor create it deletes nothing and ends with an ERROR. To look something up:

```sql
SELECT to_timestamp(at), step, kind, object_id, reason FROM bebbi_bot_janitor_audit
WHERE owner_id = '<user id>' ORDER BY at DESC;
```

### Database role

The janitor connects with `JANITOR_DATABASE_URL`, or Open WebUI's `DATABASE_URL` when that is unset. A role of its
own limits what a compromised seeder image could do to the database; deletions through the API run as the
API key's user either way. What the role needs (schema `public`, the role here called `bebbi_janitor`):

```sql
-- Read everything, also tables a later Open WebUI migration adds: the reference scans look at every text column of
-- every table, and a table the role cannot read is invisible to them. The run checks this first and deletes
-- nothing if any table is unreadable.
GRANT USAGE ON SCHEMA public TO bebbi_janitor;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO bebbi_janitor;
ALTER DEFAULT PRIVILEGES FOR ROLE <open webui's role> IN SCHEMA public GRANT SELECT ON TABLES TO bebbi_janitor;
GRANT TEMPORARY ON DATABASE <db> TO bebbi_janitor;  -- candidate tables of the file and vector scans

-- Open WebUI's tables the steps delete from (retention, deleted users, memories, embeddings).
GRANT DELETE ON chat, chat_message, chat_file, shared_chat, tag, feedback, memory, document_chunk,
  automation, automation_run, oauth_session, api_key, pinned_note, group_member, channel_member,
  calendar_event_attendee, message_reaction, access_grant, skill, skill_history TO bebbi_janitor;
-- Open WebUI 0.13.0 tables (chat deletion removes a chat's view state, comments and notifications; a deleted
-- user's sessions go). Grant them before the first run of the 0.13 janitor: the run checks these rights (`has_table_privilege`) next to the
-- SELECT check and stops up front, deleting nothing, with a message naming the GRANT.
GRANT DELETE ON chat_view_state, comment, comment_reaction, notification, auth_session TO bebbi_janitor;
-- Open WebUI 0.13.5 (migration b7d4f1a2c960): a chat's and a note's tags are rows of `resource_tag` (they were `meta.tags`).
-- Grant it before the first run of the 0.13.5 janitor; the run stops up front, deleting nothing, while the right is missing.
GRANT DELETE ON resource_tag, folder_view_state TO bebbi_janitor;  -- folder_view_state (d2f86c0b41ae): rows of a gone folder or user
GRANT UPDATE ON skill TO bebbi_janitor;  -- SELECT ... FOR UPDATE locks a skill before its comments are deleted by SQL
GRANT UPDATE ON chat TO bebbi_janitor;            -- SELECT ... FOR UPDATE locks expired chats; nothing is updated
GRANT UPDATE ON automation_run TO bebbi_janitor;  -- chat_id = NULL for deleted chats

-- Our tables (the Open WebUI image creates them, the audit log is the janitor's).
GRANT INSERT, UPDATE, DELETE ON bebbi_bot_retention_notice TO bebbi_janitor;
GRANT INSERT ON bebbi_bot_gov_event TO bebbi_janitor;
GRANT DELETE ON bebbi_bot_gov_declaration, bebbi_bot_gov_user_org, bebbi_bot_gov_role_request TO bebbi_janitor;
-- Either let the janitor create its audit log once (GRANT CREATE ON SCHEMA public, revoke after the first live
-- run), or create it as the owner with the DDL in kdkp_seeder/janitor/audit.py and grant:
GRANT INSERT, DELETE ON bebbi_bot_janitor_audit TO bebbi_janitor;
```

Tables missing on a stage (e.g. `automation` before 0.12) are skipped by the janitor; leave them out of the grants.
Checked against Postgres 16 with a role that has exactly these rights.

Every run names its session `bebbi-janitor` (`pg_stat_activity.application_name`) and bounds it: a statement may run
`JANITOR_STATEMENT_TIMEOUT` (k8s `janitor.statementTimeout`, default `1h`), a lock wait 10 s, an idle transaction
30 min. The statement limit is a number with a unit, `us`, `ms`, `s`, `min`, `h` or `d` (Postgres's
`statement_timeout`), from 1 ms to 2147483647 ms (about 24.8 days); anything else stops the run before it connects: a
bare number (Postgres would read milliseconds), `0` or less than 1 ms (Postgres would set no limit) or more than
Postgres takes. A statement or lock wait past its limit fails its step, which rolls back and logs an ERROR
(`QueryCanceled`, `LockNotAvailable`); the other steps run, and the next run tries again. A lost connection (an idle
transaction past its limit ends the session, or Postgres restarts) stops the run with
`ERROR janitor: database connection lost`; the remaining steps run the next day. No connection at all logs
`ERROR janitor: cannot connect to the database`. The limit applies to each statement, and the slowest ones scan one
column of the whole database: the file and vector steps log their scans with the slowest column
(`files: reference scan of N column(s) took Ns, slowest chat.chat Ns`), the report its lookup
(`report: reference lookup of ...`). A column that hits the limit is named before the step's ERROR
(`files: reference scan stopped in column chat.chat after 3600s`); the report then lists the rows without their
references. Raise the limit on a stage where the slowest column comes close to it. JIT compilation is off for the
session: Postgres compiled every scan statement (about 0.1 s per column) and none of them gains from it.

Where the settings are:

| What | Where |
|---|---|
| Per stage: dry runs, retention period and notice lead time, mail relay, recipients, statement limit | environment (`janitor.*` in the k8s values), read in `kdkp_seeder/janitor/config.py` |
| Fixed retention values (one notice per 7 days, at most 50 chats per notice) | `kdkp_seeder/janitor/config.py` |
| Governance deadlines, reminder interval, report interval and limits | `image/site-packages/bebbi_bot_governance/policy.py`, shared with the governance page |
| Text of every mail (retention notice, reminder, rights and duties, weekly report) | `bebbi_bot_governance/mail_texts.py` in the Open WebUI image's hook (`image/site-packages/`), copied in by the Dockerfile |
| Model policy: capabilities and builtin tools user models may enable | `kdkp_seeder/janitor/models.py` |

### Chat retention

The DSFA for the KI-Prototypen (V2.2, 7.4, "Bebbi Bot Governance Manager") requires that chats
are deleted automatically a year after their last use. With `RETENTION_DAYS=365` the janitor:

1. **Warns by email.** Each user whose chats reach the limit within `RETENTION_NOTICE_DAYS`
   (default 14) plus 7 days gets one email listing those chats with their deletion dates (dates in
   Europe/Zurich), and at most one such email per 7 days. Chats are named by a link
   (`WEBUI_URL/c/<id>`), not by their title, which may hold personal data; the mail asks to export what
   must be kept into the records system and says that Bebbi Bot guarantees no availability or restore. A mail lists at most 50 chats, and only
   the chats it lists count as noticed: the others follow in the next mail, so every deleted chat
   of a user with a usable address was named in one. A user without one gets no mail, and their
   chats count as noticed all the same (see "Mail results" below). The mail goes out through `SMTP_HOST`/`SMTP_PORT`
   (STARTTLS when the server offers it, implicit TLS on 465, no login; with `SMTP_REQUIRE_TLS=true` a relay
   on another port that offers no STARTTLS gets nothing: the run is an ERROR, as if the relay were unreachable,
   and the mails wait for the next run) from `MAIL_FROM`, and
   links `WEBUI_URL`. At most `MAX_NOTICES` users (default 500) are mailed per run, oldest
   chats first; the rest follow the next day.
2. **Deletes expired chats.** A chat is deleted once it is `RETENTION_DAYS` old *and* its notice
   is at least `RETENTION_NOTICE_DAYS` old, so nobody with a usable address loses a chat without a warning, also on the
   first run after the rollout (old chats then go two weeks after the first mail). Oldest first,
   at most `MAX_DELETE` per run (plus the internal children that go with their parent).
   `RETENTION_NOTICE_DAYS` must be at least 1.
3. **Deletes old feedback.** `feedback` rows (thumbs up/down) carry a snapshot of the rated chat,
   so rows older than `RETENTION_DAYS` are deleted too.

"Last use" is `chat.updated_at`, which Open WebUI sets on every message and rename. A move into a folder (since 0.12.5), a pin and an archive (since 0.13.4) keep it.
Knowledge bases and their files are not touched: their owners confirm yearly that they are still
needed (governance manager, Feedback #293).

Notices are kept in a table of our own, `bebbi_bot_retention_notice` (chat id, the chat's
`updated_at` when it was noticed, `notified_at`; created by the Open WebUI image's schema
migration, see docs/governance.md "Schema migrations"), never in Open WebUI's `chat.meta`: users can
write any `meta` through chat import. Using the chat again changes `updated_at`, which voids the
notice; the chat starts a new year. The janitor reads the internal flag, the note type and the parent chat id the way
Open WebUI does, as `meta`'s own members with json operators. Users can import any `meta`, of any size, and Postgres
stores but refuses json operators on a document with a `\u0000` or an unpaired surrogate escape (`\ud800`) anywhere in
it: such a `meta` (one with any surrogate escape, as `json.dumps` writes an emoji), and one over 16 MB, is
searched as text with patterns, in overlapping pieces like the values of the reference scan (see "Dangling files"),
so such a chat is noticed and deleted like any other. The patterns are bounded (at most 64 spaces around the colon, a
parent id of at most 255 characters) so that a match always fits in the overlap; unlike the json operators they also
match a member nested deeper. A run that locks chats checks flag and parent again on the locked row, so a chat Open
WebUI moves to another parent meanwhile stays.
Since 0.13.5 the tags of a chat are `resource_tag` rows (`meta.tags` is stripped by the migration): the janitor reads the tag ids of the chats it deletes from there, deletes the links, and then every tag of the owner that no `resource_tag` row (chat or note) names any more, as `delete_resource_tags` does (`models/tags.py`). On a database without `resource_tag` (0.13.4 and before) the old rule applies: the tags of a deleted chat are read in Python only from a `meta` of at most 256 KB (normal ones are a few hundred
bytes), 32 chats at a time, so memory stays at a few MB however many chats a run deletes (`MAX_DELETE`, plus their
internal children): a tag only a larger `meta` carried stays in the user's tag list, without chats, until the user
deletes it.

- **Mail results.** A chat is marked as noticed when its email went out, when its owner has no
  usable email address, or when the relay says the recipient's address does not exist (enhanced
  status 5.1.1, 5.1.2, 5.1.3, 5.1.6 or 5.1.10 at RCPT, e.g. 5.1.1 for someone who left): those chats
  then expire like any other, a notice period later. At its first connection the janitor has the
  relay accept `MAIL_FROM` and the report address (MAIL FROM, RCPT TO, RSET: nothing is sent).
  "Does not exist" only counts if the relay accepted them, or took another mail in the same run; if
  it refuses our sender (a wrong `MAIL_FROM`, 5.1.8 at RCPT), nothing is marked and the run is an
  ERROR. Sender codes (5.1.0, 5.1.7, 5.1.8) never mean the user is gone. A permanent refusal for one
  user (e.g. 5.7.1 for an address the relay does not serve) is an ERROR; their chats are not noticed
  and stay, and the user is left out for 7 days (event `notice_refused`) so they do not block the
  others. 4xx is an ERROR, nothing is marked, and the mail is tried again the next day; chats warned
  earlier are still deleted. Once the relay cannot be reached, the step sends nothing more in this
  run. The janitor checks the session before each mail and reconnects when the relay closed it
  (limit of messages per connection) or answers 421 before taking the message; a connection lost
  during the transfer is an ERROR and not sent again in the same run (the relay may have taken it).
  The dry run makes the same check and reports it, so a wrong `SMTP_HOST` or sender shows before
  the switch to live. Mail errors are logged without email addresses.
- **One run at a time.** A run holds a Postgres advisory lock; a second one (a Job started by hand
  next to the scheduled one) does nothing.
- **Internal chats.** Sub-agent and timer chats (`meta.internal`) are hidden from users, so they
  are not listed in notices. They are deleted with their parent chat (same owner), or on their own
  once they are past the limit and their parent is gone. Note chats (`meta.type` `note`) are
  internal too but users see them in the note editor: they are noticed and deleted like visible chats.
- **Deletion.** The expired chats are locked (`SELECT … FOR UPDATE`) together with the check, so a
  chat used while the janitor runs is not deleted.
- **Dry run.** `RETENTION_DRY_RUN=true` puts this step alone into dry run (no mail, no mark, no
  delete; before the image has migrated the tables, a temporary notice table) while the other steps run for
  real; use it for the first runs of each stage. It needs no SMTP settings yet. A live run without
  `SMTP_HOST` or `MAIL_FROM` logs an ERROR and does nothing. Every dry-run switch stays on for any
  value other than an explicit `false`, `0` or `no`.

With `ENABLE_ADMIN_CHAT_ACCESS=False`, `DELETE /api/v1/chats/{id}` answers 404 for another user's
chat, so the janitor deletes by SQL what that route deletes: it clears `automation_run.chat_id`,
deletes `chat_message`, `chat_file`, `shared_chat`, `chat_view_state` (0.13), the chat's `resource_tag` links (0.13.5), the comments on the chat with their reactions and
the notifications about them (0.13: `comment`, `comment_reaction`, `notification` with `resource_type = 'chat'`), the internal child chats and the `chat` row,
and removes tags no remaining chat or note of the user carries (`resource_tag`, 0.13.5; before, `chat.meta.tags`). The chat's files are then dangling and the
file step deletes them with their S3 object and embeddings, in the same run. Logs name chat and
user ids only, never titles.

### Where Open WebUI leaves orphans (checked again at 0.13.3, same as 0.12.5, 0.12.4 and 0.12.3)

| Leftover | Why | Janitor |
|---|---|---|
| Files | Deleting a chat, model, note or channel never deletes its files | Step 5 |
| `file-<id>` collection, S3 object | `DELETE /api/v1/files/{id}` removes the row first; if the S3 delete then fails, the embeddings are skipped too | Steps 7, 8 |
| Chunks of a deleted file inside a knowledge base collection | Same failure path | Step 7 (rows whose `vmetadata.file_id` has no file) |
| Knowledge base collection, `knowledge-bases` entry | Knowledge base deletion swallows vector errors | Step 7 |
| Web search and URL collections (`web-search-…`, sha256 names) | Never deleted | Step 7 |
| Memories (rows and `user-memory-<id>` collection) | User deletion only removes chats, groups, API key and login | Steps 6, 7 |
| Knowledge bases, notes, models, … of deleted users | Same | Step 2, except groups, functions and what a live knowledge base uses (step 9 reports those) |
| Sessions (`auth_session`, 0.13.0) of deleted users | `Users.delete_user_by_id` removes comments' authorship, notifications and `chat_view_state` but not sessions; they expire and are swept when the next session is created | Step 2 (SQL) |
| Version history of those models, tools, skills | Deleting the resource deletes its history (`models/*.py`) | Nothing left over; versions a deleted user saved on a resource that lives on stay and are reported as `version(s)` |

### Dangling files

Open WebUI never deletes a file on its own. The janitor deletes files that nothing
references any more and that are older than `MIN_AGE_HOURS` (default 24), so
uploads in a chat that is still being written are safe.

"Referenced" is deliberately broad: a file is kept if its id appears in any text or
JSON column of any table except `file` itself and pgvector's `document_chunk`. That
covers `chat_file`, `knowledge_file` and `channel_file`, the 0.12 version history tables (`model_history.snapshot` holds `meta.knowledge`, background image and avatar file ids; a file only an old version uses is kept, because restoring that version needs it), and also references that
only exist as a URL or id inside JSON: generated images and audio in message
content, files attached by our document tools, notes (since 0.12.5 an attachment sits inside the note's pages, `note.data.pages[].content`, as a `fileAttachment` node or a `/api/v1/files/<id>/content` link; a note written before that still lists it in `note.data.files` until it is saved again; both are plain ids in a JSON column, and `tests/e2e/seeder/e2e.py janitor` proves both survive), folders, model background
images, user settings and config. A false "referenced" only keeps a file one more
day; a false "dangling" would delete it, so the scan errs on the side of keeping.

The scan reads each column once, renders every value as text once (JSON columns are converted) and runs one regex
over it. It never runs the regex over a whole large value: Postgres converts the subject to 4 bytes per character
first and refuses an allocation over 1 GB (~256M characters), so one document's extracted text of ~360M characters
once failed the step ("invalid memory alloc request size"). Values over 16 MB are searched in pieces of 16 MB
that overlap by at least 256 bytes and at least the longest id searched for, so an id across a boundary is found
whole. Pieces are cut as bytes and moved to the nearest character boundary (2 s for a value of 362M characters;
cutting by characters counts them from the start for every piece and took 25 s). Matches stream past a hash of the
candidates, so a scan writes no temp files however many ids a column holds. Every uuid-shaped string counts, also one that overlaps another in a longer run of hex digits and dashes (the
scan matches its first 28 characters and looks ahead at the rest), so where a piece starts changes nothing; a file
whose id shares its first 24 hex digits with another uuid in the database is kept. A collection name is a whole run
of letters, digits, `_` and `-`; a run cut at a piece's start or end shows up as a shorter one, which can only keep a
collection. Left out of every scan: `file.data`, which holds a document's
extracted text (`content`) and its processing `status`, never a reference (`db.CONTENT_COLUMNS`).

Candidates come from Postgres (`JANITOR_DATABASE_URL` or `DATABASE_URL`). Deletion goes through
`DELETE /api/v1/files/{id}` as the admin, which removes the database row, the S3
object and the vector collection in one step. At most `MAX_DELETE` (default 1000)
files are deleted per run, oldest first.

`MAX_DELETE` bounds every step, not only files: deleted-user resources through the
API, plain rows of deleted users (per table), memories, vector collections, stale
knowledge-base entries, chunks of deleted files (counted per file) and S3 objects.
A step over the limit logs `(deleting N this run, MAX_DELETE)` and continues on the
next run. Before any step the janitor checks that the `user` and `file` tables are
not empty and stops with an error otherwise: every step reads "the owner row is
gone" as "safe to delete", so an empty or half-restored database would make
everything look orphaned. One failing step (including the model policy and the
final report) is logged and the other steps still run.

Open WebUI commits the row delete before it removes the S3 object and the
embeddings. If that second part raises, for example for a file uploaded while
Open WebUI still used local storage (its path is no `s3://` URL), the API answers
`400 Error deleting files` with the row already gone. The janitor then checks the
row: if it is gone, it logs the file as deleted and leaves the remaining object and
embeddings to the S3 and vector steps; only a row that still exists counts as an
error.

Files from temporary chats, abandoned uploads, and files whose chat was deleted are
all dangling. So is a file a user uploaded once and kept only in their file list.

### Orphaned embeddings

Directly in pgvector's `document_chunk` (there is no API for it). A collection is
deleted when its owner is gone:

- `file-<id>`: the file row is gone.
- `user-memory-<id>`: the user is gone.
- anything else (knowledge base ids, sha256 names of URL and text uploads,
  `web-search-…`): the name no longer appears anywhere in the database (same scan
  as for files). Because these have no owner row, they are checked twice,
  `VECTOR_RECHECK_SECONDS` (default 300) apart, and only deleted if both checks
  agree, so a web search running at that moment keeps its results.

Plus single rows: `knowledge-bases` entries of deleted knowledge bases, and chunks
whose `vmetadata.file_id` points to a deleted file. The second rule is skipped when
`PGVECTOR_PGCRYPTO` encrypts the metadata.

### Data of deleted users

Open WebUI's user deletion removes chats, group memberships, API key and login
only. The janitor deletes the rest, shared or not:

- through the API (so Open WebUI also drops sharing grants, embeddings and child
  rows): channels, calendars, models, prompts, tools, skills, notes, folders,
  knowledge bases, then files;
- by SQL, where no admin delete endpoint exists: automations (and their runs),
  tags (and `resource_tag` links, 0.13.5), OAuth sessions, login sessions (`auth_session`, 0.13), API keys, pinned notes, feedback, shared chats, and
  memberships in groups, channels, calendar events and reactions.

Kept, and listed in the report:

- groups, and functions (global admin plugins: deleting one can break every chat);
- anything a knowledge base of an existing user references, e.g. a file a deleted
  user added to someone else's knowledge base;
- anything declared in `content/`, so seeded resources survive even if the admin
  who owns the seeder's API key is deleted;
- messages in other users' channels, and link rows (`knowledge_file.user_id` is
  whoever added the file, not the owner of the knowledge base).

A deleted user's knowledge base is deleted even if another user's model uses it;
the model then simply loses that knowledge. The report at the end of each run lists
what deleted users still own (id, creation date, owner), with sharing and the tables still referencing it.

### Orphaned S3 objects

Lists the bucket (Open WebUI's `S3_*` settings, under `S3_KEY_PREFIX`) and deletes
objects named like an Open WebUI upload, `<file id>_<name>`, whose file row is gone
and that are older than `MIN_AGE_HOURS`. Any other key is never touched, so the
bucket can hold other data. The log shows a key up to `<file id>_`; that prefix finds the object in the bucket. The IT BS root CAs for `s3-*.bs.ch` come from the tenant trust bundle Kubernetes mounts (ConfigMap `pki-ca-bundle`).

### Model policy

Every workspace model the seeder does not declare in `content/models/` (that is,
every model a user built in Workspace → Models) is held to this policy:

| Setting (model editor) | Stored as | Allowed |
|---|---|---|
| Fähigkeiten | `meta.capabilities` | `vision`, `status_updates`, `file_upload`, `usage`, `memory`, `file_context`, `code_interpreter`, `citations`, `builtin_tools`, `web_search` (denied: `image_generation`, `terminal`, `video_generation`) |
| Standardfunktionen | `meta.defaultFeatureIds` | `web_search`, `code_interpreter` (others are dropped) |
| Eingebaute Werkzeuge | `meta.builtinTools` | `time`, `files`, `tasks`, `subagents`, `user_input`, `knowledge`, `code_interpreter`, `memory`, `skills` (denied: `web_search`, `image_generation`, `notes`, `channels`, `automations`, `calendar`, `notifications`, `tools`, `chats`, `users`, `visualizations`, `video_generation`) |

`BUILTIN_TOOL_CATEGORIES` in `kdkp_seeder/janitor/models.py` lists every builtin tool of 0.13.5 (0.13.5 added `send_message` under `subagents` and moved `search_users` out of `chats` into the new category `users`; 0.13.4 added `search_users` under `chats`, `generate_video` under the new category `video_generation` and `render_visualization` under the new category `visualizations`, which is defined in `tools/visualizations.py` and so is not in `tools/builtin.py`; 0.12.5 added `display_file`, offered with the `files` tools and in the `knowledge` branches, so both categories name it; 0.13.0 added `create_tool` under the new category `tools`) under the category
that switches it, so the policy names each tool. `view_file` and `view_note` are also offered under
`knowledge` when the model has attached knowledge with file or note items; the `knowledge`
category therefore allows them next to `files` and `notes` (the user's own access still applies). Three tools have no model switch
(`BUILTIN_TOOLS_OUTSIDE_MODEL_POLICY`): `search_tools` and `call_tool` follow the instance-wide tool
search setting (pinned off in `configs/chats.json`), `play_animation` is the voice-avatar animation
and needs uploaded avatar files. The `web_search` capability and default feature stay allowed: they
are the chat's Websuche switch, which `web_search_rewrite_tool` (the `web-suche` models) runs on.
Open WebUI's own `search_web`/`fetch_url` additionally need the builtin category `web_search`, which
is denied. `tools` (`create_tool`, 0.13.0) is denied: it is offered to admins and to users with `workspace.tools` (`utils/tools.py`), which `configs/permissions.json` withholds, but the category is on by default and a later grant of that permission would let the model write tool code. Every seeded model sets `builtinTools.tools: false` too. Decision 2026-11-20 (0.13.4): `chats` is denied, not allowed as before, because it then included `search_users` (name and email of every user); user-made models lose `search_chats` and `view_chat` too, and the janitor switches them off on models that have them on. 0.13.5 moved `search_users` into its own category `users`; decision 2026-12-04: `users` is denied too, `chats` stays denied. `send_message` (0.13.5, saved chats only) belongs to `subagents`, which stays allowed. `visualizations` (`render_visualization`) renders model-written HTML/JS in the chat while the CSP is report-only, so it is denied (revisit after a benchmark); `video_generation` is denied as a builtin category and as a capability (`generate_video` needs both, `utils/tools.py`), although `ENABLE_VIDEO_GENERATION` is off. Seeded models set `builtinTools.chats`, `users`, `visualizations` and `video_generation` and `capabilities.video_generation` to `false`. `skills` is allowed: `update_skill_files` needs write access to the skill and
`create_skill` the `workspace.skills` permission, which only knowledge admins have (`groups/permissions.json`).

`defaultFeatureIds` follows 0.12.3: a model without the key inherits `DEFAULT_MODEL_METADATA`
(`utils/models.py`), and only a stored `[]` switches inherited features off. The janitor reads
`/api/v1/configs/models`; when the instance defaults name a denied feature it writes the narrowed
list (possibly `[]`) instead of dropping the key. `builtinTools` is inherited as a whole, and only by a model without the key (not
merged per key like capabilities), so the janitor starts from the instance default's dict before
applying its denials; otherwise a default `memory: false` would turn back on.

Every change is written with the commit message `janitor: model policy (...)`, which is what the
model's version history shows.

Allowed settings stay as the user chose them; everything else is switched off.
Open WebUI treats a missing key as enabled, so the janitor writes `false`
explicitly for each denied key it knows (`DENIED_CAPABILITIES`,
`DENIED_BUILTIN_TOOLS` in `kdkp_seeder/janitor/models.py`). **On an Open WebUI upgrade, replace
`tests/data/builtin_tools.txt` with the recon's `builtin-tools-<TO>.txt`**: the test fails for each
tool the policy does not name, and the model editor shows the new categories or capabilities to add
to those lists: a new
category is enabled by default on every model until it is listed there. Sharing,
parameters and everything else on the model is left untouched.

### Skills and deleted users under BYPASS_ADMIN_ACCESS_CONTROL=False

Since 0.12 `DELETE /api/v1/skills/id/{id}/delete` lets an admin delete another user's skill only
with `BYPASS_ADMIN_ACCESS_CONTROL` on (`routers/skills.py`); UAT runs with it off. The owner is
gone, so on a 401 or 403 the janitor deletes the skill by SQL: its grants, its `skill_history`
rows and the row (skill files are JSON inside the row). Every other resource type still goes
through the API, which accepts an admin by role.

The seeder side of the same rule: updating a skill (`POST /api/v1/skills/id/{id}/update`) needs
the owner, a write grant, or an admin with `BYPASS_ADMIN_ACCESS_CONTROL` on (`routers/skills.py`;
0.11 let any admin). If the seeder key's user does not own a seeded skill (the key was replaced, or
a skill made in the UI was adopted by name), every content change fails in UAT. The seeder logs one
`ERROR skills <file> skill '<id>' is owned by user <id> (<name>) ...` per skill and exits 1; it never
writes SQL. Remedies, no seeder change needed: use the API key of the owning admin, let the owner
share the skill with write access to the key's user, or delete the skill so the next sync recreates it.
Creating skills is not affected. Unchanged skills are not written at all, so only a real content
change shows the error.

With a non-owner admin key under `BYPASS_ADMIN_ACCESS_CONTROL=False`, tools and models can look
changed on every run (the GET hides content or params the key may not read) and the seeder reports
"updated" each time. The server ignores identical content, so no history row is added and the
history does not grow.

### Upstream upgrade checklist (seeder and janitor)

* Every endpoint in `kdkp_seeder/` (`owui_api.py`, `seeding.py`, `janitor/`, `reindex.py`) (paths, methods, form fields, response shape):
  `routers/{models,tools,functions,skills,prompts,configs,tasks,chats,users,auths,evaluations (feedbacks only since 0.13.5),
  audio/__init__,files,knowledge,notes,folders,channels,calendar}.py`. The calendar router is
  mounted at `/api/v1/calendars`.
* Config forms declared in `content/configs/`: the keys exist in the live `GET`, and the `POST`
  accepts the echoed form from an API key (MFA fields on `admin`).
* `tests/data/builtin_tools.txt`, the capability list in `Capabilities.svelte` and the
  `builtinTools` categories in `BuiltinTools.svelte` against `ALLOWED_*` / `DENIED_*`.
* New tables that reference users, files or knowledge (migration list): the file and vector scans
  read every text and JSON column, so they are covered; check `DELETED_USER_*` and the report.
  Checked at 0.13.3 (`comment`, `comment_reaction`, `notification`, `chat_view_state`, `auth_session`; the
  rest of the migrations are indexes and `tool.is_active`): their text and JSON columns (`comment.content`,
  `notification.data`, `chat_view_state.state`, `auth_session.data`) are scanned like all others, so a file id
  named in a comment still keeps the file; none holds a file reference of its own. What deletion of a chat,
  user or resource removes there (`models/chats.py` `delete_chat_by_id`, `models/skills.py`
  `delete_skill_by_id`, `models/users.py` `delete_user_by_id`) the janitor's SQL paths mirror (`db.py`
  `delete_resource_comments`, `CHAT_CHILD_TABLES`, `DELETED_USER_SQL`); `tests/seeder/janitor/test_0130_tables_pg.py`.
  Comments exist on models, knowledge, prompts, skills, tools, notes and chats (`utils/comments.py`
  `resource_models`). The janitor deletes by SQL chats and skills (comments, reactions, notifications) and a deleted
  user's automations (their notifications and those of their runs, as `models/automations.py` does); the rest goes
  through the API. The step `clean_comment_orphans` (`retention.py`) sweeps what a deletion left behind: comments,
  reactions and notifications of a chat, skill or automation that is gone, and `chat_view_state` rows of a gone chat
  (batches of 1000, at most `MAX_DELETE` per table and run, counted only in a dry run).
* 0.13.5 (checked 2026-12-04, see `ai-model-evaluation-results/open-webui/upgrades/v0.13.5.md`): migration `5e7a2c9d4b13` moves every chat's `history.messages` out of
  `chat.chat` into `chat_message` rows (`content`, `files`, `sources`, `embeds`, `meta`, `output`, `data`: JSON columns). The file and
  vector scans read every text and JSON column, so a file or knowledge id named in a message still keeps its file; the
  `chat.chat` blob no longer holds any. `chat_message` is still deleted with its chat (`CHAT_CHILD_TABLES`).
  Migration `b7d4f1a2c960`: `resource_tag` (see above) and `note.folder_id` (a text column, scanned like all others; the notes
  themselves are deleted through the API). `folder_view_state` (`d2f86c0b41ae`, `user_id`, `folder_id`, `state` JSON) is scanned, and holds
  per-user view settings, no file reference of its own; `DELETE /api/v1/folders/{id}` removes the rows, and the janitor's orphan sweep and
  deleted-user step remove what is left of a gone folder or user. `c4e1a7d93b20` only renames access grants of type `terminal` to `machine`.
  `DELETE /api/v1/notes/{id}/delete` (0.13.5) removes the note and then looks up its internal chats with json operators over every
  chat's `meta`; a `meta` holding `\u0000` makes that fail with 400 although the note is gone (`DELETE` of a folder with contents is
  treated the same). The janitor counts a note or folder of a deleted user whose row is gone as deleted, and the step
  `clean_note_chat_orphans` (`retention.py`) deletes internal chats (`meta.internal` and `meta.type` `note`) whose `meta.note_id` names no
  note, found with json operators or, for a `meta` they refuse, with patterns. A deleted user's automations also lose their `access_grant`
  rows (`Automations.delete`), and the orphan sweep removes grants of a gone automation.
  `tests/e2e/seeder/e2e.py` creates chats through the API of the version under test (their files live in `chat_message`) and checks that a file
  they name survives while an unreferenced one goes.
* The follow-up, title, tags and query defaults in `config.py` against `configs/tasks.json`.
* `configs/retrieval.json` sets the upload limits (the extracted text has its own limit, `DCC_RAG_MAX_CHARS`, docs/image.md): `FILE_MAX_SIZE` (50 MB per file, chat and knowledge uploads), `KNOWLEDGE_MAX_FILE_SIZE` (50 MB per file in a knowledge base), `KNOWLEDGE_MAX_FILE_COUNT` (1000 files per knowledge base) and `KNOWLEDGE_MAX_UPLOAD_COUNT` (50 files per upload), Open WebUI 0.13. All are persistent config (`rag.file.max_size`, `knowledge.*`): the env vars (`RAG_FILE_MAX_SIZE` in helm, too) only seed an empty database, so the seeder is what keeps them set. Without `FILE_MAX_SIZE` the database had no size limit although helm sets `RAG_FILE_MAX_SIZE=50`: on 2026-11-20 a 272 MB text upload was accepted and its processing ran the pod out of its 8 GiB.
* `configs/retrieval.json` `RAG_TEMPLATE` is upstream's `DEFAULT_RAG_TEMPLATE` (0.12.3) plus one guideline (ask with
  `ask_user` when the answer depends on what matters to the user): compare it with the new default and carry the line over.
* `reindex.py`: `process/file` without `collection_name` still runs the loader (and still skips an existing
  `file-<id>`, else step 1 is merely redundant); `knowledge/<id>/file/update` still deletes the file's chunks and
  copies `file-<id>`; the tables `knowledge_file`, `file` and `document_chunk` keep their columns.
* Notes: attachments still show up as a file id in a text or JSON column of `note` (0.12.5 moved them from `data.files` into `data.pages`; `models/notes.py` `get_content_files`). The janitor e2e creates one of each style.
* Chat retention: since 0.12.5 a folder move (`models/chats.py` `update_chat_folder_id_by_id`) no longer sets `chat.updated_at`, so moving a chat into a folder does not postpone its deletion; the retention e2e checks the date stays. The chat DELETE route (`routers/chats.py`, `delete_chat_by_id`) still deletes only
  what `CHAT_CHILD_TABLES`, `automation_run`, internal children (`meta.internal`, `meta.parent_chat_id`)
  and orphaned tags cover; `chat.updated_at` still changes on use; `feedback.updated_at` still exists.
* Sharing: does a save still ignore `access_grants` and create still apply them? Probe with a throwaway
  resource of each type (create with `user:*` read, then update with `access_grants: []`, read the grants
  back). The access endpoints must keep their path and body.
* Anything gated on a config the seeder does not set, for the tool servers: `main.py` `chat_completion`
  drops only the browser's own `tool_servers` (Direct Integrations, `direct.integrations.enable`); admin servers
  reach the chat as `server:mcp:<id>` tool ids (`utils/tools.py`, `ENABLE_TOOL_SERVERS`). Check
  `GET /api/v1/tools/` as a normal user lists them.
* Request params: `merge_model_params` lets a request's `custom_params` override the model's (a user can
  turn thinking on for `bebbi-bot`, 0.12.3 and 0.12.4 alike; the server never filtered request params).
* Slim: `POST /retrieval/embedding/update` answers 400 when `RAG_EMBEDDING_ENGINE` is unset, and the retrieval
  config 400s on a local reranking model. The seeder prints a hint (`SLIM_HINT`); the deployment sets the engine.
* Run `tests/e2e/seeder/e2e.py` (below) twice: once with `BYPASS_ADMIN_ACCESS_CONTROL=True`, once with `False`.

### Group permissions (knowledge admins)

`content/groups/permissions.json` maps a group name to permissions. The seeder deep-merges them into the group's own permissions through `/api/v1/groups/id/<id>/update`, so rights it does not list stay as they are, and members, parent and data are never touched. Nothing is written when the merge changes nothing. Groups are matched by exact name, the way Open WebUI matches OAuth group claims. A missing group is created with that exact name (OAuth matches by exact name only), so the first login of a member joins it instead of creating a duplicate. Two groups with the same name make the run fail rather than guess.

The file sets the declared keys on every rollout; rights someone set by hand in the Admin UI but did not declare stay as they are. To switch a declared right off, set it to `false` in the file, not in the UI (the next rollout would set it back). Members of `AP_PD-StatA_OpenWebUi-KnowledgeAdmin` get `workspace.models` (create and edit models), `workspace.models_hidden` (pick the hidden provider base models as base model; Open WebUI 0.12.4, «Hidden Models», replaces `image/build/patch-base-model-picker.py`; 0.12.3 stores the key and ignores it) and `sharing.models` (share them with users and groups). `sharing.public_models` stays off, and `configs/permissions.json` keeps `workspace.models` off for everyone else.

They also get `workspace.skills` (create and edit skills in Workspace → Skills, for example a «Checkliste:» skill for their department) and `sharing.skills` (share a skill with users and groups). `sharing.public_skills` stays off, so a knowledge admin cannot share a skill with every user; canton-wide skills still come from `content/skills/` through review. `configs/permissions.json` pins all three off for everyone else (they are off upstream too). Two side effects of `workspace.skills`: the builtin `create_skill` tool is offered to knowledge admins in the chat (`utils/tools.py`), so the model can write a skill when they ask for one, and `update_skill_files` can change skills they have write access to. Import and export of skill packages (`workspace.skills_import`, `skills_export`) stay off.

Since 2026-12-09 the file lists the knowledge admins' full set of rights, copied from the earlier group `GG-PD-StatA-OpenWebUi-KnowledgeAdmin`, whose rights beyond the ones above had been set by hand in the Admin UI. The new group, created by the seeder, lacked them. The most important are `workspace.knowledge` and `sharing.knowledge` (create and share Wissensspeicher; off by default) and `workspace.prompts`. Open WebUI combines a user's rights from the defaults and all their groups, and a `true` anywhere wins. So the `false` entries take nothing away, and the `true` entries also give knowledge admins rights that `configs/permissions.json` and the `USER_PERMISSIONS_*` variables of the deployment withhold from everyone else, as the old group did: `chat.share`, `chat.valves` and `chat.params`.

### End-to-end check

`tests/e2e/seeder/` holds a Compose stack (Open WebUI slim, Postgres with pgvector, an S3 API) and
`e2e.py`: `seed` runs the seeder twice and compares every live resource with `content/`;
`janitor` builds data for every deletion path (including files attached to a note page and to a legacy note), runs a dry run and a real run and checks what
went and what stayed; `retention` checks the notice mails (caught by a Mailpit container) and the
deletion two weeks later. The commands are in the script's docstring. The stack defaults to upstream
`v0.12.5-slim` (Python 3.12); for 0.12.3 set `OWUI_IMAGE=ghcr.io/open-webui/open-webui:v0.12.3-slim` and
`OWUI_PYSITE=/usr/local/lib/python3.11/site-packages`. The office tools need our image
(`compose.image.yml`, `OWUI_IMAGE_UNDER_TEST`): on plain slim their create answers 400 (`kdkp_office`).
`llm_stub.py` logs every chat request body (`CHAT-REQUEST ...`), so a test can read what reaches the model.
`base_model_picker.py` drives a browser against our built image (`OWUI_IMAGE`) and checks that knowledge admins can pick hidden base models and users cannot see them in chat. Run it against the new image before rollout.

### Running it locally

```bash
docker run --rm --entrypoint python3 \
  -e OWUI_BASE_URL=http://host.docker.internal:8080 -e OWUI_API_KEY=sk-... \
  -e DATABASE_URL=postgresql://user:pass@host/db \
  -e S3_BUCKET_NAME=... -e S3_ENDPOINT_URL=... -e S3_ACCESS_KEY_ID=... -e S3_SECRET_ACCESS_KEY=... \
  open-webui-seeder /app/janitor.py   # DRY_RUN=false to apply
```
