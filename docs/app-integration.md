# Our apps in the chat (`seeder/content/tool-servers/`)

Bebbi Bot uses the DCC web apps for what they do better than a plain model answer: a translation goes through the BS
Übersetzer, a request to correct or shorten a text goes through TextMate, and the result shows as a card in the chat. These two
are connected so far.

An app opts in by exposing an MCP endpoint (its own repository documents the contract: `docs/ai-assistant-integration.md` in
`bs-translator-frontend` and in `text-mate-frontend`). Here, an app is one file in `tool-servers/`. No code in
the image changes.

```
user: "Übersetze das ins Französische"
  └─► model picks bs-translator_translate_text
        └─► Open WebUI ── MCP ──► translator frontend /api/integration/mcp ──► backend
              └─► result to the model (one JSON copy) + card (MCP App, ui://…) to the user
```

The assistant reaches the **frontend only**; the backends stay unreachable from here.

## What is in the repository

| File | Role |
| --- | --- |
| `seeder/content/tool-servers/bs-translator.json` | The connection: `type: mcp`, `url` from the Job's environment, no key, public read grant |
| `seeder/content/tool-servers/textmate.json` | Same, but `auth_type: system_oauth`: no key, the user's own login token goes along ([below](#textmate-acting-as-the-user)) |
| `seeder/content/models/default.json`, `default_thinking.json` | `meta.toolIds` has `server:mcp:bs-translator` and `server:mcp:textmate`, so the model uses it without the user switching it on |
| `seeder/kdkp_seeder/seed_pure.py` | `url` of a tool server takes `"${NAME}"` like `key` does (addresses of our apps differ per stage) |

## Switch it on for a stage

The seeder skips a server on a stage that does not set its URL (`tool-servers skipped bs-translator (…)`), and a
model that names a missing server in `toolIds` just does not get it. So a stage without the apps is unaffected.

| Seeder Job variable | Value |
| --- | --- |
| `BS_TRANSLATOR_MCP_URL` | `https://<translator frontend>/api/integration/mcp` (internal address; the translator needs `NUXT_INTEGRATION_ENABLED=true`) |
| `TEXTMATE_MCP_URL` | `https://<TextMate frontend>/api/integration/mcp` (no key; see the Entra steps below first) |

The translator's endpoint has no key: the app is reachable only inside the internal network. Without
`NUXT_INTEGRATION_ENABLED=true` on the translator side it answers 404. Should the translator ever be reachable from outside,
set `NUXT_INTEGRATION_API_KEY` there and switch `bs-translator.json` back to `auth_type: bearer` with a `key`.

## What the user gets

- A request to translate makes the model call `bs-translator_translate_text`. The tool description tells it to use the
  app instead of translating itself and not to repeat the card's text.
- The card (a sandboxed iframe, no network) shows the language pair, the translation, the source text, **Kopieren** and
  **Im Übersetzer öffnen**. The link opens the app with the text and languages filled in.
- Open WebUI renders the card with its MCP Apps support (`MCPApp.svelte`, `utils/mcp/apps.py`; checked at v0.13.5). The page
  needs no change of our CSP: the card is an `srcdoc` iframe whose policy Open WebUI sets itself.

## Things to know

- **Cost per chat.** A model with the server in `toolIds` opens an MCP connection (four small requests: Open WebUI's `server/discover` probe, `initialize`,
  `initialized`, `tools/list`) and sends the tool definition (roughly 800 tokens) on every message, translation or not. If that matters, take the id out of the model
  files and let users switch the tool on in the chat.
- **Personal data.** The PII approval ([pii-tool-approval.md](pii-tool-approval.md)) checks every MCP call, so a letter
  with names raises its dialog before it goes to the translator. The translator is our own service, so the dialog may
  be unwanted: `DCC_PII_SKIP_TOOLS=bs-translator_` in the deployment values turns it off for this server. Decision for
  data protection, not made here.
- **No key, no user (translator).** The endpoint relies on the internal network, and the translator sees one caller and cannot tell who asked. TextMate acts as the user, see below.
- **Text only.** Files are not passed to the apps yet.
- **No citations.** The server is not in `DCC_MCP_CITATION_SERVERS`; the card is the result.

## TextMate: acting as the user

TextMate's backend accepts only a signed-in user's Entra token, so its connection has no key: `auth_type: system_oauth` makes
Open WebUI send the user's own login access token (it refreshes it; v0.13.5 `utils/tools.py`). The TextMate frontend
exchanges it on behalf of the user for a token the backend accepts, so usage, prompts and audit see the real person.

```
Open WebUI ──(user's token, audience: TextMate frontend)──► /api/integration/mcp ──OBO──► backend /quick-action
```

Nothing works until the Entra side is set up; the steps and the reason for each are in
`docs/ai-assistant-integration.md` of `text-mate-frontend`. In short:

1. TextMate frontend app registration: expose `api://<frontend>/access_as_user`, pre-authorize Open WebUI's login app.
2. Open WebUI's login app: add that delegated permission, admin consent.
3. Open WebUI (deployment values): `MICROSOFT_OAUTH_SCOPE="openid email profile api://<frontend>/access_as_user"`. The login
   token's audience is then TextMate, and only one audience is possible per token. A second app behind the same login needs
   one shared API registration first.
4. Seeder Job: `TEXTMATE_MCP_URL`; TextMate frontend: `NUXT_INTEGRATION_ENABLED=true`. The app registration comes from the
   sign-in's `NUXT_AZURE_AUTH_CLIENT_ID`, `_CLIENT_SECRET`, `_TENANT_ID` and `_API_CLIENT_ID`; `NUXT_INTEGRATION_*` values of
   the same names only override them (`NUXT_AZURE_AUTH_SECRET` is the session key, not the client secret).

Without a login token (a user who signed in with a password, an API key) the endpoint answers 401 and the tool is not
available to that user. Open WebUI also fetches the profile picture from Microsoft Graph with the login token; with a TextMate
token that request fails and the user keeps the default picture. Not verified on a real tenant yet.

## Add another app

1. The app extends the `app-integration` layer of DCC-BS/nuxt-layers, which holds the endpoint, the caller checks (API
   key or the user's Entra token with its signature), the on-behalf-of exchange and the result card; the app writes its
   tools. The layer's README has a complete example, and the translator and TextMate are two.
2. Copy `bs-translator.json`: new `info.id` (it becomes the tool name prefix), the environment variable for the URL (and a
   key variable if the app needs one), the description in German.
3. Add `server:mcp:<id>` to the models' `toolIds` if the model should use it without a switch. Each app adds to the
   per-message cost above, so look at the tool count first.

## Upgrading Open WebUI

Check that still exist: `open_webui/utils/mcp/apps.py` (`MCPAppResult`, `APP_MIME_TYPE = 'text/html;profile=mcp-app'`,
`ui_resource_uri`), `MCPApp.svelte` and its `ui/initialize` bridge, the route `POST /api/v1/tools/id/server:mcp:<id>/mcp/app/rpc`,
and that MCP tool names are still `<server id>_<tool>`. A host that drops MCP Apps leaves the model's text answer: the tool
still works, the card is gone.

## Test on the local stack

1. Run the translator with `NUXT_INTEGRATION_ENABLED=true` (and `DUMMY=true` for no backend).
2. Seed with `BS_TRANSLATOR_MCP_URL` set: `docker run … -e BS_TRANSLATOR_MCP_URL=…
   open-webui-seeder:local` (`mise run docker:seed`). The Open WebUI container must reach the translator: from
   `compose.local.yml`'s network a host port is not always open, so run the translator in a container on that network.
3. In a chat, switch on **BS Übersetzer** (or use a seeded model) and ask for a translation. A real model is needed to
   choose the tool.

## Testing against a test Entra tenant

Do not try the login chain in the production tenant. `mise run entra:test-setup` builds the same registrations in a tenant you may change:

1. Run it. mise installs the Azure CLI for this task only (it is not in `[tools]`), and the script runs `az login` if you are not signed in (`ENTRA_TENANT=<id or domain>` picks the tenant).
2. It shows the signed-in tenant and asks you to type its id. Use a test tenant, such as a free developer tenant or a personal directory. For unattended runs set `ENTRA_TENANT_OK=<tenant id>` instead.
3. It creates the three registrations (`bebbi-test-textmate-backend`, `-textmate-frontend`, `-openwebui`), their scopes, pre-authorizations, secrets, admin consent and one test user.
4. Ids and secrets land in `.env.entra-test` (git-ignored, mode 600). Run it again at any time: existing apps, scopes and secrets are kept.

The file's variables feed the Microsoft login of a local Open WebUI and the `NUXT_INTEGRATION_*` settings of TextMate.

### Starting the local stack with the test tenant

After `mise run entra:test-setup`, `mise run up:entra` starts the local stack with the Microsoft login of the test tenant (`compose.entra.yml` on top of `compose.local.yml`, values from `.env.entra-test`) and seeds it. Sign in as the test user it prints. The seeded tool servers point to the apps on the host (`host.docker.internal`, TextMate on port 3000, the translator on 3001; override with `TEXTMATE_PORT`, `TRANSLATOR_PORT`, `TEXTMATE_MCP_URL`, `BS_TRANSLATOR_MCP_URL`). The task prints the commands that start both apps with the matching settings. `mise run down` removes everything.
