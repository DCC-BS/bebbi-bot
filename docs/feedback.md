# Feedback button

TextMate, AnonyMate, Transcribo and BS-Übersetzer have a feedback button from the Nuxt layer `feedback-control`
(DCC-BS/nuxt-layers): a form whose server route creates a GitHub issue in the feedback repository. Open WebUI is
Svelte, so the layer cannot be used. Bebbi Bot has the same flow in two files:

* `image/static/kdkp/feedback.js`: the button and the form in the browser.
* `image/site-packages/user_feedback.py`: the route that creates the issue (hook `user_feedback`).

No upstream file is patched and the frontend is not rebuilt.

## What the user sees

A "Feedback" tab at the right edge of the window, half way up (only the icon below 640 px). It opens a form in the
bottom right corner:

* a rating, the five faces of the other apps (`poor`, `okay`, `good`, `great`, `excellent`), required;
* a text, required, at most 4000 characters;
* on a chat page, "Kennung dieses Chats mitsenden", off by default;
* up to two images (PNG, JPEG, WebP, 4 MB each), chosen or pasted from the clipboard (Ctrl+V);
* "Das senden wir mit": the mail address, the area of Bebbi Bot, the software version, language, window size and
  browser, and that chat content is not sent.

The form is not modal: the chat stays usable, so text can be copied from it. Closing the form keeps what was entered;
it is cleared once the feedback was sent. German for a German interface, English for every other language.

The tab is not in a corner because the corners are Open WebUI's: on a window narrower than about 1200 px the chat
input reaches the right edge and a button bottom right covers the send button (seen at 900 px and 375 px on 0.13.5).

## What goes to GitHub

One issue per feedback in `DCC_FEEDBACK_REPO`, with the labels `<DCC_FEEDBACK_PROJECT>` and `feedback` and the
title `<project> - <first 50 characters>`, as the other apps create them:

```
Rating: good

Der Download-Knopf ist schwer zu finden.

Contact Email: anna.muster@bs.ch

Context:
- Page: chat
- Chat: 123e4567-e89b-12d3-a456-426614174000
- Open WebUI: 0.13.5
- Language: de-CH
- Viewport: 1440x900
- Browser: Mozilla/5.0 ...

Attachments:
- [Bildschirmfoto.png](https://github.com/DCC-BS/Feedback/blob/main/attachments/<uuid>.png)
```

* The mail address is always in the issue, so DCC can ask back; the form says so. It comes from the session, not
  from the form. The log line of a sent feedback has no user id.
* The chat ID is sent only when the user ticked its box. The content of a chat is never sent.
* `Page` is the first part of the path (`chat`, `workspace`, `admin`, ...), never an id.
* `@name` in the text gets a zero-width space after the `@`, so a feedback notifies nobody on GitHub.
* Images are committed to `attachments/` of the repository under a random name (as `feedback-control` does). A commit
  stays in the repository's history: the form warns against personal data and confidential documents, and
  `DCC_ENABLE_FEEDBACK_ATTACHMENTS=False` removes the image field.

## The route

`GET /api/v1/dcc/feedback` answers `{"enabled": true, "attachments": ..., "max_files": 2, "max_file_bytes": 4000000,
"max_message": 4000}`. The script shows the tab only on this answer. With the hook off, Open WebUI's single-page app
answers the path with its HTML page, and the tab stays away.

`POST /api/v1/dcc/feedback` takes `multipart/form-data` (as Open WebUI's own file upload, which passes the WAF; a
base64 body may not): `rating`, `message`, `page`, `chat_id`, `language`, `viewport` and the files as
`attachments`. It answers 201, or a German `detail`:

| Status | When |
|---|---|
| 400 | no rating, no text, text too long, more than two files, a file that is not PNG, JPEG or WebP by its first bytes |
| 401 / 403 | not signed in / account not activated (Open WebUI's own `get_current_user` and `get_verified_user`, before the body is read) |
| 413 | body over 8.1 MB (declared or streamed) or an image over 4 MB |
| 429 | more than 5 feedbacks of one user in 10 minutes (counted per pod) |
| 502 | GitHub refused or was not reached; the log has GitHub's status and message, never the feedback text |

Context fields that do not look right (`page`, `chat_id`, `language`, `viewport`) are dropped, not refused.

If an image was committed and the issue then fails, the image stays in the repository without an issue.

## Configuration

The hook is on when the token is set.

| Variable | Default | Meaning |
|---|---|---|
| `DCC_FEEDBACK_GITHUB_TOKEN` | unset (hook off) | Token for the feedback repository. A fine-grained token for that one repository with **Issues: write** and, for images, **Contents: write** |
| `DCC_FEEDBACK_REPO` | `DCC-BS/Feedback` | `<owner>/<repository>` |
| `DCC_FEEDBACK_PROJECT` | `Bebbi Bot` | Label and start of the title (`FEEDBACK_PROJECT` in the other apps) |
| `DCC_ENABLE_FEEDBACK_ATTACHMENTS` | on | Off: no image field, images are refused |
| `DCC_FEEDBACK_GITHUB_API` | `https://api.github.com` | For the e2e stub |

A token with surrounding whitespace or a malformed repository is an ERROR at startup: the hook counts as failed
(`[PostImport] hook _install_user_feedback ... FAILED`) and the route is not added.

In Kubernetes (the deployment values, `apps/ki-app-openweb-ui`): the token is the Key Vault secret
`github-feedback-token`, the same one the other DCC apps use. The ExternalSecret `openweb-ui-credentials` reads it as
`feedback-github-token`, and `values.yaml` passes that to open-webui as `DCC_FEEDBACK_GITHUB_TOKEN`. `api.github.com`
is reached through `HTTPS_PROXY` (`trust_env` is on, as for the Entra group sync), so it must not be in `NO_PROXY`.
The label `Bebbi Bot` should exist in the repository.

## How the script is wired

`loader.js` (which Open WebUI's `app.html` loads on every page, see [file-downloads.md](file-downloads.md)) appends
`<script src="/static/kdkp/feedback.js">`. The CSP allows both (`script-src 'self'`, `style-src 'unsafe-inline'` for
the style element, `connect-src 'self'`; [csp.md](csp.md)).

Everything is in a shadow root on `<body>` (`#kdkp-feedback`), so Open WebUI's CSS does not reach the form and the
form's CSS does not reach Open WebUI. Unlike the download buttons it reads no Open WebUI markup. It depends on:

| What | Used for |
|---|---|
| `localStorage.token` | `Authorization` header; the tab shows once a token is there (looked at every 1.5 s, because the login does not reload the page) |
| `dark` class and `lang` of `<html>` | colours and language |
| the path (`/auth`, `/c/<id>`) | no tab on the login page; chat ID checkbox |
| z-index 40 | above the chat, below Open WebUI's menus and dialogs (50 and more) |

Keys, pastes and drops inside the form do not reach `window`, where Open WebUI has shortcuts.

## Check it in a browser

`tests/e2e/image/feedback_button.py` (Playwright, owui-image stack) signs in as a plain user and asserts: no tab
before the login, the tab and the form on a chat page, typing stays out of the chat input, an attached image, the
thanks after sending, and what arrived at `tests/e2e/image/github_stub.py` (the stack sets `DCC_FEEDBACK_GITHUB_API`
to it): the image under a random name, then the issue with rating, text, the session's address, page, chat ID and
version. Passed on 0.13.5. Run it on every Open WebUI upgrade.

`.github/workflows/image-e2e.yml` checks that the hook installs in strict mode and that the route answers 401
without a login.
