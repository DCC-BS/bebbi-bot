"""The download buttons of image/static/loader.js against Open WebUI 0.13.5's markup, in a real browser, as a plain user.

    uv run --group e2e python tests/e2e/image/download_buttons.py <some.xlsx>     # owui-image stack, admin from e2e_files.py

loader.js reads three things: the chat from ``GET /api/v1/chats/{id}`` (``chat.history.messages[id].files``), the file chip
of an assistant message (``CHIP`` selector) and the header of the file preview dialog. If a selector or the API shape
stops matching, the buttons vanish and nothing else breaks, so only a browser shows it. Non-zero exit on a failed check.
"""

import contextlib
import json
import sys
import urllib.request
import uuid
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:18130"
XLSX = Path(sys.argv[1])
fails: list[str] = []


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)
    return bool(ok)


def call(method, path, body=None, token=None, raw=None, ctype="application/json"):
    h = {"Authorization": "Bearer " + token} if token else {}
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    if data:
        h["Content-Type"] = ctype
    r = urllib.request.urlopen(urllib.request.Request(BASE + path, data, h, method=method), timeout=60)
    return json.loads(r.read() or b"null")


admin = call("POST", "/api/v1/auths/signin", {"email": "admin@example.com", "password": "pw-test-1234"})["token"]
email = f"dl-{uuid.uuid4().hex[:8]}@example.com"
call("POST", "/api/v1/auths/add", {"name": "DL", "email": email, "password": "pw-test-1234", "role": "user"}, admin)
user = call("POST", "/api/v1/auths/signin", {"email": email, "password": "pw-test-1234"})
tok = user["token"]
check(user["role"] == "user", "signed in as a plain user")

boundary = "----b" + uuid.uuid4().hex
body = (
    (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="Bericht.xlsx"\r\n'
        "Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n"
    ).encode()
    + XLSX.read_bytes()
    + f"\r\n--{boundary}--\r\n".encode()
)
f = call(
    "POST",
    "/api/v1/files/?process=false",
    token=tok,
    raw=body,
    ctype=f"multipart/form-data; boundary={boundary}",
)
u1, a1 = str(uuid.uuid4()), str(uuid.uuid4())
item = {"type": "file", "id": f["id"], "url": f["id"], "name": "Bericht.xlsx", "size": 10}
history = {
    "currentId": a1,
    "messages": {
        u1: {"id": u1, "parentId": None, "childrenIds": [a1], "role": "user", "content": "Erstelle", "timestamp": 1},
        a1: {
            "id": a1,
            "parentId": u1,
            "childrenIds": [],
            "role": "assistant",
            "content": "Fertig.",
            "done": True,
            "model": "gemma-4-31b",
            "timestamp": 2,
            "files": [item],
        },
    },
}
chat = call("POST", "/api/v1/chats/new", {"chat": {"title": "dl", "models": ["gemma-4-31b"], "history": history}}, tok)

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page()
    page.goto(BASE + "/auth")
    page.evaluate("t => localStorage.setItem('token', t)", tok)
    page.goto(f"{BASE}/c/{chat['id']}")
    chip = page.locator(".chat-assistant div.overflow-x-auto.flex-wrap > div > div.relative.group > button")
    chip.first.wait_for(timeout=30000)
    check(chip.count() == 1, f"the file chip matches loader.js's CHIP selector ({chip.count()})")
    dl = page.locator("a.kdkp-dl-chip")
    with contextlib.suppress(Exception):
        dl.first.wait_for(timeout=15000)
    check(dl.count() == 1, f"download button inside the chip ({dl.count()})")
    if dl.count():
        check(
            dl.first.get_attribute("href") == f"/api/v1/files/{f['id']}/content?attachment=true",
            "chip button points at the file of the saved message",
        )
        with page.expect_download() as download:
            dl.first.click()
        check(
            download.value.suggested_filename.endswith(".xlsx"), f"click downloads {download.value.suggested_filename}"
        )
    chip.first.click()
    modal = page.locator("a.kdkp-dl-modal")
    with contextlib.suppress(Exception):
        modal.first.wait_for(timeout=15000)
    check(modal.count() == 1, f"'Herunterladen' button in the file preview header ({modal.count()})")
    browser.close()

call("DELETE", f"/api/v1/chats/{chat['id']}", token=tok)
print()
if fails:
    print(f"{len(fails)} check(s) failed")
    sys.exit(1)
print("all checks passed")
