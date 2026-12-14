# Bebbi Bot governance manager

Feedback #293 (governance manager) and #353 (knowledge base directory), DSFA KI-Prototypen V2.2
(chapter 6, measures in 7.4, annex 4.1). Chat retention is the janitor's `clean_chats` step
(seeder/README.md, "Chat retention"); this document covers the rest.

## What it does

| Need | How |
|---|---|
| Initial OK per knowledge base: SWA (Schwellwertanalyse) filled in, signed by the head and filed; personal data yes/no (then where the DSFA is filed and a confirmation that it went to the DSB for prior consultation, § 12a IDG, linked to the law collection); approval of the head of the Dienststelle | Declaration form per knowledge base on the governance page. The contact is one or more addresses of the canton or of Riehen (`…@bs.ch`, `…@riehen.ch` or a subdomain such as `dsb.bs.ch`, at most 10, stored lower case, joined by ", "): access is always asked of them, so there is no separate access field |
| Yearly confirmation: still needed, personal data still correct (with personal data: DSFA current and submitted to the DSB), documents reviewed, sharing reviewed | Once due: the declared values with "still accurate?" and four confirmations; a declaration with personal data but no DSFA confirmation (declared before it was asked) has to be edited; until then the declaration is read-only. "Angaben ändern" opens the declaration steps prefilled (saving counts as a confirmation). Due 365 days after the last one |
| Reminders to knowledge admins | Janitor email, 30 days before the due date and then every 14 days; also for knowledge bases without a declaration |
| Overdue confirmations | Reported to DCC only (admin view and a weekly janitor email). Nothing is unshared or deleted |
| Knowledge base files | Never deleted automatically; the owner confirms yearly that they are still needed |
| Public directory with visibility Kanton / Departement / Dienststelle | Directory view, grouped by the owner's Departement and Dienststelle, with filters. Every declared knowledge base is in it (no opt-out); the owner only chooses the scope in the org tree up to which the entry is visible. The form says that the knowledge base and its contacts are also listed in the Kantonaler Datenkatalog. "Zugang anfragen" opens a mail to the contact addresses (only the addresses: `org.mail_addresses` also cleans contacts stored as free text before the address rule). Entries the viewer can already read are marked "Du hast Zugriff" and have no request button. Below the entries, "Weitere Wissensspeicher mit Deinem Zugriff" lists knowledge bases shared with the viewer that are not among their entries (not declared, or declared for other units), without their own. Read access follows Open WebUI 0.13.4 (`store._READABLE`): owner, or a read grant to everyone, to the user, or to one of their groups or its parent groups; the admin bypass is left out |
| Role request "Wissensspeicher-Admin" | Request with confirmation of rights and duties (annex 4.1) → the page adds the user to the Entra group and grants the request at once (see "Self-service role grant"). Without that configuration, or when adding fails, DCC adds the user by hand and marks the request as granted. Requests "approved" by the head of the Dienststelle under the earlier flow are granted the same way |
| Knowledge admins whose role came before the page | In the admin view under "Pflichten nicht bestätigt" (group members without a granted request). DCC either records that the person went through the steps before ("Als gültig erfassen": a granted request of kind `recorded`, no duties mail) or asks for the confirmation mail (event `ack_mail_requested`; the page sends it right away, else the janitor on its next run, see "Mails sent right away"). The mail links the role page, where the person reads the duties and confirms them (`POST /role-acknowledgement`: a granted request of kind `acknowledgement`, then the duties mail) |
| Handing the role back | "Rolle abgeben" on the role page (`POST /role-return`, see "Self-service role grant"): only for a knowledge admin who owns no knowledge base (they delete theirs first; the page links to them), and only with self-service; without it the page says to write to DCC |
| Knowledge admins find each other | "Wissensspeicher-Admins" (`/admins`, `GET /knowledge-admins`): the other members of the knowledge admin group with name, address and org unit, grouped by Departement and Dienststelle with the directory's org tree and search. Only for knowledge admins and Open WebUI admins (403 for everyone else); the menu shows it only to them |
| Admin overview | Two tabs ("Rollenanträge" and "Wissensspeicher"), each combining clickable status counters with search, state/attribute filters and sorting |
| Start page | Open tasks ("Was ansteht", shown only when open items exist) above navigation cards for the directory, own knowledge bases, the current role and request state ("Rolle"), and administration. The reminder mails link here. The menu shows the same counts (`/me`: `owned_knowledge`, `open_knowledge`, `directory_count`, `open_requests`: one query each, no list is loaded; reloaded on a page change when older than 30 s, by a global route middleware); "Meine Wissensspeicher" only for knowledge admins and owners |

## Org tree

Entra gives two attributes (Teams/Outlook "Firma" and "Abteilung"):

```
companyName = Präsidialdepartement
department  = Statistisches Amt\Data Competence Center
org path    = [Präsidialdepartement, Statistisches Amt, Data Competence Center]
```

`department` is a backslash path of any depth (`SH\ES\SBIk\Team2`), so no level is assumed to
be "the Dienststelle". A directory entry's **scope** is a prefix of its owner's org path, chosen
by the owner:

```
[]                                         Kanton (everyone)
[Präsidialdepartement]                     Departement
[Präsidialdepartement, Statistisches Amt]  first level of Abteilung
...                                        any deeper level
```

A user sees an entry if their own org path starts with the scope (segment by segment, case and
whitespace folded). Users without org data see only Kanton entries.

Data-pool ban (DSFA 6.2): a knowledge base with personal data may only serve one public organ,
so its scope must have at least two segments (Departement and one level below) and it needs a
DSFA reference. The admin view flags knowledge bases with personal data that are shared publicly.

The org path, the name (for the greeting) and the Entra object id (for the self-service role grant) are read from Microsoft Graph at every login (`/me?$select=id,companyName,department,givenName,surname`,
delegated `User.Read`, in the Entra sync hook) and stored server-side in `bebbi_bot_gov_user_org`.
It is not taken from `user.info`, which users can edit themselves.

## Parts

```
image/site-packages/entra_group_sync.py   login: adds userinfo["bebbi_bot_org"] from Graph
image/site-packages/bebbi_bot_governance/                  Open WebUI hook (image)
  policy.py                      all deadlines, intervals, limits and names (see "Where to change what")
  org.py                         org path, scope, visibility, due status (pure; policy.py and org.py are also
                                 copied into the seeder image, so the janitor uses the same rules)
  mail_texts.py, mail.py         text and building of every mail, and the page's own sending (stdlib only;
                                 also copied into the seeder image, so page and janitor send the same mails)
  knowledge-admin-duties.md      rights and duties (annex 4.1), shown on the page; the accepted text is stored
                                 with each request and mailed from there
  store.py                       tables bebbi_bot_gov_*, queries (Open WebUI's async DB session)
  entra.py                       self-service role grant: adds the user to the Entra group (certificate auth)
  api.py                         /api/v1/bebbi-bot/governance/* (Starlette routes, Open WebUI's login check called by hand)
  hook.py                        inserts the routes + static UI, migrates, stores org at login
governance_ui/                   Nuxt SPA with @dcc-bs/common-ui.bs.js, built into the image,
                                 served at /bebbi-bot/governance/ (hash routing, no server)
seeder/kdkp_seeder/janitor/      step clean_governance (governance.py): reminders, duties mails, DCC report, cleanup
```

Tables live in Open WebUI's database and schema with the prefix `bebbi_bot_` (`bebbi_bot_gov_*`, plus the
janitor's `bebbi_bot_retention_notice`). The janitor's reference scans and deleted-users report skip
them, and it deletes rows of deleted knowledge bases and users.

### Schema migrations

`store.MIGRATIONS` is an ordered list of steps; step n brings the tables to version n, which is
kept in `bebbi_bot_schema_version`. The hook runs `store.migrate` at startup, on Open WebUI's sync
engine (as Open WebUI runs its own Alembic migrations at import), in one transaction under a
Postgres advisory lock, so pods starting together migrate once. If the migration fails (logged),
the page is still installed, the API answers 503 and logins store no org unit; the next request
retries, at most once a minute and off the event loop, until it succeeds. The migration also runs
with `BEBBI_BOT_ENABLE_GOVERNANCE=False`, because chat retention uses `bebbi_bot_retention_notice`.

- **Changing the schema:** append a step, e.g.
  `("ALTER TABLE bebbi_bot_gov_declaration ADD COLUMN review_note TEXT NOT NULL DEFAULT ''",)`. Raise
  `BEBBI_BOT_SCHEMA_VERSION` in `seeder/kdkp_seeder/janitor/bebbi_bot_tables.py` only when the janitor uses what the step adds: it is
  the lowest version the janitor works with (a test keeps it at or below `store.SCHEMA_VERSION`).
  Never edit a step that has been rolled out. Write SQL that Postgres and SQLite (unit tests)
  both accept; steps only add, so an image rolled back still works on the newer schema (a
  database newer than the code is left as it is).
- **Step 1** uses `CREATE … IF NOT EXISTS`, so tables created before the schema was versioned
  are adopted without a baseline step.
- **Step 2** allows one open role request per user (unique index on `user_id` for `requested` and
  `approved`, so two tabs submitting at once cannot both get in). Earlier duplicates are withdrawn
  first, keeping the approved one, then the oldest.
- **Step 4** adds `kind` to role requests: `request` (asked for on the page, the default for
  existing rows), `acknowledgement` (a knowledge admin confirmed the duties) or `recorded` (DCC
  recorded an earlier grant). The last two are granted when they are made and never wait for a login.
- With the page switched off, a failed startup migration is retried every minute in a background
  thread (with the page on, requests and logins retry).
- **The janitor creates no tables** of these (its one table of its own, the deletion audit log
  `bebbi_bot_janitor_audit`, is outside this versioning: see seeder/README.md "Audit log"). It reads the version: below `BEBBI_BOT_SCHEMA_VERSION`, live
  retention is an ERROR ("roll out the Open WebUI image first"), and a retention dry run uses a
  temporary notice table. The governance step needs step 4 (`governance.GOVERNANCE_SCHEMA_VERSION`)
  and does nothing below it. Roll out the Open WebUI image before a seeder image that needs a newer
  schema.

| Table | Rows |
|---|---|
| `bebbi_bot_gov_user_org` | user id → company, department, given name, surname, updated_at |
| `bebbi_bot_gov_declaration` | knowledge id → scope, purpose, contact (canton addresses), access info (empty since access goes through the contact), personal data, DSFA ref, DSFA submitted to the DSB, SWA, head approval, listed (always true since every declaration is in the directory), confirmed_at/by, next_due_at |
| `bebbi_bot_gov_role_request` | id, user, status (requested, approved: earlier flow, granted, rejected, withdrawn, returned: the role was handed back), kind (request, acknowledgement, recorded), duties version and accepted duties text, head (earlier flow), decided by, note, timestamps |
| `bebbi_bot_gov_event` | append-only audit: declarations, confirmations, role decisions, mails sent |
| `bebbi_bot_janitor_audit` | created by the janitor, not by the image: one row per deletion (time, step, kind, id, owner, reason), pruned after `AUDIT_RETENTION_DAYS` |

Rights: the owner of a knowledge base declares and confirms it. Open WebUI admins (DCC) can declare
someone else's undeclared knowledge base and correct a declared one: a correction (event `correction`)
changes the fields but not `confirmed_at/by` or the due date, and asks no review questions, since
the yearly review is the owner's. The admin view offers a reminder mail to the owner instead; the scopes
offered are always the owner's (`GET /knowledge/{id}`), also when an admin opens it. Everyone
signed in sees the directory and can request the role, except knowledge admins and Open WebUI admins, who have its
rights already (the page says so; the API refuses with 409). After a grant a new request is refused
for 28 days (`policy.GRANT_PENDING_DAYS`, used by API and page through each request's `grant_pending`; the group
reaches Open WebUI with the next login); a user still without the group
after that, e.g. because the role was revoked in Entra, can request it again. Only Open
WebUI admins (DCC) see the admin view and decide role requests. A decision only applies if the
request is still in the state the admin saw: the page sends that status with the decision
(concurrent withdraw or decision: 409, also when the action would fit the new state, such as a
reject over a grant). For a knowledge admin without a granted request, `POST
/admin/knowledge-admins/{user_id}` takes `record` (with an optional note) or `mail`; a second `mail`
while one is still unsent (it waits for the janitor) is refused (409), and the answer is the whole admin view.

The API takes JSON only (`POST`/`PUT` without `Content-Type: application/json` get 415), so a
form post from another page cannot use the login cookie without a CORS preflight. The page is
served with `Cache-Control: no-cache` for HTML and `immutable` for the hashed `_nuxt/` chunks, and
`/bebbi-bot/governance` redirects to `/bebbi-bot/governance/`.

## Self-service role grant

`bebbi_bot_governance/entra.py`. A role request adds the signed-in user to the knowledge admin group in Entra and is
granted at once (`decided_by = "self-service"`, event `role_granted`); the duties mail says the role is granted. The
role reaches Open WebUI with the next login, as after a grant by DCC.

- **Identity**: a dedicated app registration (client id via `BEBBI_BOT_GOVERNANCE_ENTRA_CLIENT_ID`), with no Graph permission. A custom Entra role
  (`groups.security.assignedMembership/members/update`, members and standard read) is assigned to it on the
  administrative unit `AU_Bebbi-SelfService-Groups`, which holds only the groups the page may fill, plus users'
  standard read on the tenant. Set up by the Entra team; the group must also be assigned to the OpenWebUI enterprise
  app, or the login sync does not see it.
- **Credential**: a certificate. The PEM (private key, then certificate) is a Key Vault secret (name as deployed),
  stored base64-encoded as one line; the chart decodes it into a file and sets
  `BEBBI_BOT_GOVERNANCE_ENTRA_CERT_FILE`. The page signs a client assertion with it (no client secret, no MSAL);
  Entra finds the certificate by its SHA-1 thumbprint, which the startup log prints with the expiry date. To rotate:
  the Entra team adds the new certificate next to the old one, then the secret is replaced, then the old one removed.
- **Who is added**: only the signed-in user, by the Entra object id Graph returned at their login (`/me`, stored in
  `bebbi_bot_gov_user_org.entra_id`, migration 5), and only to `BEBBI_BOT_GOVERNANCE_KNOWLEDGE_ADMIN_GROUP_ID`. Nothing
  in the request names a user or a group.
- **When it does not work** (no object id yet because the user's last login was before the rollout, Graph refused or
  timed out after 30 s): the request stays "requested" for DCC as before, with event `grant_failed` and the error. A
  partial configuration or an unreadable certificate is logged at startup and leaves every request with DCC.
- **Handing the role back** (`POST /role-return`): refused (409) while the user owns a knowledge base, without
  self-service, or without a stored object id (a new login fixes that). Otherwise the page removes the user from the
  Entra group, sets their granted requests to `returned` and records event `role_return` (subject: the user). Graph
  refused or timed out: 502, event `return_failed`, nothing changed. Until the next login the user stays in the
  Open WebUI group: the page says the role was handed back (`return_pending` in `/me` and the admin view), refuses a
  new request, an acknowledgement and a second hand-back, and the weekly report does not list them as a member without
  a granted request. That window ends with a granted request or after `GRANT_PENDING_DAYS`.
- **Check the setup**: `scripts/entra_group_smoke.py` adds and removes a test user with the same code and checks that
  Graph refuses everything else (IT's test list).

## Not in scope

- Removing someone else from the Entra group (DCC does that in Entra); the page removes only the signed-in user who
  hands the role back.
- Blocking knowledge base creation without a declaration (needs a frontend patch); the janitor
  reminds the owner and reports to DCC instead.

## Configuration

Open WebUI (image):

| Variable | Default | |
|---|---|---|
| `BEBBI_BOT_ENABLE_GOVERNANCE` | `True` | Installs API, page and org capture |
| `BEBBI_BOT_GOVERNANCE_KNOWLEDGE_ADMIN_GROUP` | `AP_PD-StatA_OpenWebUi-KnowledgeAdmin` | Group whose members are knowledge admins |
| `BEBBI_BOT_GOVERNANCE_ENTRA_TENANT_ID`, `BEBBI_BOT_GOVERNANCE_ENTRA_CLIENT_ID`, `BEBBI_BOT_GOVERNANCE_ENTRA_CERT_FILE`, `BEBBI_BOT_GOVERNANCE_KNOWLEDGE_ADMIN_GROUP_ID` | unset | Self-service role grant; all four or none (see below) |
| `BEBBI_BOT_GOVERNANCE_UI_DIR` | `site-packages/bebbi_bot_governance/ui` | Built page (the image puts it there) |
| `BEBBI_BOT_GOVERNANCE_DUTIES_FILE` | next to the package | Duties text (the image puts it there) |
| `BEBBI_BOT_GOVERNANCE_DOCS_URL` | empty | User docs URL in the mails (`{docs_url}`) and page links; set it to the intranet docs page in the deployment, and `NUXT_PUBLIC_USER_DOCS_URL` when the page is built |

The org capture needs `DCC_ENABLE_ENTRA_TRANSITIVE_GROUP_SYNC=True` (it reads Graph) and
`ENABLE_OAUTH_GROUP_MANAGEMENT=True` (it runs inside `update_user_groups`). Users get their org
unit on their next login after the rollout; until then they see only Kanton entries, can only
choose "Kanton" as scope and cannot declare a knowledge base with personal data. The page says so
and asks them to log in again.

Page (Open WebUI image), for the mails it sends right away: the relay settings Deep Research mail uses
(`DCC_SMTP_HOST`, `DCC_SMTP_PORT`, `DCC_SMTP_REQUIRE_TLS` (default `true`), `DCC_MAIL_FROM`), `WEBUI_URL` and
`BEBBI_BOT_GOVERNANCE_DRY_RUN` (sends only when `false`; default `true`). A `DCC_SMTP_PORT` that is not a number turns
sending off with a warning in the log.

Janitor (seeder image): `SMTP_HOST`, `SMTP_PORT`, `SMTP_REQUIRE_TLS`, `MAIL_FROM`, `WEBUI_URL` as for chat retention,
plus `BEBBI_BOT_GOVERNANCE_REPORT_TO` (default: `MAIL_FROM`), `BEBBI_BOT_GOVERNANCE_KNOWLEDGE_ADMIN_GROUP` (same variable as
the hook; the chart forwards it from open-webui's env), `BEBBI_BOT_GOVERNANCE_DOCS_URL` and `GOVERNANCE_DRY_RUN`. A dry run needs no
SMTP settings yet.

### Mails sent right away

The duties mail of a role request (`POST /role-requests`, `POST /role-acknowledgement`) and DCC's confirmation mail
(`mail` on a knowledge admin) go out from the page in the same request: one SMTP session per mail, at most 10 s
(`mail.DIRECT_TIMEOUT`), no retry. A sent mail is recorded with the janitor's event (`duties_mail` or `ack_mail`,
`user_id` the person who acted), so the janitor does not send it again. Anything else (relay down or refusing,
no usable address, sending off) records nothing: the janitor sends it on its next run with the rules below, including
the handling of refusals for good. The admin view then shows the confirmation mail as requested, not sent. A grant
by DCC sends nothing: the request's duties mail went out with the request.

The numbers in this table are in `policy.py` (see "Where to change what" below).

| Janitor rule | Value |
|---|---|
| Remind the owner | declaration missing 14 days after creation, or due within 30 days, or overdue |
| Remind again | every 14 days per owner (event `reminder`, subject: the owner who got it): one mail lists all their knowledge bases that need it |
| Duties mail | once per role request that is not withdrawn or rejected and was not sent by the page, also if DCC decided before the run; the Markdown as plain text. Not for requests of kind `recorded`; for `acknowledgement` with its own subject and opening. Refused for good (policy, content filter): tried again after 7 days and listed in the weekly report |
| Confirmation mail to a knowledge admin | once per DCC request (`ack_mail_requested`, subject: the user) made since the last mail or refusal (the page's included), while the person is still in the group without a granted request. Recorded as `ack_mail`, or `ack_mail_refused` for any refusal and for a missing address (not retried: the admin view shows "Mail abgelehnt", DCC may ask again) |
| Greeting | "Hallo" and the first name: Entra's given name, else the part after the comma of Open WebUI's "Last, First" (all janitor mails, also the retention notice) |
| Address does not exist (5.1.1/2/3/6/10 at RCPT) or refused for good (other 5xx for this recipient) | recorded with the result, not retried; refused for good is an ERROR. Recorded only if the relay accepted our sender and the report address at the first connection (MAIL FROM, RCPT TO, RSET) or took another mail in the run; otherwise the sender or relay is wrong: ERROR, nothing recorded |
| 4xx, sender refused, relay unreachable | ERROR, nothing recorded, tried again the next run; once the relay cannot be reached, nothing more is sent in the run |
| Weekly report not delivered | ERROR, not recorded, tried again the next run |
| Relay closed the session (message limit) or 421 before the message | new connection; a connection lost during the transfer is an ERROR, not resent in the run |
| Report to DCC | at most every 7 days, only if there is something to report; also lists roles granted more than 7 days ago whose user was never seen in the group but has used Bebbi Bot since: a hint to check (no new login since the grant, sessions last up to 12 hours (`JWT_EXPIRES_IN`), or the Entra change was missed). Someone who never comes back is not listed. Once the janitor sees the user in the group it records `grant_applied` (also during the governance dry run), so a role removed in Entra later is not reported. `BEBBI_BOT_GOVERNANCE_REPORT_TO` may name several addresses, comma-separated. The admin view's "Erteilt, nicht in Gruppe" shows the first 28 days from the day of the grant |

### Where to change what

| What | Where |
|---|---|
| Deadlines and intervals: yearly confirmation (365 days), "due" window (30), reminder interval (14), grace for undeclared knowledge bases (14), report interval (7) and rows per section (50), retry of a refused duties mail (7), grant pending (28) and grant check (7) | `image/site-packages/bebbi_bot_governance/policy.py`; both images use it, so rebuild both |
| Limits of the page: data-pool depth for personal data, form field lengths, note length, contact domain and number of addresses; the page path | `policy.py` (mirrored in `governance_ui/app/utils/policy.ts`) |
| Knowledge admin group | environment `BEBBI_BOT_GOVERNANCE_KNOWLEDGE_ADMIN_GROUP` (default in `policy.py`) |
| Text of the mails: reminder, rights and duties, confirmation request, weekly report (and the retention notice); all in the informal "Du" | `image/site-packages/bebbi_bot_governance/mail_texts.py` (both images use it, so rebuild both) |
| Rights and duties (annex 4.1) | `image/site-packages/bebbi_bot_governance/knowledge-admin-duties.md`; a change gets a new version, existing requests keep the text they accepted |
| Texts on the page (informal "Du") | `governance_ui/app/` (pages and components; status labels in `utils/knowledge.ts` and `utils/roles.ts`); the form's validation messages come from `org.py`, the API's from `api.py` |
| External links on the page (user docs, DSB, IDG, Datenkatalog) | Build-time runtime config: defaults in `governance_ui/nuxt.config.ts`, overridden by `NUXT_PUBLIC_*` env variables when the page is generated (a static bundle cannot read env at runtime); read in `utils/links.ts`. The CI job takes them from the GitHub repository variables of DCC-BS/bebbi-bot |
| Dry runs, report recipients, mail relay | k8s values: relay and `BEBBI_BOT_GOVERNANCE_DRY_RUN` in open-webui's env, the janitor's dry run and report recipients in `janitor.governance` |

## Page

`governance_ui/` is a Nuxt 4 SPA (`ssr: false`, hash routing, base `/bebbi-bot/governance/`) that follows
the DCC Nuxt, Docker and UI standards (documentation repo: coding/nuxt, coding/docker,
user-interface), with the exceptions below.

```
app/
├── app.vue                     Sticky NavigationBar + sticky DataBsFooter (common-ui), login hint on 401; menu in the header from
│                               lg (short labels until xl), tab bar at the bottom below lg
├── pages/                      index (start page), verzeichnis, admins, wissensspeicher/, wissensspeicher/[id], rolle, admin
├── components/                 DeclarationWizard, RenewalReview, StepIndicator, DirectoryEntryCard, MyKnowledgeTable,
│                               AdminRolesTab, AdminPersonRow, AdminKnowledgeTable, AdminRoleRequestCard,
│                               AdminKnowledgeAdminRow, RoleRequestList, DutiesText, KnowledgeItemBadges, StatusBadge
├── composables/                useGovernance (API client from runtime config), useMe (signed-in user),
│                               useUnsavedChanges, useDeclarationForm, useDirectoryFilters
├── services/governanceApi.ts   $fetch calls; every response parsed with the zod schemas
├── types/governance.ts         zod schemas and the types inferred from them
└── utils/                      policy, format, links, contacts, knowledge, roles, adminRoles, directoryTree
```

Load errors are shown in place of the page content (never as an empty list); errors of actions and
confirmations go through common-ui's `useUserFeedback` (`showError`, `showToast`), and the server's
validation message of the declaration form stays next to the form. The declaration steps check their
fields before moving on (same rules as the server); with personal data only scopes of at least
Dienststelle depth are offered. The role request's checkbox unlocks once the full rights and duties
have been scrolled to the end. A 401 on any call (login expired while working) shows a notice with
"Neu anmelden" in a new tab, so typed input stays; after a grant, "Abmelden und neu anmelden" ends the
Open WebUI session (cookie and the token Open WebUI keeps in localStorage) so the next login brings the
new group. The declaration steps ask before leaving with unsaved input; the directory keeps
search and filters in the URL (`?q=&dep=&ds=&pd=1`).

```bash
cd governance_ui
# Per command, so only this folder's mise.toml applies (exported, it would hide the root config)
root=$(git rev-parse --show-toplevel)
MISE_CEILING_PATHS=$root mise install && MISE_CEILING_PATHS=$root mise run deps
MISE_CEILING_PATHS=$root mise run check    # biome ci, vue-tsc
MISE_CEILING_PATHS=$root mise run build    # .output/public, served by the hook
```

CI runs the same tasks (job `governance-ui`); image/Dockerfile builds the page in the `governance-ui`
stage on the shared mise base image. Biome owns the JSON files in `governance_ui/`; the repo's
pre-commit JSON hooks skip the folder. API calls pass `baseURL: "/"`, because Nuxt's `$fetch` would
otherwise put `/bebbi-bot/governance/` in front of `/api/...`.

### Deviations from the DCC standards, and why

| Standard | Here | Why |
|---|---|---|
| Nuxt layers (auth, backend_communication, health_check, logger, feedback-control) | none | All of them need a Nuxt server (Nitro). The page is static files inside Open WebUI: login is Open WebUI's session, the backend is the Open WebUI hook, health is Open WebUI's `/health`, feedback goes through Bebbi Bot. A layer-based app would be a second deployment with its own Entra login. |
| `FirstRunOrchestrator` (disclaimer, changelogs, onboarding), `SystemStatus` | off | Changelogs need common-ui's server route; the terms of use are Open WebUI's banner; the role request has its own confirmation. |
| i18n keys for texts | German texts in the templates | The page is German only, like the DSFA texts it shows. |
| Runtime stage (`assemble-runtime node`, varlock) | none | Only the static build is copied into the Open WebUI image. |

## Tests

- `tests/image/test_governance_{org,store,api,hook}.py`: rules, SQL (on SQLite), routes, installation.
- `tests/image/test_entra_group_sync.py`: the org read at login.
- `tests/e2e/seeder/e2e.py governance`: the hook mounted into upstream's image (`compose.yml`), real
  Postgres and Open WebUI login, then janitor reminders, duties mail and report (Mailpit), no
  second mail, cleanup of a deleted knowledge base, page served. Build the page first.

## Upstream upgrade checklist

- `open_webui.internal.db.engine` (sync engine used for the migration at startup).
- `open_webui.utils.auth.get_current_user(request, response, background_tasks, auth_token)` and
  `get_verified_user(user)`: the API calls them directly (`image/site-packages/bebbi_bot_governance/api.py`).
- `open_webui.internal.db.get_async_db_context`, and the SPA mount on "/" at the end of `main.py`
  (routes are inserted in front of it).
- `OAuthManager.update_user_groups(request, user, user_data, ...)` still runs on every OAuth login
  with the userinfo that the Entra hook enriched.
- Columns read: `knowledge(id, user_id, name, description, created_at)`, `knowledge_file(knowledge_id)`,
  `access_grant(resource_type, resource_id, principal_type, principal_id, permission)` (permission `write`), `"group"(id, name)`,
  `group_member(group_id, user_id)`, `"user"(id, name, email)`.
- Run `tests/e2e/seeder/e2e.py governance`.

Checked at v0.13.5 (built image, Postgres, after the chat migration): `get_current_user(request, response, background_tasks, auth_token)` (`utils/auth.py:398`), `get_verified_user`, `get_async_db_context` and `engine` as before; `OAuthManager.update_user_groups(self, request, user, user_data, default_permissions, db=None, *, token_claims=None)` is byte-identical to 0.13.4 and runs at `oauth.py:2256` with the keyword arguments our wrapper takes by name; `user_data` is still `token['userinfo']` (`:2024`, now with the ID token claims merged back in), where the Entra hook puts `bebbi_bot_org`. The SPA mount is still the last statement of `main.py` (`:3303`). Every column above exists in the migrated database (`alembic_version` 5e7a2c9d4b13; the 18 columns of the list, checked in `information_schema`); governance reads no chat table. `GET /api/v1/bebbi-bot/governance/me`, `/overview` and the page answer 200 with the hook installed. Not rerun: `e2e.py governance` (janitor mails; the seeder workstream's stack).

Checked at v0.13.4 (built image): `get_current_user(request, response, background_tasks, auth_token)`, `get_verified_user(user)`, `get_async_db_context`, `engine` as before, and `OAuthManager.update_user_groups(self, request, user, user_data, default_permissions, db=None, *, token_claims=None)` is called with keyword arguments at `oauth.py:2240` (our wrapper takes `request`, `user`, `user_data` by name and passes the rest on); `user_data` still comes from `token['userinfo']` (`:2008`) where the Entra hook puts `bebbi_bot_org`. The SPA mount is still the last route of `open_webui.main.app`. No migration in 0.13.4, so the columns above are those of 0.13.3. 0.13.4 makes `GroupForm` strip group names and refuse a blank one: `entra_group_sync` now strips names and drops blank ones (a name with surrounding spaces would have been created stripped and never matched the claim again). Not rerun: `e2e.py governance` (janitor mails; the seeder workstream's stack runs the seeder e2e).

Checked at v0.13.3 (built image): `get_current_user(request, response, background_tasks, auth_token)`, `get_verified_user(user)`, `get_async_db_context`, `engine` and `OAuthManager.update_user_groups(self, request, user, user_data, *args, **kwargs)` as before; the SPA mount is the last route of `open_webui.main.app`; every column above exists in the migrated database; `GET /api/v1/bebbi-bot/governance/me` and the page answer 200 with the hook installed. Not rerun: `e2e.py governance` (janitor mails).

Checked at v0.12.5: the same names with the same signatures (`engine`, `get_async_db_context`, `get_current_user`, `get_verified_user`, `OAuthManager.update_user_groups(...)`, only `oauth.py` avatar download changed), the SPA mount is still the last statement of `main.py`, no migration. 0.12.5 trims the knowledge API responses (`routers/knowledge.py`; `KnowledgeFilesResponse.files` is `[]` after rename and share and only the affected files after add, update and remove; `Knowledges.get_file_metadatas_by_id` is gone and the file listing query leaves `File.data` out): the governance hook reads `knowledge`, `knowledge_file` and `access_grant` by SQL and wraps no knowledge function, and nothing in `image/site-packages`, `tests/` or `docs/` calls the removed `get_file_metadatas_by_id` or reads a file list from those responses. `e2e.py governance` against the built image (Postgres, S3, Mailpit): all checks passed, page served.

Checked at v0.12.4: `engine`, `get_async_db_context`, `get_current_user(request, response, background_tasks, auth_token)` and `get_verified_user(user)` unchanged; the SPA mount on `/` is still the last statement of `main.py`; `OAuthManager.update_user_groups(request, user, user_data, default_permissions, db=None, *, token_claims=None)` runs from the callback (`oauth.py:2218`), our wrapper takes `*args, **kwargs`; no migration in 0.12.4, so the columns above are those of 0.12.3. `e2e.py governance` against the built image (Postgres, S3, Mailpit): all checks passed, page served.

## Rollout

1. Build and roll out the image, bump the seeder image, deploy the k8s change with
   `BEBBI_BOT_GOVERNANCE_DRY_RUN` unset and `janitor.governance.dryRun: true` (page and janitor send nothing).
2. Check that the Airlock WAF lets `/bebbi-bot/governance/` and `/api/v1/bebbi-bot/governance/` through.
3. Review the janitor logs (`governance: remind user …`), then set `janitor.governance.dryRun: false` and
   `BEBBI_BOT_GOVERNANCE_DRY_RUN: "false"` in open-webui's env for the stage. The page logs at startup whether it sends right away.
4. Link the page in the banner (`WEBUI_BANNERS`) and tell the knowledge admins.
