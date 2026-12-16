# Workstreams

Each workstream owns a set of files; two workstreams never edit the same file. Every implementer gets: this file's section for its workstream, the "Every implementer" rules, the dossier path, and the dossier rows it owns. Every reviewer gets the "Reviewer" section and the implementer's branch.

## Every implementer

- Work in your own worktree on branch `upgrade/owui-<TO>-<workstream>`, cut from `main` of its repository. Commit there in small commits; push nothing. The dossier is the main agent's: report into it, leave the file itself alone.
- Upstream source is the blobless clone in the recon dir: `git -C <recon>/owui show <TO>:<path>`, `git -C <recon>/owui diff <FROM> <TO> -- <path>`. Base claims about upstream behaviour on that source, quoted with file and line.
- Work through every item of the README upgrade checklists your workstream lists. Each item ends as **fixed** (commit), **still holds** (with the evidence) or **obsolete** (and the checklist line is updated or removed).
- A surface the upgrade changed that has no test gets one: unit test in the repo's suite, or an e2e check against a local stack. An e2e script asserts its outcomes and exits non-zero on a regression; one that only prints is not evidence.
- Local stacks: Docker Compose under your scratch dir with a project name `owui-<workstream>` and the host port your section gives, so stacks of parallel workstreams do not collide. Test accounts and keys only; nothing from the deployment repository's encrypted secrets. Tear the stack down when done. Anything that runs our seeded tools needs our image (`open-webui:<TO>-kdkp-local`, from the image workstream), not upstream slim; it runs as uid 1001, and a data dir written by another image is read-only to it.
- Model: the local vLLM stack (`docker compose --profile llm up -d` in deep-research-evaluation: Gemma 4 31B NVFP4, TP=2 on both GPUs, gateway `meter:4000`, network `dr-eval`). Shared by all workstreams: start it once, never restart it, ≤3 concurrent requests each. Every stack on `dr-eval` uses network aliases with its workstream in the name (`skills-gateway`, not `gateway` or `open-webui`) and addresses other services by those names: two stacks with the same alias on one network get each other's requests. Check with `getent hosts <name>` inside your container. When the image workstream rebuilds `open-webui:<TO>-kdkp-local`, recreate your stack and discard results from the old build.
- Python packages for containers or mounts go in with `uv pip install --link-mode copy` and stay out of git: uv hardlinks from its cache, so a formatter or pre-commit hook touching such files corrupts every venv on the machine.
- Report back: what changed (commits), each checklist item's outcome, each dossier row's outcome, the evidence commands with their results, and anything left open with why.

## image

Repo bebbi-bot. Owns `image/Dockerfile`, `.github/workflows/build-and-push.yml`, `mise.toml` (version default), `LICENSE`, `NOTICE`, `LICENSES/`, `image/site-packages/`, `image/build/`, `image/static/`, their tests, `README.md` and `docs/` except `docs/deep-research.md`. Host port 18130.

Checklists: every section that `git grep -n -iE "^#+ .*upgrade" -- docs ':!docs/deep-research.md'` prints, the "When updating the base image" paragraph of "Base model picker" in `docs/image.md`, plus every runtime hook in `HOOKS` in `image/site-packages/sitecustomize.py` (its target module and the functions it wraps must still exist with the same signature at TO, and the values passed in must keep their shape: read the call sites at TO, since a dict or item that changes its keys passes a signature check. 0.12.5 kept `execute_tool_call`'s signature but passed the Responses-style `{name, call_id, arguments}` item instead of `{id, function}`). Pyodide overlay: compare the manifest's `upstream_bundle` entries with TO's `scripts/prepare-pyodide.js`; slim still ships no wheels, so the manifest only shrinks if that changes. Each patch to the built frontend must fail the build when its pattern stops matching; verify that in a browser (Playwright) as the affected role, not only by grepping the bundle.

License (the dossier's License section):
- Replace `LICENSES/Open-WebUI.txt` and `LICENSES/Open-WebUI-LICENSE_HISTORY.txt` with TO's `LICENSE` and `LICENSE_HISTORY`, byte for byte.
- A non-empty `license.diff` is the user's decision first: report the changed terms and wait for the dossier's Decisions before touching anything they cover.
- `NOTICE` names every file that holds code or text taken from Open WebUI. Find them with `git grep -lE "verbatim|copied from|of Open WebUI v[0-9]" -- image seeder tests scripts`, add what the seeder workstream reports, and list each in `NOTICE`. A copy refreshed to TO keeps its upstream path and version in the file.
- Branding is a license term: Open WebUI's name, logo and favicon reach the user as upstream ships them. A patch, static file or setting that changes one of them is a finding for the user (the license allows it only up to 50 users or with upstream's written permission).

Evidence:
- `mise run ci` green.
- `docker build --build-arg OPEN_WEBUI_VERSION=<TO> -f image/Dockerfile -t open-webui:<TO>-kdkp-local .` succeeds.
- The built image starts against Postgres+pgvector and MinIO S3 with our production-shaped env (`DATA_DIR`, `STORAGE_PROVIDER=s3`, `VECTOR_DB=pgvector`, the `DCC_*` hooks), `/health` is 200, and the startup log shows every hook's install line and no import error.
- S3 round trip from the `docs/image.md` checklist, done against that container.
- Pyodide verification script from `docs/image.md`, run against the image.
- `diff <(git -C <recon>/owui show <TO>:LICENSE) LICENSES/Open-WebUI.txt` and the same for `LICENSE_HISTORY` print nothing.
- `docker run --rm --entrypoint ls open-webui:<TO>-kdkp-local /licenses` lists `NOTICE`, `Open-WebUI.txt`, `Open-WebUI-LICENSE_HISTORY.txt` and `bebbi-bot-LICENSE`.
- Every file the `git grep` of the License checklist prints is named in `NOTICE`.

## seeder

Repo bebbi-bot. Owns `seeder/` (script, janitor, Dockerfile, README, all of `content/`) and `tests/seeder/test_seed.py`, `tests/seeder/janitor/`, and the tests of the seeded tools and functions. Host port 18131.

Checklists: `seeder/README.md` sections on the seeder, the janitor and the model policy, and every endpoint `seeder/kdkp_seeder/` (seeding, janitor) calls: same path, method, request form and response shape at TO (`routers/*.py`, `models/*.py` forms). Also:
- config keys in `content/configs/*.json` against TO's config paths (new keys, renamed keys, keys that moved);
- `content/configs/models.json`: builtin tools, capabilities, default features, attached skills against TO's model schema and builtin tool list (`builtin-tools.diff`); the janitor's model policy (allowed capabilities and builtin tools) must name every builtin tool at TO explicitly, allowed or not;
- janitor SQL against TO's schema (`migrations.txt`): tables or JSON columns that now reference files, knowledge or users (history tables, snapshots) must be part of the "still referenced" check or explicitly ruled out;
- seeded tools and functions against TO's plugin interface (`__event_emitter__`, `__files__`, `__metadata__`, valves, `__user__`) and the saved message fields they read (`usage`, `sources`, `files`): 0.12.5 saves `usage = {"incomplete": true}` for a cut-off reply;
- changelog rows about the chat UI with seeded models (model switch, default tools and features) are checked in a browser as a user against the seeded local stack, not through the API, which takes `tool_ids` and `features` explicitly. At 0.12.5 a model's default tools show in the "Available Tools" count next to the input, not as switches under Integrations → Tools.
- texts in `content/` taken or adapted from Open WebUI's defaults (the task prompt templates in `content/configs/tasks.json`): report each new or re-synced one, so the image workstream lists it in `NOTICE`.

Evidence:
- `mise run ci` green.
- Seeder run twice against a local TO stack (upstream `<TO>-slim` image, Postgres+pgvector): first run creates everything, second run is a no-op; GET every seeded resource back and diff against `content/`.
- Janitor with `DRY_RUN=true` and then for real against that stack after creating test data that covers every deletion path it has (deleted chat with file, temporary chat, abandoned upload, deleted user, orphan embedding, orphan S3 object, a user model violating the policy, and a referenced file that must survive).
- The seeder image (`mise run docker:build-seeder`) holds the same four files in `/licenses/` as the Open WebUI image.

## helm

The private deployment repository (`$K8S_VALUES` is its `apps/ki-app-openweb-ui`). Owns `apps/ki-app-openweb-ui/` (`Chart.yaml`, `Chart.lock`, `charts/`, `values.yaml`, `test.yaml`, `uat.yaml`, `templates/`, `README.md`). No host port.

Checklists: the dossier's "New settings" and "Our settings upstream no longer reads" tables; the subchart diff between the current and target chart version (`helm pull --untar` both, diff `values.yaml` and `templates/`), including what the chart now renders by default that we must turn off or override; the rollout constraints in `changelog-changed.md` (DB migrations, rolling updates across versions, Redis/websocket compatibility between versions) turned into a concrete upgrade procedure in the app README, which the dossier's Rollout section links. Two facts the procedure must respect:
- Open WebUI runs alembic at import in every process, with no lock (`config.py` `run_migrations`). A release with migrations rolls out with `replicaCount: 1` and `Recreate` first (commit A), then the normal replica count and RollingUpdate (commit B).
- Every stage auto-syncs with selfHeal (`argocd/appset-*.yaml` base `syncPolicy.automated`), whatever `argo.json` says; a manual `kubectl scale` is reverted unless the Application's sync policy is paused first.

Proposed values go in their own commit (`settings proposed in dossier`), so the user can drop or change them before merge. Image and seeder tags point at the tags the image workflow will produce for TO.

Evidence:
- `helm dependency build` and `helm lint` for the app.
- `helm template` for test and uat, before and after, and the rendered diff reviewed line by line (every changed line explained in the report).
- `bash yamllint-all.sh` (the file is not executable) no worse than on the base: it fails on main with pre-existing errors, so compare the error and warning lists of both.

## skills

Repo bebbi-bot. Owns `benchmarks/skills/` and `benchmarks/office_edit/`; findings go in their READMEs, the run files in `$AI_EVAL_RESULTS_DIR/open-webui/<date>-owui-<TO>/` (its README names the layout). Re-run both live (README "Running"), extend `benchmarks/skills/scenarios.py` with scenarios for any new skill or tool-search behaviour in the changelog, and compare with the previous results table. Proposes changes to `seeder/content/skills/` and models in the report; the seeder workstream or a follow-up applies them. Host port 18132.

Questions the benchmark answers for the production model (Gemma 4 31B NVFP4 via vLLM; endpoint and key from the user, never from the encrypted secrets):
- With the skills builtin tools at TO, does the model find and load the right skill when the request needs one, and leave skills alone when it does not?
- Do attached skills, picked skills and skill-file reads (preview, paging, grep, supporting files) reach the model and change its answer the way the skill says?
- Which of our seeded tools' guidance (tool descriptions, the `dokumente-*` skills, the `office_edit_hint` filter) is better as a skill, and does that score at least as well on `benchmarks/office_edit`?
- Any new builtin tool the model is offered (tool search, skill creation) — does it help or distract this model? Recommend enable/disable per tool.

Evidence: the benchmark's `report.md` with at least 3 runs per scenario against the real model, committed results summary in the benchmark README (as office_edit does). If the model endpoint is unreachable, ship the benchmark with a mock-model smoke run and mark the live run open.

## dr

Repo bebbi-deep-research (plus `docs/deep-research.md` of bebbi-bot, edited in this workstream's report as a proposed patch). Owns `pipe/`, `src/`, `docker/`, `docker-compose*.yml`, `scripts/`, `tests/`, `docs/`. Host port: its compose default (3000).

Checklists: bebbi-bot `docs/deep-research.md` "Upstream upgrade checklist" and bebbi-deep-research `docs/integration.md` section 7. Every item re-verified at TO; access-control changes in `access-checks.txt` checked against every call the job service makes with its admin key.

Evidence: the local compose stack moved to TO, `scripts/e2e_owui.py` daytime run and night run delivered, checked as the README describes (badges, source list, Word download as a normal user, state after reload); unit and integration tests green.

## Reviewer

Review branch `upgrade/owui-<TO>-<workstream>` against its base. You report; you do not edit.

- Re-run the workstream's evidence commands yourself. A claim you cannot reproduce is a finding.
- Check every dossier row and checklist item the workstream owns has an outcome backed by evidence.
- Hunt for upstream changes in the recon (`changelog.md`, `routers-stat.txt`, `env-added.txt`, `builtin-tools.diff`, `migrations.txt`) that touch the workstream's files or surfaces and that the implementer did not address.
- Check new tests fail without the change they guard (revert it locally, run, restore).
- Report findings ranked by severity: file:line, the concrete failure scenario, the fix you suggest. Say explicitly when you found nothing.
