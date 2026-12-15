"""The WAF reports of image/static/loader.js and their route, in a real browser, as a plain user (docs/waf-reports.md).

    uv run --group e2e python tests/e2e/image/waf_report.py [container]     # owui-image stack, admin from e2e_files.py

No test stack has an Airlock, so the browser plays it: Playwright answers two calls with the end of Airlock's error
page (HTTP 400, ``text/html``). One is a call the frontend makes itself while it loads (the folder list), which shows
that ``loader.js`` wraps ``fetch`` before Open WebUI uses it. The other is a file upload. The script then asserts the
two reports, that ``waf_report.py`` took them from the signed-in user (204) and refuses one without a session (401),
and, when a container name is given, the two log lines. Non-zero exit on a failed check.
"""

import contextlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
import uuid

from playwright.sync_api import sync_playwright

BASE = os.environ.get("OWUI_BASE", "http://127.0.0.1:18130")
CONTAINER = sys.argv[1] if len(sys.argv) > 1 else ""
ROUTE = "/api/v1/dcc/waf-report"
PASSWORD = "pw-test-1234"  # noqa: S105  test stack only
fails: list[str] = []


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)
    return bool(ok)


def call(method, path, body=None, token=None):
    h = {"Authorization": "Bearer " + token} if token else {}
    data = json.dumps(body).encode() if body is not None else None
    if data:
        h["Content-Type"] = "application/json"
    try:
        r = urllib.request.urlopen(urllib.request.Request(BASE + path, data, h, method=method), timeout=60)
    except urllib.error.HTTPError as e:
        return e.code, None
    raw = r.read()
    return r.status, json.loads(raw) if raw else None


def block_page(request_id: str) -> str:
    """The end of Airlock's error page as it is served."""
    return (
        '<!DOCTYPE html>\n<html lang="de"><head><title>400 Bad Request</title></head><body>\n'
        "<h2>Statuscode 400</h2><p>The server detected a syntax error in your request.</p>\n"
        f"<p>\n\n\t\t\tYour request ID was: {request_id}\n\n</p></body></html>"
    )


def request_id() -> str:
    return "e2e" + uuid.uuid4().hex[:24]  # 27 characters, as Airlock's


admin_login = {"email": "admin@example.com", "password": PASSWORD}
status, me = call("POST", "/api/v1/auths/signin", admin_login)
if status != 200:  # a fresh stack: the first account is the admin
    status, me = call("POST", "/api/v1/auths/signup", {"name": "A", **admin_login})
admin = me["token"]
email = f"waf-{uuid.uuid4().hex[:8]}@example.com"
call("POST", "/api/v1/auths/add", {"name": "WAF", "email": email, "password": PASSWORD, "role": "user"}, admin)
status, user = call("POST", "/api/v1/auths/signin", {"email": email, "password": PASSWORD})
tok = user["token"]
check(user["role"] == "user", "signed in as a plain user")

report = {"method": "POST", "path": "/api/v1/files/", "requestId": request_id()}
check(call("POST", ROUTE, report)[0] == 401, "a report without a session is refused (401)")

folders_id, upload_id = request_id(), request_id()
sent: list[tuple[int, dict]] = []  # (status, report) of every call to the report route


def on_response(response):
    if response.url.endswith(ROUTE):
        sent.append((response.status, json.loads(response.request.post_data or "{}")))


def reported(path: str) -> list[tuple[int, dict]]:
    return [(s, r) for s, r in sent if r.get("path") == path]


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page()
    page.on("response", on_response)
    html = "text/html; charset=UTF-8"
    page.route(
        re.compile(r"/api/v1/folders/(\?.*)?$"),
        lambda route: route.fulfill(status=400, content_type=html, body=block_page(folders_id)),
    )
    page.route(
        re.compile(r"/api/v1/files/\?"),
        lambda route: route.fulfill(status=400, content_type=html, body=block_page(upload_id)),
    )
    page.goto(BASE + "/auth")
    page.evaluate("t => localStorage.setItem('token', t)", tok)
    page.goto(BASE + "/")
    with contextlib.suppress(Exception):
        page.locator("#chat-input").wait_for(timeout=30000)
    for _ in range(30):
        if reported("/api/v1/folders/"):
            break
        page.wait_for_timeout(500)
    check(
        reported("/api/v1/folders/") == [(204, {"method": "GET", "path": "/api/v1/folders/", "requestId": folders_id})],
        f"a blocked call of the frontend itself is reported once and accepted ({reported('/api/v1/folders/')})",
    )

    # An upload as the frontend sends it (src/lib/apis/files/index.ts): fetch, multipart, query string.
    got = page.evaluate(
        """async () => {
            const data = new FormData();
            data.append('file', new Blob(['{"processors": []}'], { type: 'application/json' }), 'flow.json');
            const response = await fetch('/api/v1/files/?process=true', {
                method: 'POST',
                headers: { Authorization: `Bearer ${localStorage.token}` },
                body: data,
            });
            return { status: response.status, used: response.bodyUsed, text: await response.text() };
        }"""
    )
    check(
        got["status"] == 400 and got["used"] is False and upload_id in got["text"],
        "the page's own call still gets Airlock's answer with an unread body",
    )
    for _ in range(30):
        if reported("/api/v1/files/"):
            break
        page.wait_for_timeout(500)
    check(
        reported("/api/v1/files/") == [(204, {"method": "POST", "path": "/api/v1/files/", "requestId": upload_id})],
        f"the blocked upload is reported without its query string ({reported('/api/v1/files/')})",
    )
    browser.close()

check(
    all(set(r) == {"method", "path", "requestId"} for _, r in sent), "a report holds method, path and request id only"
)

if CONTAINER:
    log = subprocess.run(["docker", "logs", CONTAINER], capture_output=True, text=True, check=False)
    text = log.stdout + log.stderr
    for line in (
        f"[WAFReport] Blocked by the WAF: GET /api/v1/folders/ (request id {folders_id})",
        f"[WAFReport] Blocked by the WAF: POST /api/v1/files/ (request id {upload_id})",
    ):
        check(line in text, f"log line: {line}")
    check(email not in text.split(folders_id, 1)[-1], "the user is not in the log lines")

print()
if fails:
    print(f"{len(fails)} check(s) failed")
    sys.exit(1)
print("all checks passed")
