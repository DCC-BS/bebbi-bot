"""The feedback button of image/static/kdkp/feedback.js and its route, in a real browser, as a plain user (docs/feedback.md).

    uv run --group e2e python tests/e2e/image/feedback_button.py     # owui-image stack, admin from e2e_files.py

The script reads no Open WebUI markup, but it relies on ``localStorage.token``, on the route that ``user_feedback.py``
puts in front of the single-page app, and on its own keys not reaching Open WebUI's shortcuts. GitHub is
``github_stub.py`` (``DCC_FEEDBACK_GITHUB_API`` in compose.yml). Non-zero exit on a failed check.
"""

import contextlib
import json
import os
import sys
import urllib.request
import uuid

from playwright.sync_api import sync_playwright

BASE = os.environ.get("OWUI_BASE", "http://127.0.0.1:18130")
STUB = os.environ.get("GITHUB_STUB", "http://127.0.0.1:18151")
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
TEXT = "Browser-Check: Der Download-Knopf ist schwer zu finden."
fails: list[str] = []


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)
    return bool(ok)


def call(method, url, body=None, token=None):
    h = {"Authorization": "Bearer " + token} if token else {}
    data = json.dumps(body).encode() if body is not None else None
    if data:
        h["Content-Type"] = "application/json"
    r = urllib.request.urlopen(urllib.request.Request(url, data, h, method=method), timeout=60)
    return json.loads(r.read() or b"null")


admin = call("POST", BASE + "/api/v1/auths/signin", {"email": "admin@example.com", "password": "pw-test-1234"})["token"]
email = f"fb-{uuid.uuid4().hex[:8]}@example.com"
call(
    "POST",
    BASE + "/api/v1/auths/add",
    {"name": "FB", "email": email, "password": "pw-test-1234", "role": "user"},
    admin,
)
tok = call("POST", BASE + "/api/v1/auths/signin", {"email": email, "password": "pw-test-1234"})["token"]
chat = call(
    "POST", BASE + "/api/v1/chats/new", {"chat": {"title": "fb", "models": ["x"], "history": {"messages": {}}}}, tok
)
call("DELETE", STUB + "/requests")

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page()
    page.goto(BASE + "/auth")
    page.wait_for_timeout(4000)
    check(page.locator("#kdkp-feedback").count() == 0, "no button before the login")

    page.evaluate("t => localStorage.setItem('token', t)", tok)
    page.goto(f"{BASE}/c/{chat['id']}")
    tab = page.locator("#kdkp-feedback button.open")  # Playwright's CSS reaches into the open shadow root
    with contextlib.suppress(Exception):
        tab.wait_for(timeout=30000)
    if check(tab.count() == 1 and tab.is_visible(), "the Feedback tab shows for a signed-in user"):
        tab.click()
        form = page.locator("#kdkp-feedback form.panel")
        check(form.is_visible(), "the tab opens the form")
        check(form.locator("label.check").count() == 1, "on a chat page, the chat ID checkbox")
        check("e-mail" in form.locator(".sent").inner_text().lower(), "the form says that the mail address is sent")
        form.locator("label.rating").nth(2).click()
        form.locator("textarea").click()
        page.keyboard.type(TEXT)
        chat_input = page.locator("#chat-input")
        check(
            chat_input.count() == 1 and TEXT[:10] not in chat_input.inner_text(), "typing stays out of the chat input"
        )
        for box in form.locator("label.check input").all():
            box.check()
        form.locator("input[type=file]").set_input_files({
            "name": "Bildschirmfoto.png",
            "mimeType": "image/png",
            "buffer": PNG,
        })
        check(form.locator("ul.files li").count() == 1, "the chosen image is listed")
        form.locator("button.send").click()
        thanks = page.locator("#kdkp-feedback .thanks")
        with contextlib.suppress(Exception):
            thanks.wait_for(timeout=15000)
        check(thanks.count() == 1, "the form thanks after sending")
    browser.close()

got = call("GET", STUB + "/requests")
if check(
    [r["method"] for r in got] == ["PUT", "POST"],
    f"GitHub got the image, then the issue ({[r['method'] for r in got]})",
):
    upload, issue = got
    body = issue["body"]["body"]
    check(
        upload["path"].endswith(".png") and "Bildschirmfoto" not in upload["path"], "image stored under a random name"
    )
    check(all(r["authorized"] for r in got), "both calls carry the token")
    check(issue["body"]["labels"][1] == "feedback", f"labels {issue['body']['labels']}")
    check(
        body.startswith(f"Rating: good\n\n{TEXT}\n\nContact Email: {email}"), "rating, text and the session's address"
    )
    check(f"- Page: chat\n- Chat: {chat['id']}\n- Open WebUI: " in body, "page, chat ID and version in the context")
    check("- [Bildschirmfoto.png](https://" in body, "the image is linked")

call("DELETE", f"{BASE}/api/v1/chats/{chat['id']}", token=tok)
print()
if fails:
    print(f"{len(fails)} check(s) failed")
    sys.exit(1)
print("all checks passed")
