# kdkp-open-web-ui

Bebbi Bot, Kanton Basel-Stadt's Open WebUI: a patched upstream image plus a seeder image that pushes our plugins, models, prompts and config into it. Layout, docs index and commands: [README.md](README.md). `mise run ci` is what CI runs; run it before every PR.

Code, comments and docs are English. Text a user sees (chat messages, mails, plugin descriptions, model names) is German.

## Patching Open WebUI (`image/site-packages/`)

We change upstream only through import hooks, never by editing its files.

- Register a hook as one `Hook` row in `HOOKS` in `sitecustomize.py` (name, `DCC_ENABLE_*` flag and default, the Open WebUI module it patches, installer, `after=` for order) plus one line in the module docstring. Read flags with `dcc_hooks.switch`, log through `dcc_hooks.hook_logger`.
- A wrapper takes `*args, **kwargs`, reads arguments by name with `dcc_hooks.arguments_of`, and checks the shape of what the original returns inside its `try`; on anything unexpected it returns the original result. Upstream adds parameters between releases, and a fixed signature then fails every chat.
- Every hook logs `[PostImport] hook _install_<name> ... installed` or `FAILED`. In production a failed hook leaves Open WebUI running without it; `DCC_HOOKS_STRICT=True` (set in `.github/workflows/image-e2e.yml`) stops the server instead. A new hook on a module Open WebUI imports at startup goes into that workflow's list.
- Unit tests in `tests/image/` run against stub `open_webui` modules, so they prove our logic, not the fit with upstream. Read the upstream function you wrap (https://github.com/open-webui/, at the tag in `image/Dockerfile`).
- Each feature has a page in `docs/`; update it in the same change.

## Plugins, models, prompts (`seeder/content/`)

[seeder/README.md](seeder/README.md) is the contract: frontmatter keys, ids, valves (`"${ENV}"` placeholders), `global:`, `requires_env:`, models JSON. Read the section for the resource type before adding one.

- Plugins run inside Open WebUI on Python 3.12 and import `open_webui` at runtime. ruff and ty check `seeder/content/` (except the Deep Research copies), but only the tests in `tests/seeder/content/` (loaded via `tests/tool_loader.py`) exercise behaviour. Each new tool or function gets one.
- Shared code for the office tools belongs in `image/site-packages/kdkp_office/`, which the image ships; the tools import it. A tool that imports a new helper needs an image with that helper before the seeder ships the tool.
- `functions/bebbi_deep_research*.py` are copies of `pipe/` in DCC-BS/bebbi-deep-research, pinned to a commit. Change them there, then `uv run python scripts/sync_deep_research.py update --ref <commit>`; CI fails when a copy differs from its pinned commit.

## Janitor (`seeder/kdkp_seeder/janitor/`)

It deletes user data on every stage (`janitor.dryRun: false`). A new delete path:

- reads "owner row is gone" only after `run.implausible()` has passed (it runs once, before the first step);
- deletes at most `config.MAX_DELETE` units per run and logs what it skips;
- prints every deletion with `_dry()`, and runs as its own step in `run.py` so one failure leaves the others running.

Its SQL targets Open WebUI's private schema. Run new SQL once against the e2e stack's Postgres (`tests/e2e/seeder/compose.yml`, `127.0.0.1:18141`, user/password/db `owui`) inside a transaction you roll back.

## Releases

A merge to `main` that touches `seeder/` builds the seeder image; the Open WebUI image is built by hand (Actions → Build & Push to GHCR, with the upstream tag). Both push an immutable tag (`<version>-slim-<YYYYMMDDHHMM>-<sha7>` / `<YYYYMMDDHHMM>-<sha7>`). The run summary prints the `tag@sha256` line that goes into the private deployment repository ([docs/image.md](docs/image.md)).

Open WebUI upgrades: the `/owui-upgrade` skill in the internal sibling repository `bebbibot-internal` (`.claude/skills/owui-upgrade`).
