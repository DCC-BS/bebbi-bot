# Our apps in the chat (`seeder/content/tool-servers/`)

Bebbi Bot uses the DCC web apps for what they do better than a plain model answer: a translation goes through the BS
Übersetzer, and the result shows as a card in the chat. Only the translator is connected so far.

An app opts in by exposing an MCP endpoint (its own repository documents the contract: for the translator
`docs/ai-assistant-integration.md` in `bs-translator-frontend`). Here, an app is one file in `tool-servers/`. No code in
the image changes.

```
user: "Übersetze das ins Französische"
  └─► model picks bs-translator_translate_text
        └─► Open WebUI ── MCP, Bearer key ──► translator frontend /api/integration/mcp ──► backend
              └─► result to the model (one JSON copy) + card (MCP App, ui://…) to the user
```

The assistant reaches the **frontend only**; the backends stay unreachable from here.

## What is in the repository

| File | Role |
| --- | --- |
| `seeder/content/tool-servers/bs-translator.json` | The connection: `type: mcp`, `url` and `key` from the Job's environment, public read grant |
| `seeder/content/models/default.json`, `default_thinking.json` | `meta.toolIds` has `server:mcp:bs-translator`, so the model uses it without the user switching it on |
| `seeder/kdkp_seeder/seed_pure.py` | `url` of a tool server takes `"${NAME}"` like `key` does (addresses of our apps differ per stage) |

## Switch it on for a stage

The seeder skips the server on a stage that does not set both variables (`tool-servers skipped bs-translator (…)`), and a
model that names a missing server in `toolIds` just does not get it. So a stage without the apps is unaffected.

| Seeder Job variable | Value |
| --- | --- |
| `BS_TRANSLATOR_MCP_URL` | `https://<translator frontend>/api/integration/mcp` |
| `BS_TRANSLATOR_MCP_KEY` | the translator's `NUXT_INTEGRATION_API_KEY` (a Key Vault secret in the private deployment repository, like `DATENKATALOG_MCP_ACCESS_KEY`) |

The key ends up in Open WebUI's tool server config, where admins can read it, as for the other keyed servers. Without the
key on the translator side the endpoint answers 404.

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
- **One key, no user.** The translator sees one caller and cannot tell who asked. Apps whose backend validates Entra
  tokens (TextMate) need a way to pass the user first.
- **Text only.** Files are not passed to the apps yet.
- **No citations.** The server is not in `DCC_MCP_CITATION_SERVERS`; the card is the result.

## Add another app

1. The app gets the endpoint of its contract (copy the translator's `server/api/integration/mcp.ts` and
   `server/utils/integration/`).
2. Copy `bs-translator.json`: new `info.id` (it becomes the tool name prefix), the two environment variables, the
   description in German.
3. Add `server:mcp:<id>` to the models' `toolIds` if the model should use it without a switch. Each app adds to the
   per-message cost above, so look at the tool count first.

## Upgrading Open WebUI

Check that still exist: `open_webui/utils/mcp/apps.py` (`MCPAppResult`, `APP_MIME_TYPE = 'text/html;profile=mcp-app'`,
`ui_resource_uri`), `MCPApp.svelte` and its `ui/initialize` bridge, the route `POST /api/v1/tools/id/server:mcp:<id>/mcp/app/rpc`,
and that MCP tool names are still `<server id>_<tool>`. A host that drops MCP Apps leaves the model's text answer: the tool
still works, the card is gone.

## Test on the local stack

1. Run the translator with `NUXT_INTEGRATION_API_KEY=<key>` (and `DUMMY=true` for no backend).
2. Seed with `BS_TRANSLATOR_MCP_URL` and `BS_TRANSLATOR_MCP_KEY` set: `docker run … -e BS_TRANSLATOR_MCP_URL=… -e BS_TRANSLATOR_MCP_KEY=…
   open-webui-seeder:local` (`mise run docker:seed`). The Open WebUI container must reach the translator: from
   `compose.local.yml`'s network a host port is not always open, so run the translator in a container on that network.
3. In a chat, switch on **BS Übersetzer** (or use a seeded model) and ask for a translation. A real model is needed to
   choose the tool.
