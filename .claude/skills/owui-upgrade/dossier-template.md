# Open WebUI FROM → TO

Recon: `upstream-recon.sh FROM TO` on YYYY-MM-DD. Chart: <current> → <target> (`chart-versions.txt`).

## Surfaces we depend on

Changelog entries touching any of these get classified, whatever their heading:
slim gates and storage · DB migrations and rolling updates · Redis/websocket · admin and chat access control · chats/messages/files API (deep-research delivery) · pipes, event emitters, `output` vs `content`, sources · tools, functions, builtin tools, tool servers · skills · models API and model config · seeder-used endpoints (functions, tools, skills, prompts, models, configs, tool servers) · OAuth/Entra · Docling and retrieval loaders · Pyodide and code interpreter · built frontend patches (base model picker) · markup that `image/static/loader.js` reads (file chip, file preview header; docs/file-downloads.md) · what `image/static/kdkp/feedback.js` relies on (`localStorage.token`, `dark` class on `<html>`, the route in front of the single-page app; docs/feedback.md) · what the WAF reports of `image/static/loader.js` rely on (`app.html` loads `loader.js` before the app, API calls and uploads go through `fetch`, `localStorage.token`, `get_current_user`; docs/waf-reports.md) · task generation (titles, tags, follow-ups) · web search and loaders · the markdown-it-py version the base image ships (`kdkp_office` pairs it with `mdit-py-plugins`; keep both compatible, and re-run `tests/image/test_kdkp_office.py`).

## Changelog triage

| Version | Entry | Class | Reason / owner workstream |
|---|---|---|---|

Class: **act** (we must change something) · **verify** (should still work, needs evidence) · **n.a.**

## New settings

| Env var | Upstream default | Class | Proposed value | Reason |
|---|---|---|---|---|

Class: **set** · **default ok** · **n.a.** Proposed values need the user's sign-off.

## Our settings upstream no longer reads

| Env var | Why |
|---|---|

## License

Open WebUI's license sets what we may redistribute and rebrand. `NOTICE` in bebbi-bot is the record of how we meet it; the image workstream keeps it true.

| Check | Result / evidence |
|---|---|
| `license.diff` (LICENSE, LICENSE_HISTORY, contributor agreement, FROM → TO) | empty, or changed terms → Decisions |
| `LICENSES/Open-WebUI.txt` and `LICENSES/Open-WebUI-LICENSE_HISTORY.txt` equal TO's files | |
| `NOTICE` names every file that holds code or text taken from Open WebUI | |
| Both built images hold the four files in `/licenses/` | |
| Open WebUI's name, logo and favicon reach the user as upstream ships them | |

## Decisions

Open questions that need the user, with options and a recommendation; record the answer and date.

## Workstreams

| Workstream | Branch | Implementer | Reviewer | Verified by main agent |
|---|---|---|---|---|

## Evidence

| Claim | Command / test | Result |
|---|---|---|

## Rollout

Pre-flight: DB backup per stage; migration and rolling-update constraints from `changelog-changed.md`.

| Stage | Date | Image tags | Smoke result |
|---|---|---|---|
