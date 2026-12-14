"""Test chat for the download buttons of image/static/loader.js (docs/file-downloads.md).

Against a running Open WebUI with our loader.js, e.g. upstream's image with the file mounted:

    docker run -d --name owui-downloads -p 127.0.0.1:18390:8080 \
      -v "$PWD/image/static/loader.js:/app/build/static/loader.js:ro" \
      -e WEBUI_SECRET_KEY=downloads-e2e -e ENABLE_OLLAMA_API=false -e ENABLE_OPENAI_API=false \
      -e BYPASS_EMBEDDING_AND_RETRIEVAL=true -e DEFAULT_LOCALE=de-DE ghcr.io/open-webui/open-webui:<tag>-slim
    uv run python tests/e2e/file_downloads/seed.py [base url]

Creates the first (admin) account, a Word and an Excel file, and a chat whose answer carries both the way
kdkp_office.chat_files.attach does. Prints the chat URL and a sign-in snippet for the browser console; the password
is random and only printed there. Loader.js changes need a container restart: Open WebUI copies the file at startup.
"""

import io
import json
import sys
import time
import uuid

import httpx
from docx import Document
from openpyxl import Workbook

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:18390"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def word() -> bytes:
    document = Document()
    document.add_heading("Quartalsbericht Q3", 1)
    document.add_paragraph("Die Zahlen des dritten Quartals im Überblick.")
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


def excel() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    for row in (("Monat", "Anfragen"), ("Juli", 120), ("August", 98), ("September", 143)):
        sheet.append(row)
    buf = io.BytesIO()
    workbook.save(buf)
    return buf.getvalue()


def main() -> None:
    for _ in range(90):
        try:
            if httpx.get(f"{BASE}/health", timeout=2).status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(2)
    email, password = "downloads-e2e@example.test", uuid.uuid4().hex
    signup = httpx.post(f"{BASE}/api/v1/auths/signup", json={"name": "Test", "email": email, "password": password})
    signup.raise_for_status()
    headers = {"Authorization": f"Bearer {signup.json()['token']}"}

    items = []
    for name, content_type, data in (("Quartalsbericht_Q3.docx", DOCX, word()), ("Anfragen_Q3.xlsx", XLSX, excel())):
        upload = httpx.post(
            f"{BASE}/api/v1/files/?process=false", headers=headers, files={"file": (name, data, content_type)}
        )
        upload.raise_for_status()
        file_id = upload.json()["id"]
        items.append({
            "type": "file",
            "id": file_id,
            "url": file_id,
            "name": name,
            "size": len(data),
            "content_type": content_type,
        })

    user_id, answer_id, now = str(uuid.uuid4()), str(uuid.uuid4()), int(time.time())
    messages = {
        user_id: {
            "id": user_id,
            "parentId": None,
            "childrenIds": [answer_id],
            "role": "user",
            "content": "Erstelle mir einen Bericht und eine Tabelle zu Q3.",
            "timestamp": now,
        },
        answer_id: {
            "id": answer_id,
            "parentId": user_id,
            "childrenIds": [],
            "role": "assistant",
            "content": "Hier sind der Bericht als Word-Datei und die Zahlen als Excel-Tabelle.",
            "files": items,
            "model": "test",
            "done": True,
            "timestamp": now,
        },
    }
    chat = {
        "title": "Download-Test",
        "models": ["test"],
        "history": {"messages": messages, "currentId": answer_id},
        "messages": list(messages.values()),
    }
    created = httpx.post(f"{BASE}/api/v1/chats/new", headers=headers, json={"chat": chat})
    created.raise_for_status()

    credentials = json.dumps({"email": email, "password": password})
    print(f"Chat: {BASE}/c/{created.json()['id']}")
    print(f"Sign in (browser console on {BASE}/auth), then open the chat:")
    print(
        "fetch('/api/v1/auths/signin', {method: 'POST', headers: {'Content-Type': 'application/json'}, "
        f"body: '{credentials}'}}).then(r => r.json()).then(j => {{ localStorage.token = j.token; }})"
    )


if __name__ == "__main__":
    main()
