# Bebbi Bot

Docker layer around Open WebUI (https://github.com/open-webui/open-webui).

The repo builds these images:

- `ghcr.io/dcc-bs/open-webui:<version>-slim`. The patched Open WebUI image (this README), built on upstream's slim image. Built by `.github/workflows/build-and-push.yml` on manual dispatch with a plain Open WebUI release tag such as `v0.13.5`, which also builds the seeder. See [docs/image.md](docs/image.md#slim-base-image).
- `ghcr.io/dcc-bs/open-webui-seeder`. The ArgoCD PostSync Job that pushes our functions, tools, skills, prompts, models, tool servers and admin config into Open WebUI. The same image runs the daily janitor CronJob, which deletes dangling files and expired chats, sends the governance manager's reminders and enforces the model policy. Built by `.github/workflows/build-seeder.yml` on every merge to `main` that touches `seeder/`, or on manual dispatch. See [seeder/README.md](seeder/README.md).
- `ghcr.io/dcc-bs/open-webui-sandbox-{web,wisp,pkgproxy}`. The services of the Linux sandbox: the files of a Linux VM that runs in the user's browser, its network and a read-only package proxy. Built by `.github/workflows/build-sandbox.yml` from `sandbox/` on every merge to `main` that touches it, or on manual dispatch. See [docs/linux-sandbox.md](docs/linux-sandbox.md).

## Repository layout

```text
image/                  Open WebUI image
├── Dockerfile          built with the repository root as context
├── build/              build-time only: Pyodide overlay, base model picker patch
└── site-packages/      copied as it is into the image's site-packages: sitecustomize.py installs the hooks,
                        kdkp_office/ and kdkp_metrics.py serve the seeded tools, bebbi_bot_governance/ the governance page
governance_ui/          governance page (Nuxt), built by image/Dockerfile
sandbox/                Linux sandbox images: web/ (Caddy: VM files, preview relay), wisp/ (the VM's network), pkgproxy/
seeder/                 seeder image: entry points seed.py, janitor.py, reindex.py; their code in kdkp_seeder/
                        (owui_api, seeding, reindex, janitor/ one module per step); content/ (plugins, models, prompts, configs)
assets/                 icons
tests/                  unit tests mirroring image/, seeder/ and benchmarks/; e2e/ against a running stack
scripts/                sync_deep_research.py: checks and updates the Deep Research copies (docs/deep-research.md);
                        check_dr_functions.py: checks that plugin files load on Open WebUI's Python
benchmarks/  docs/
```

`image/site-packages/` has the same layout as in the image, so the hooks import each other by the same names in tests and in production (`pythonpath` in `pyproject.toml`).

## Documentation

| Page                                                   | Covers                                                                                             |
| ------------------------------------------------------ | -------------------------------------------------------------------------------------------------- |
| [docs/image.md](docs/image.md)                         | Slim base image, Docling limits, Firecrawl wait for late content, log redaction, Pyodide package overlay, base model picker patch |
| [docs/office-documents.md](docs/office-documents.md)   | Word, PowerPoint and PDF in the Basel-Stadt layout (`kdkp_office`)                                 |
| [docs/checklists.md](docs/checklists.md)               | Checking uploaded drafts against a checklist (skills `checkliste-*`, prompt `/checkliste-pruefen`) |
| [docs/file-downloads.md](docs/file-downloads.md)       | Download buttons in file chips and the file preview (`image/static/loader.js`)                     |
| [docs/feedback.md](docs/feedback.md)                   | Feedback button: form (`image/static/kdkp/feedback.js`) and route that creates GitHub issues       |
| [docs/tool-metrics.md](docs/tool-metrics.md)           | Tool call metrics (`kdkp_metrics`)                                                                 |
| [docs/csp.md](docs/csp.md)                             | Content Security Policy: report endpoint and rollout                                               |
| [docs/waf-reports.md](docs/waf-reports.md)             | Requests the Airlock WAF blocked: browser reports with Airlock's request id, log line, counter, alert |
| [docs/entra-group-sync.md](docs/entra-group-sync.md)   | Entra ID transitive group sync at login                                                            |
| [docs/governance.md](docs/governance.md)               | Governance manager: declarations, directory, role requests, janitor mails                          |
| [docs/deep-research.md](docs/deep-research.md)         | Bebbi Deep Research integration and delivery endpoint                                              |
| [docs/mcp.md](docs/mcp.md)                             | MCP citation badges, own instructions, retries                                                     |
| [docs/pii-tool-approval.md](docs/pii-tool-approval.md) | Confirmation dialog before tool calls with personal data (GLiNER)                                  |
| [docs/rag-citations.md](docs/rag-citations.md)         | Citations for knowledge, files, web search and sub-agents; retrieval evals                         |
| [docs/linux-sandbox.md](docs/linux-sandbox.md)         | Linux sandbox in the user's browser (unkernel): tool, model, services, deployment; [architecture change](docs/linux-sandbox-architecture.md) |
| [seeder/README.md](seeder/README.md)                   | Seeder, reindex and janitor (seeder image)                                                         |
| [owui-upgrade skill](.claude/skills/owui-upgrade/SKILL.md) | Open WebUI upgrades: the `/owui-upgrade` skill. Its dossiers, the full benchmark runs and our capacity figures are in the private `DCC-BS/ai-model-evaluation-results` repository (`open-webui/`) |

## Development

Tooling follows the [DCC Python coding standards](https://dcc-bs.github.io/documentation/coding/python.html): [mise](https://mise.jdx.dev) pins the tools and runs the tasks, uv manages the environment, ruff lints and formats, ty type-checks, and pre-commit runs the hooks on every commit.

```bash
mise install          # installs uv, syncs the venv and installs the pre-commit hooks
mise run check        # lock check, ruff format + fix, ty
mise run test:unit    # pytest (Open WebUI hooks and seeder)
mise run ci           # what CI runs, without modifying files
mise run docker:build-seeder
mise run docker:build-sandbox  # the three Linux sandbox images (the web image boots Debian in unkernel: slow)
mise run docker:build # the Open WebUI image as open-webui:local; run it locally: docs/deep-research.md#local-stack-with-this-image
mise tasks            # everything else
```

### Updating the Deep Research pipe

`seeder/content/functions/bebbi_deep_research*.py` are copies of `pipe/` in [DCC-BS/bebbi-deep-research](https://github.com/DCC-BS/bebbi-deep-research), pinned to one commit ([docs/deep-research.md](docs/deep-research.md#the-pipe-and-the-word-action-in-the-seeder)). Each published release there has the git tag `v<version>`, and a pull request that changes `pipe/` must bump the version, so every pipe change gets a tag. Nothing syncs automatically: GitHub Actions may not open pull requests in this repository.

1. Find the newest tag and the commit pinned here. `scripts/sync_deep_research.py check` (also in CI) prints the newest tag and the update command when a release is newer than the pinned commit. By hand:

   ```bash
   git ls-remote --tags --refs https://github.com/DCC-BS/bebbi-deep-research 'v*' | sed 's|.*refs/tags/||' | sort -V | tail -n 1
   grep -h '^# source:' seeder/content/functions/bebbi_deep_research*.py
   ```

2. Copy the pipe at that tag and check it:

   ```bash
   uv run python scripts/sync_deep_research.py update --ref <tag>
   uv run python scripts/sync_deep_research.py check
   mise run ci
   ```

3. Commit the two files as `Seeder: Deep Research pipe from bebbi-deep-research <tag>` and open a pull request. After the merge, `build-seeder.yml` builds the seeder image, and `seeder.image.tag` in the private deployment repository needs the new tag.

Deploy the job service image of the same version (private deployment repository) at the same time if the release changed the service contract.

CI (`.github/workflows/ci.yml`) runs on every pull request and push to `main`, and both image builds call it first. It calls the shared workflow of [DCC-BS/ci-workflows](https://github.com/DCC-BS/ci-workflows), which installs the tools of `mise.toml` and runs `mise run ci-check` and `mise run test:unit`. A second job runs what needs a Postgres (the janitor's SQL tests), the slow tests and the checks of the Deep Research copies.

ty checks the shipped code only (`[tool.ty.src]` in `pyproject.toml`). The tests stub Open WebUI modules at runtime, and the plugins under `seeder/content/` only import inside Open WebUI.

## License

Our code is under the MIT License ([LICENSE](LICENSE)). Open WebUI, which the image builds on, is under the Open WebUI License: a BSD 3-Clause license with a clause that forbids changing its branding in deployments with more than 50 users. [NOTICE](NOTICE) lists the parts of this repository that are Open WebUI code and the third-party software in the image; the license texts are in [LICENSES/](LICENSES/) and in `/licenses/` of both images.
