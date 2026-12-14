"""Browser check of image/static/loader.js and the file previews against a stack with the built image (docs/file-downloads.md).

Against the compose stack of tests/e2e/seeder (compose.image.yml), signed in as the seeder e2e admin:

    OWUI_BASE_URL=http://127.0.0.1:18131 uv run --group e2e python tests/e2e/file_downloads/check_ui.py

Puts a 6,000-row workbook and a deck with sections into a chat as an assistant answer, opens it in Chromium and asserts:
a download button in each file chip, "Herunterladen" in the preview header, the workbook and the deck preview.
PLAYWRIGHT_CHROMIUM_EXECUTABLE: a Chromium to use instead of Playwright's own. Exits non-zero on a failed check.
"""

import io
import os
import re
import sys
import time
import uuid
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "seeder"))
import openpyxl
from e2e import BASE, admin_token, req, upload
from playwright.sync_api import sync_playwright
from pptx import Presentation

# files
wb = openpyxl.Workbook()
ws = wb.active
ws.title = "Big"
for i in range(6000):
    ws.append([i, f"row {i}", i * 1.5])
b = io.BytesIO()
wb.save(b)
xlsx = b.getvalue()

prs = Presentation()
for t in ("One", "Two", "Three"):
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = t
ids = [s.slide_id for s in prs.slides]
b = io.BytesIO()
prs.save(b)
zin = zipfile.ZipFile(io.BytesIO(b.getvalue()))
out = io.BytesIO()
sec = (
    '<p:extLst xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:ext uri="{521415D9-36F7-43E2-AB2F-B90AF26B5E84}"><p14:sectionLst xmlns:p14="http://schemas.microsoft.com/office/powerpoint/2010/main">'
    '<p14:section name="A" id="{11111111-1111-1111-1111-111111111111}"><p14:sldIdLst><p14:sldId id="@@"/></p14:sldIdLst></p14:section>'
    '<p14:section name="B" id="{22222222-2222-2222-2222-222222222222}"><p14:sldIdLst><p14:sldId id="@@"/><p14:sldId id="@@"/></p14:sldIdLst></p14:section>'
    "</p14:sectionLst></p:ext></p:extLst>"
)
for slide_id in ids:
    sec = sec.replace("@@", str(slide_id), 1)
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zo:
    for it in zin.infolist():
        d = zin.read(it.filename)
        if it.filename == "ppt/presentation.xml":
            t = d.decode()
            t = re.sub(r"<p:extLst>.*?</p:extLst>", "", t, flags=re.S)
            t = t.replace("</p:presentation>", sec + "</p:presentation>")
            d = t.encode()
        zo.writestr(it, d)
pptx = out.getvalue()

tok = admin_token()
files = []
for name, data in (("big.xlsx", xlsx), ("sections.pptx", pptx)):
    up = upload(tok, name, data)
    fo = req("GET", f"/api/v1/files/{up}", token=tok)
    files.append({
        "type": "file",
        "file": fo,
        "id": up,
        "url": up,
        "content_type": "application/octet-stream",
        "name": name,
        "size": len(data),
        "status": "uploaded",
    })
uid, aid = str(uuid.uuid4()), str(uuid.uuid4())
now = int(time.time())
msgs = {
    uid: {"id": uid, "parentId": None, "childrenIds": [aid], "role": "user", "content": "x", "timestamp": now},
    aid: {
        "id": aid,
        "parentId": uid,
        "childrenIds": [],
        "role": "assistant",
        "content": "Hier die Dateien.",
        "model": "x",
        "done": True,
        "timestamp": now,
        "files": files,
    },
}
chat = req(
    "POST",
    "/api/v1/chats/new",
    {
        "chat": {
            "title": "files",
            "models": ["x"],
            "history": {"messages": msgs, "currentId": aid},
            "messages": list(msgs.values()),
        }
    },
    token=tok,
)
fails = []


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    (not ok) and fails.append(what)


with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None)
    pg = b.new_page(viewport={"width": 1400, "height": 900})
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/auth")
    pg.fill("input#email", "admin@test.local")
    pg.fill("input#password", "testpass-admin")
    pg.click("button[type=submit]")
    pg.wait_for_url(BASE + "/")
    ok = pg.get_by_role("button", name=re.compile("Let.s Go"))
    if ok.count():
        ok.click()
    pg.goto(BASE + "/c/" + chat["id"])
    pg.wait_for_timeout(3000)
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(500)
    dl = pg.locator("a.kdkp-dl-chip")
    check(dl.count() == 2, f"download buttons in the file chips: {dl.count()}")
    check(
        all(
            "attachment=true" in (pg.locator("a.kdkp-dl-chip").nth(i).get_attribute("href") or "")
            for i in range(dl.count())
        ),
        "chip links carry attachment=true",
    )
    pg.locator(".chat-assistant div.overflow-x-auto.flex-wrap > div > div.relative.group > button").nth(0).click()
    pg.wait_for_timeout(3000)
    check(pg.locator("a.kdkp-dl-modal").count() == 1, "Herunterladen button in the xlsx preview header")
    pg.get_by_text("Preview", exact=True).click()
    pg.wait_for_timeout(3000)
    body = pg.locator("[role=dialog]").inner_text()
    check("row 100" in body, "xlsx preview shows the first rows of the 6,000-row sheet")
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(500)
    pg.locator(".chat-assistant div.overflow-x-auto.flex-wrap > div > div.relative.group > button").nth(1).click()
    pg.wait_for_timeout(5000)
    check(pg.locator("a.kdkp-dl-modal").count() == 1, "Herunterladen button in the pptx preview header")
    pg.get_by_text("Preview", exact=True).click()
    pg.wait_for_timeout(6000)
    check(
        pg.locator("[role=dialog]").inner_text().count("1 / 3") == 1, "pptx with sections: three slides in the preview"
    )
    check(not errors, f"no page errors {errors[:2]}")
sys.exit(1 if fails else 0)
