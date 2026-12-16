---
name: owui-upgrade
description: Upgrade Bebbi Bot to a new Open WebUI release across the image, seeder/janitor, helm config, skills and deep research repos.
disable-model-invocation: true
argument-hint: "<target tag, e.g. v0.12.3>"
---

# Open WebUI upgrade

Moves Bebbi Bot from the Open WebUI tag it runs today (FROM) to a target tag (TO, from the argument). The work spans five repos. Each owns its own upgrade checklist, and this skill sequences them; it does not repeat them.

| Repo | Where | Owns |
|---|---|---|
| bebbi-bot | this repository | patched slim image, seeder, janitor, tools/skills/models content, benchmarks, this skill |
| private deployment repository | `$K8S_VALUES`, its `apps/ki-app-openweb-ui` folder | helm values per stage, chart version, rollout |
| bebbi-deep-research | `../bebbi-deep-research` | deep-research pipe and job service, local e2e stack |
| deep-research-evaluation | `../deep-research-evaluation` | DR quality evaluation (only if the pipe's behaviour changes) |
| ai-model-evaluation-results (private) | `$AI_EVAL_RESULTS_DIR` | the dossiers (`open-webui/upgrades/`), benchmark runs, capacity measurements |

Ask the user for a path that is unset or missing before step 1; the recon and the helm workstream need `$K8S_VALUES`, the dossier needs `$AI_EVAL_RESULTS_DIR`.

The leading words: the **dossier** is the one file that records this upgrade (`$AI_EVAL_RESULTS_DIR/open-webui/upgrades/<TO>.md`: it holds replica counts and rollout details, so it stays out of this public repository); a **workstream** is one independently shippable slice of the work, given to one implementer agent and then one reviewer agent; **evidence** is a command output, log line, test run or rendered diff that proves a claim. A claim without evidence stays open in the dossier.

## Steps

### 1. Recon

FROM is the `ARG OPEN_WEBUI_VERSION` default in `image/Dockerfile`. Run, with a scratch dir outside the repos:

```bash
.claude/skills/owui-upgrade/scripts/upstream-recon.sh FROM TO <scratch>/recon
```

It writes the changelog slice, env vars added/removed with defaults, the vars our helm values set that upstream no longer reads, `USE_SLIM` gates, admin-access checks, builtin tool names, new DB migrations, dependency and API-surface diffs, upstream's license changes, and matching helm chart versions. The file list is in the script header.

Done when the recon dir exists and `env-added.txt`, `changelog-changed.md`, `builtin-tools.diff`, `migrations.txt` and `license.diff` have been read in full.

### 2. Dossier

Copy [dossier-template.md](dossier-template.md) to `$AI_EVAL_RESULTS_DIR/open-webui/upgrades/<TO>.md`, on a branch of that repository, and fill its triage sections from the recon:

- every entry under a `### Changed` heading, and every Added/Fixed entry that touches a surface listed in the template, classified **act / verify / n.a.** with one line of reason;
- every line of `env-added.txt` classified **set (value) / default ok / n.a.**;
- every line of `ours-not-upstream.txt` explained (our hook, a library var, or dead and to be removed);
- `license.diff` recorded in the License section: empty, or each changed term as a Decision for the user. Changed terms decide what we may redistribute and rebrand, so the user answers them before any workstream starts.

Done when nothing in those three lists is unclassified and the License section has its `license.diff` row filled. Settings marked **set** need the user's sign-off before the helm workstream applies them; show the table and ask.

### 3. Workstreams

[workstreams.md](workstreams.md) defines the standing workstreams, their file ownership, the README checklists they must work through, and the evidence each must return. Add a workstream to the dossier for any **act** item that fits none of them.

Dispatch one implementer per workstream (model `sonnet`, effort `medium`) in the background, each in its own git worktree and branch `upgrade/owui-<TO>-<workstream>`, with the brief from workstreams.md plus the dossier rows it owns. Workstreams that only need the upstream image start right away; the ones that need our patched image wait for the image workstream's local build. When an implementer finishes, dispatch a reviewer (same model and effort) on its branch with the reviewer brief in workstreams.md.

Done when every workstream has an implementer report and a reviewer report, and every reviewer finding is fixed or rejected with a reason in the dossier.

### 4. Verify

The main agent verifies; it does not take agent reports on trust. For each workstream, re-run its evidence commands yourself (workstreams.md lists them) on its branch, and read its diff. Any surface the upgrade changed that no test covers gets a new automated test before sign-off, in the workstream's repo.

Done when every evidence item in the dossier is marked with the command you ran and its result.

### 5. Ship

Follow the dossier's rollout section: images first (patched image and seeder), then the deployment repository to test, then uat, then prod via the stage tags in `argo.json`. The dossier goes to the results repository as its own pull request. Pushing, PRs, tags and syncs are outward-facing: confirm each with the user.

Done when the dossier's rollout table shows each stage with its date and the smoke result.

### 6. Feed back

Anything this run had to discover that the next run should know goes into its single source of truth: a README upgrade checklist, workstreams.md, the recon script, or the dossier template. Keep the dossier as the record of this upgrade only.
