# Personal data in tool calls (`pii_tool_approval.py`)

Before a tool call whose arguments contain personal data leaves Open WebUI, the user is asked in a dialog to allow or cancel it. GLiNER (KIS) finds the personal data.

## PII detection for tool calls

When the model calls a tool, the call is held before anything is sent. The text in its arguments goes to the GLiNER API, which looks for seven kinds of personal data: person, e-mail address, phone number, address, AHV number, IBAN and date of birth.

- **No personal data found:** the call runs at once. The user sees nothing extra.
- **Personal data found:** the call stays held, and a dialog shows the user what was found. Confirm runs the call. Cancel refuses it, and the model is told why. A status line above the answer records the decision.
- **GLiNER unreachable or failing:** the user is asked as well (fail closed).

Only MCP and OpenAPI tool servers are checked by default, since those are the calls that leave Open WebUI.

```mermaid
flowchart LR
    A[Tool call] --> B[GLiNER API]
    B -->|no PII found| C[Allow automatically]
    B -->|PII found or check failed| D[Hold and ask the user]
    D -->|Confirm| E[Run the tool]
    D -->|Cancel or no answer| F[Refuse, tell the model]
```

## How it works

Open WebUI's filter functions cannot do this. `inlet` sees only the incoming chat request, `request` runs before each model call (after the tools of the previous step ran), and `stream` / `outlet` see the model's output. None of them runs between the model choosing a tool call and the call being sent.

Every tool call of every type (MCP server `mcp`, OpenAPI tool server `external`, workspace tool, built-in `builtin`) goes through `execute_tool_call(form_data, metadata, event_caller, tool_call, history=None)` in `open_webui.utils.middleware`. All callers (native and legacy tool loops, and the resume after an approval) look it up as a module global. The hook wraps it:

1. A call that is out of scope, or that the user already allowed with the same arguments (`dcc_pii_allowed` on the call, e.g. a resumed call), goes straight to upstream.
2. The string values of the arguments go to GLiNER (`POST <DCC_PII_GLINER_URL>/extract_entities`, the API anony-mate uses). Keys, numbers and hidden fields (`__labels__`, `__approval__`) are left out.
3. If GLiNER finds nothing at `DCC_PII_THRESHOLD` or above, the call runs as usual.
4. If it finds something, Open WebUI's confirmation dialog opens in the user's browser (`event_caller` with `{"type": "confirmation", "data": {"title", "message"}}`, a Markdown message):

   > **Personendaten im Tool-Aufruf**
   > Der Aufruf von **council_search_council** enthält möglicherweise Personendaten:
   > - E-Mail-Adresse: «hans.muster@example.ch»
   > - Person: «Hans Muster»
   >
   > Bestätigen Sie nur, wenn der Aufruf keine Personendaten enthält. Sonst brechen Sie ab.
   - **Confirm** runs the call.
   - **Cancel**, no answer within `DCC_PII_CONFIRM_TIMEOUT`, or no browser session (API clients) refuses it. The call is marked `failed`, and instead of the tool result the model gets: `Error: the user did not allow this tool call because its arguments may contain personal data (Person). Do not send these data to the tool again. Ask the user how to proceed, or retry without the personal data.`

   Either way a status line above the answer records the decision ("Personendaten im Aufruf von … (Person «Hans Muster»): erlaubt" / "abgelehnt"). It is saved with the message and still there after a reload.

**Why not Open WebUI's approval card.** Open WebUI 0.13 has its own approval (`requires_tool_approval`, the "Allow / Deny" card). It isn't usable here for two reasons:

- In v0.13.4 a forced approval only pauses the chat in mode `auto`. In mode `full` (our setting: `ENABLE_TOOL_PERMISSIONS` is off) the raised `ToolApprovalRequired` escapes the tool loop and the chat ends with "Error processing chat payload" (tried on a local stack).
- The card has no field for our own text.

The dialog works in every mode and carries our text. It is live only: it needs the open tab (the dialog is not restored after a reload; the call is refused after the timeout).

## Configuration

| Variable                       | Default                              |                                                                                                                                                                                                   |
| ------------------------------ | ------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `DCC_ENABLE_PII_TOOL_APPROVAL` | off                                  | Turns the hook on.                                                                                                                                                                                |
| `DCC_PII_GLINER_URL`           | (required)                           | GLiNER base URL. If unset while the hook is on, the installer fails: in production Open WebUI runs without the hook, and with `DCC_HOOKS_STRICT` it does not start.                               |
| `DCC_PII_GLINER_API_KEY`       | empty                                | Sent as `Authorization: Bearer …` (the Tyk key anony-mate uses).                                                                                                                                  |
| `DCC_PII_TOOL_TYPES`           | `mcp,external`                       | Tool types to check. `*` means all types, including built-in tools and workspace tools.                                                                                                           |
| `DCC_PII_TOOLS`                | empty                                | Tools to check whatever their type. A name ending in `_` is a prefix, e.g. `grossrat_` for all tools of an MCP server.                                                                            |
| `DCC_PII_SKIP_TOOLS`           | empty                                | Tools never checked (same syntax). Takes precedence over the two variables above.                                                                                                                 |
| `DCC_PII_LABELS`               | the seven types under "Entity types" | Comma-separated labels, or a JSON object `{"label": "description"}`. Labels other than the default ones are shown to the user as they are, so keep them German.                                   |
| `DCC_PII_THRESHOLD`            | `0.5`                                | Minimum GLiNER confidence.                                                                                                                                                                        |
| `DCC_PII_TIMEOUT`              | `5`                                  | Seconds per GLiNER request.                                                                                                                                                                       |
| `DCC_PII_CONFIRM_TIMEOUT`      | `600`                                | Seconds to wait for the user's answer; then the call is refused. Open WebUI itself waits without a limit (`WEBSOCKET_EVENT_CALLER_TIMEOUT` unset), so a closed tab would otherwise hold the chat. |
| `DCC_PII_FAIL_CLOSED`          | on                                   | When GLiNER fails (unreachable, error, unexpected answer): on asks the user, with a dialog saying the check failed; off runs the call.                                                            |

## Entity types

Seven types, with anony-mate-api's labels and German display names (`src/anony_mate_api/routers/entity_types_router.py`, `ENTITY_TYPES` at `a661156`; the dialog shows `person` as Person):

| Label            | Description sent to GLiNER                                                                                   |
| ---------------- | ------------------------------------------------------------------------------------------------------------ |
| `person`         | anony-mate's full description (covers "Herr Müller", initials, reversed names; excludes roles like Klientin) |
| `e-mail-adresse` | E-Mail-Adresse                                                                                               |
| `telefonnummer`  | Telefon- oder Mobilnummer                                                                                    |
| `adresse`        | Postadresse mit Strasse und Hausnummer                                                                       |
| `ahv-nummer`     | Schweizer AHV-Nummer (756.xxxx.xxxx.xx)                                                                      |
| `iban`           | IBAN oder Kontonummer                                                                                        |
| `geburtsdatum`   | Geburtsdatum einer Person                                                                                    |

**Why not all of anony-mate's descriptions.** anony-mate tuned its descriptions on long documents. In short tool-call texts, the real model (`fastino/gliner2-multi-v1`, local dcc-gliner-api, 2026-11-30, threshold 0.5) did worse with them. There are 18 cases in `tests/e2e/pii_tool_approval/gliner_cases.py`: 13 items of personal data in 12 texts, plus 6 texts without any.

| Descriptions                                 | Found                                                        | False alarms |
| -------------------------------------------- | ------------------------------------------------------------ | ------------ |
| anony-mate's for all seven types             | 8/13 (no e-mail address, AHV number, IBAN or street address) | 0            |
| short ones for all seven                     | 13/13                                                        | 0            |
| short ones, anony-mate's for `person` (used) | 13/13                                                        | 0            |

With all seven long descriptions in one request, texts without a person often came back empty, even at threshold 0.1. The same texts with only the number types found them at 1.0.

**Why not one of anony-mate's presets.** `default` and `legal` include `ort`, and `legal` also includes `organisation` and `datum`. In tool calls these would flag ordinary questions ("Vorstösse zum Veloverkehr in Riehen"). `full` has 26 types.

**Changing the types.** Before changing a description, run the cases against a live GLiNER. They exit 1 on a miss or a false alarm:

```bash
uv run python tests/e2e/pii_tool_approval/gliner_cases.py http://127.0.0.1:18150            # local dcc-gliner-api
uv run python tests/e2e/pii_tool_approval/gliner_cases.py <url> --labels candidate.json      # another label set
```

To try a different set without a new image, set `DCC_PII_LABELS` to a JSON object.

## Checked on a local stack (2026-11-30)

The built image (v0.13.4), in strict mode. A scripted model calls the first tool with the user's question, and a tiny MCP server echoes the query. GLiNER was first a stand-in with the same API, then the real dcc-gliner-api on a GPU (about 30 ms per check). Results:

- PII question → dialog with title, tool name and findings → Confirm → the MCP server got the call, and the status line says "erlaubt".
- Cancel → the MCP server got nothing, the model got the refusal, and the status line says "abgelehnt". The status line is still there after a reload.
- A question without PII runs without a dialog.
- With GLiNER down, the "check failed" dialog appears, and Confirm runs the call.

Not checked: the KIS GLiNER endpoint itself (not reachable from outside the intranet; the same service and model ran locally), real users' tool calls beyond the 18 cases, and Open WebUI's approval modes `ask`/`auto` (off in production).

## Open points

- **Public persons.** GLiNER flags the names of council members and other public persons as `Person`. A Grosser Rat search for a member would be asked about every time. Skip such servers (`DCC_PII_SKIP_TOOLS=grossrat_`), or check only the servers that send data outside the canton.
- **Latency.** One GLiNER request per checked tool call (short texts, sync endpoint).
- **Only Open WebUI.** Clients that call the MCP servers directly (bebbi-deep-research) are not covered; that would need a gateway in front of the servers.
- Not in the e2e workflow's hook list: the hook is off by default and needs a GLiNER endpoint.

## Upstream upgrade checklist

- `execute_tool_call(form_data, metadata, event_caller, tool_call, history=None)` is still a module global of `open_webui.utils.middleware`, called for every tool call and returning `(params, result, tool, tool_type)`. `metadata['tools'][name]` still holds the tool with its `type` (`middleware.py:3150` at v0.13.4, `:3218` at v0.13.5).
- The `confirmation` event with `title`/`message` (no `tool_call`) still opens the generic dialog (`Chat.svelte`, `type === 'confirmation'`), and `get_event_emitter(metadata)` still saves `status` events to the message.
- Unit tests: `tests/image/test_pii_tool_approval.py`, against a stub `execute_tool_call`, a fake GLiNER and a fake browser.
