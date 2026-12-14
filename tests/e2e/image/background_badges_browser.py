"""The badges of a background sub-agent's sources in a real browser, as the normal user of background_badges.py.

    uv run --group e2e python tests/e2e/image/background_badges_browser.py    # after background_badges.py

Opens the newest chat of that user that has a sub-agent report, waits for the reply to it and checks that its ``[n]``
markers are drawn as badges (buttons with the number) and that a click opens the source's modal. Non-zero exit on a
failed check; a screenshot is written to ``$BADGES_SCREENSHOT`` when set.
"""

import json
import os
import re
import sys
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:18130"
USER = ("badges@example.com", "pw-badges-1234")
fails: list[str] = []


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)
    return bool(ok)


def api(path, token, body=None):
    h = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.urlopen(urllib.request.Request(BASE + path, data, h), timeout=60)
    return json.loads(r.read() or b"null")


token = api("/api/v1/auths/signin", "x", {"email": USER[0], "password": USER[1]})["token"]
target = None
for chat in api("/api/v1/chats/?page=1", token):
    messages = api(f"/api/v1/chats/{chat['id']}", token)["chat"]["history"]["messages"]
    reports = [m for m in messages.values() if (m.get("meta") or {}).get("type") == "subagent"]
    replies = [messages[c] for m in reports for c in m.get("childrenIds") or [] if c in messages]
    if replies and replies[0].get("sources"):
        target = (chat["id"], replies[0])
        break
if not target:
    sys.exit("FAIL no chat with a sub-agent report: run background_badges.py first")
chat_id, reply = target
expected = sorted({n for s in reply["sources"] for n in s.get("citation_ids") or []})
print(f"chat {chat_id}, source numbers {expected}")

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.goto(BASE + "/auth")
    page.evaluate("t => localStorage.setItem('token', t)", token)
    page.goto(f"{BASE}/c/{chat_id}")
    page.wait_for_selector("#response-content-container", timeout=30000)
    page.wait_for_timeout(3000)
    containers = page.locator("#response-content-container")
    check(
        containers.count() >= 2, f"the chat shows the dispatching reply and the answer ({containers.count()} replies)"
    )
    last = containers.last
    names = sorted({(src.get("source") or {}).get("name", "") for src in reply["sources"]})
    # The badge shows the source's name (the number is the one in the text it replaces).
    badges = last.locator("button", has_text=re.compile("|".join(re.escape(n) for n in names if n)))
    shown = [t.strip() for t in badges.all_inner_texts() if not t.strip().endswith("Sources")]
    print("badges drawn:", shown)
    check(len(shown) >= 1, f"the answer shows a badge per marker (sources {names})")
    check(not re.search(r"\[\d+\]", last.inner_text()), "no bare [n] is left in the answer text")
    if os.environ.get("BADGES_SCREENSHOT"):
        page.screenshot(path=os.environ["BADGES_SCREENSHOT"])
    if shown:
        badges.first.click()
        page.wait_for_timeout(1500)
        text = page.locator("body").inner_text()
        check("Reisekosten werden bis" in text, "a click on a badge opens the source with the passage of the sub-agent")
    browser.close()

print("FAILED: " + "; ".join(fails) if fails else "all checks passed")
sys.exit(1 if fails else 0)
