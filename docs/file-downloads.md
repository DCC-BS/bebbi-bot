# Download buttons for files in chats

Our office tools and Deep Research attach the files they create to the answer as file chips
(`kdkp_office.chat_files.attach`, `chat:message:files`). In Open WebUI a click on a chip opens a preview, and the only
download link there is the file name in the preview's header. Users do not find it. The model cannot write the
link into its answer either: it often got the URL wrong.

`image/static/loader.js` adds two buttons in the browser:

* **In the chip** of an assistant message: a download icon at its right edge. One click downloads the file; a click
  on the rest of the chip still opens the preview.
* **In the preview header**: a "Herunterladen" button next to the close button, in every file preview (also for
  uploaded files and knowledge files). The label follows the interface language (de, en, fr, it; English for others).

Both buttons link to `/api/v1/files/<id>/content?attachment=true`, which sends `Content-Disposition: attachment`
for every file type (PDF included) and authenticates with the session cookie. The file id comes from Open WebUI, never
from model output: the preview button reads it from the preview's own file link, the chip button from the chat
(`GET /api/v1/chats/<id>`, fetched once per chat and again at most every 2 s when a chip has no match, e.g. a file
attached while the answer streams). A chip gets a button only if the file at its position in the message has the
chip's name, so a mismatch leaves the chip without a button instead of linking the wrong file. Temporary chats
(no saved chat) and shared chats (`/s/...`) get no chip button; the preview button still works there.

## How it is wired

Open WebUI's `app.html` loads `/static/loader.js` on every page; upstream ships it empty. `image/Dockerfile` copies
`image/static/` to `/app/build/static/`, and Open WebUI copies that to its static directory at startup, so our file
replaces upstream's. The CSP allows it (`script-src 'self'`, [csp.md](csp.md)). No upstream file is patched and the
frontend is not rebuilt.

The script watches the page with a `MutationObserver` (debounced to one scan per 150 ms) and depends on Open WebUI's
markup:

| What | Selector (v0.13.5, unchanged since v0.13.4) | Upstream source |
|---|---|---|
| File chip in an answer | `.chat-assistant div.overflow-x-auto.flex-wrap > div > div.relative.group > button` | `ResponseMessage.svelte` (files row), `common/FileItem.svelte` |
| Message id | closest `[id^="message-"]` | `ResponseMessage.svelte` |
| File name in the chip | `.truncate` inside the chip button | `common/FileItem.svelte` (`small`) |
| Preview header, file link | `[role="dialog"] .pb-2 > .flex.items-start.justify-between a[href]` | `common/FileItemModal.svelte`, `common/Modal.svelte` |

If an upgrade changes one of these, the buttons disappear; nothing else breaks. Check them on every Open WebUI
upgrade. `tests/e2e/image/download_buttons.py` (Playwright, owui-image stack) does it as a plain user: it saves a chat with a file on the reply, opens it, and asserts the chip selector, the button in the chip (href and the downloaded file name) and the button in the preview header. Passed on 0.13.5, where `ResponseMessage.svelte`, `FileItem.svelte` and `FileItemModal.svelte` only changed colour class names. `loader.js` reads `GET /api/v1/chats/{id}` → `chat.history.messages`, which 0.13.5 rebuilds from `chat_message` rows (see [image.md](image.md#chat-history-since-0135)).

## Check it in a browser

`tests/e2e/file_downloads/check_ui.py` (Playwright) puts a 6,000-row workbook and a deck with sections into a chat on the image e2e stack (`tests/e2e/seeder/compose.yml` with `compose.image.yml`) and asserts the download button in both chips, "Herunterladen" in the preview header and the two previews. Passed on the built 0.13.4 image: all selectors of the table above still match (`ResponseMessage.svelte` still renders `chat-{role}` and the files row, `FileItem.svelte` the `relative group` chip, `FileItemModal.svelte` the `.pb-2 > .flex.items-start.justify-between` header), the xlsx preview renders from the 0.13.4 `ExcelPreview` and the deck with sections shows three slides.

## Check it locally

`tests/e2e/file_downloads/seed.py` creates a chat with a Word and an Excel file on an Open WebUI that serves our
`loader.js` (instructions in the script). Open the chat: each chip shows the download icon, the icon downloads the
file, the chip opens the preview, and the preview shows "Herunterladen" (with `?lang=en-US`: "Download"). Check light
and dark mode.
