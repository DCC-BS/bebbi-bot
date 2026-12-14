"""Our readers and writers of chat messages against the real Open WebUI of the owui-image stack (compose.yml).

    uv run python tests/e2e/image/chat_history.py        # needs e2e_files.py to have created the admin first

Since 0.13.5 the migration 5e7a2c9d4b13 moves ``chat.chat['history']`` into ``chat_message`` rows and strips it from the
blob; ``Chats.get_chat_by_id`` and ``GET /api/v1/chats/{id}`` rebuild ``chat.history`` from the rows. This creates a chat
through the API as the frontend does and checks (1) the storage (raw SQL: no history in the blob, one row per message),
(2) what the browser script ``loader.js`` reads (``data.chat.history.messages[id].files``), (3) every Chats call we make
inside the container: ``kdkp_office.chat_files`` (``chat_files``, ``reply_files``, ``attach``), ``rag_subagents``
(``child_sources``), ``dr_delivery`` (``get_message_by_id_and_message_id``, ``upsert_message_to_chat_by_id_and_message_id``)
and ``kdkp_web_utils.collect_source_keys`` (``get_message_metadata``). Non-zero exit on a failed check.
"""

import json
import subprocess
import sys
import urllib.error
import urllib.request
import uuid

BASE = "http://127.0.0.1:18130"
CONTAINER = "owui-image-owui-1"
DB = ["docker", "exec", "owui-image-db-1", "psql", "-U", "owui", "-d", "owui", "-t", "-A", "-c"]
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
        return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, None


def sql(query):
    return subprocess.run([*DB, query], capture_output=True, text=True, check=True).stdout.strip()


st, me = call("POST", "/api/v1/auths/signin", {"email": "admin@example.com", "password": "pw-test-1234"})
if st != 200:
    sys.exit("FAIL no admin: run e2e_files.py first")
tok = me["token"]

# A chat as the frontend saves it: user message, assistant reply with a file, and sources.
chat_id_hint = str(uuid.uuid4())
u1, a1, u2, a2 = (str(uuid.uuid4()) for _ in range(4))
file = {"type": "file", "id": "file-1", "url": "file-1", "name": "Bericht.docx", "size": 10}
history = {
    "currentId": a2,
    "messages": {
        u1: {
            "id": u1,
            "parentId": None,
            "childrenIds": [a1],
            "role": "user",
            "content": "Erstelle einen Bericht",
            "timestamp": 1700000000,
        },
        a1: {
            "id": a1,
            "parentId": u1,
            "childrenIds": [u2],
            "role": "assistant",
            "content": "Hier [1].",
            "done": True,
            "model": "m",
            "timestamp": 1700000001,
            "files": [file],
            "sources": [
                {
                    "source": {"id": "s1", "name": "S"},
                    "document": ["d"],
                    "metadata": [{"source": "s1"}],
                    "citation_ids": [1],
                }
            ],
        },
        u2: {
            "id": u2,
            "parentId": a1,
            "childrenIds": [a2],
            "role": "user",
            "content": "Ändere ihn",
            "timestamp": 1700000002,
        },
        a2: {
            "id": a2,
            "parentId": u2,
            "childrenIds": [],
            "role": "assistant",
            "content": "",
            "done": False,
            "model": "m",
            "timestamp": 1700000003,
        },
    },
}
st, chat = call(
    "POST",
    "/api/v1/chats/new",
    {"chat": {"title": "e2e history", "models": ["m"], "history": history, "messages": [], "params": {}}},
    tok,
)
check(st == 200 and chat and chat.get("id"), f"chat created ({st})")
cid = chat["id"]

# 1. storage
blob = sql(f"select chat::jsonb ? 'history' from chat where id = '{cid}'")
rows = sql(f"select count(*) from chat_message where chat_id = '{cid}'")
check(blob == "f", f"no history in the chat blob (chat.chat has 'history': {blob})")
check(rows == "4", f"one chat_message row per message ({rows})")
check(
    sql(f"select current_message_id from chat where id = '{cid}'") == a2,
    "chat.current_message_id is the current message",
)

# 2. what loader.js reads
st, got = call("GET", f"/api/v1/chats/{cid}", token=tok)
messages = ((got or {}).get("chat") or {}).get("history", {}).get("messages", {})
check(
    st == 200 and set(messages) == {u1, a1, u2, a2}, "GET /api/v1/chats/{id}: chat.history.messages has every message"
)
check(
    [f.get("name") for f in messages.get(a1, {}).get("files", [])] == ["Bericht.docx"],
    "loader.js: messages[id].files of the reply",
)
check(got["chat"]["history"].get("currentId") == a2, "GET /api/v1/chats/{id}: history.currentId")

# 3. our code in the container, against the real models
script = r"""
import asyncio, json, sys
cid, a1, a2, u1 = sys.argv[1:5]
out = {}

async def main():
    from open_webui.models.chats import Chats
    from kdkp_office import chat_files as cf
    import kdkp_web_utils, rag_subagents

    out["chat_files"] = [list(f) for f in await cf.chat_files([], cid)]
    out["reply_files_a1"] = [f["name"] for f in await cf.reply_files(cid, a1)]
    out["reply_files_a2_before"] = await cf.reply_files(cid, a2)
    events = []
    async def emit(e): events.append(e["type"])
    await cf.attach("file-2", "Neu.docx", "x/y", 5, cid, a2, emit)
    out["reply_files_a2_after"] = [f["name"] for f in await cf.reply_files(cid, a2)]
    await cf.attach("file-2", "Neu.docx", "x/y", 7, cid, a2, emit)  # same file again: refreshed, not doubled
    out["reply_files_a2_again"] = [(f["name"], f["size"]) for f in await cf.reply_files(cid, a2)]
    out["events"] = events
    out["chat_files_after"] = [f[1] for f in await cf.chat_files([], cid)]

    # dr_delivery: read the queued message, write the report
    message = await Chats.get_message_by_id_and_message_id(cid, a2)
    out["dr_read"] = sorted(k for k in message if k in ("id", "role", "content", "done", "parentId", "files"))
    await Chats.upsert_message_to_chat_by_id_and_message_id(cid, a2, {"content": "Bericht fertig"})
    out["dr_written"] = (await Chats.get_message_by_id_and_message_id(cid, a2))["content"]
    out["dr_other_untouched"] = (await Chats.get_message_by_id_and_message_id(cid, a1))["content"]

    # rag_subagents: the sources of the current reply of a (sub-agent) chat
    out["child_sources_a2"] = await rag_subagents.child_sources(Chats, cid)
    await Chats.upsert_message_to_chat_by_id_and_message_id(cid, a2, {"sources": [{"source": {"id": "k"}, "document": ["x"], "metadata": [{"source": "k"}]}]})
    out["child_sources_after"] = len(await rag_subagents.child_sources(Chats, cid))

    # kdkp_web_utils: the sources already on the message
    out["collected"] = await kdkp_web_utils.collect_source_keys({"chat_id": cid, "message_id": a1}, chats_cls=Chats)
    chat = await Chats.get_chat_by_id(cid)
    out["current"] = chat.chat["history"]["currentId"]

asyncio.run(main())
print("RESULT " + json.dumps(out))
"""
run = subprocess.run(
    [
        "docker",
        "exec",
        "-i",
        "-w",
        "/app/backend",
        "-e",
        "PYTHONPATH=/app/backend",
        CONTAINER,
        "python3",
        "-",
        cid,
        a1,
        a2,
        u1,
    ],
    input=script,
    capture_output=True,
    text=True,
)
line = next((x for x in run.stdout.splitlines() if x.startswith("RESULT ")), None)
if not check(line is not None, "in-container script ran"):
    print(run.stdout[-1500:], run.stderr[-3000:])
    sys.exit(1)
r = json.loads(line[7:])
check(
    r["chat_files"] and r["chat_files"][0][0] == "file-1",
    f"chat_files finds the file in the history ({r['chat_files']})",
)
check(r["reply_files_a1"] == ["Bericht.docx"], "reply_files reads the files of a saved reply")
check(r["reply_files_a2_before"] == [], "reply_files: a reply without files")
check(r["reply_files_a2_after"] == ["Neu.docx"], f"attach stores the file on the reply ({r['reply_files_a2_after']})")
check(
    r["reply_files_a2_again"] == [["Neu.docx", 7]],
    f"attach again refreshes, does not double ({r['reply_files_a2_again']})",
)
check(r["events"].count("chat:message:files") == 2, "attach emits chat:message:files")
check("file-2" in r["chat_files_after"] or "Neu.docx" in r["chat_files_after"], "chat_files finds the attached file")
check(
    r["dr_read"] == ["content", "done", "files", "id", "parentId", "role"],
    f"dr_delivery reads the queued message (after attach) ({r['dr_read']})",
)
check(
    r["dr_written"] == "Bericht fertig" and r["dr_other_untouched"] == "Hier [1].",
    "dr_delivery writes only its message",
)
check(r["child_sources_a2"] == [], "child_sources: current reply without sources")
check(r["child_sources_after"] == 1, "child_sources: the sources of the current reply")
check(r["collected"] == ["s1"], f"collect_source_keys reads the saved sources ({r['collected']})")
check(r["current"] == a2, "history.currentId after our writes")
check(
    sql(f"select chat::jsonb ? 'history' from chat where id = '{cid}'") == "f",
    "our writes did not put history back into the chat blob",
)

call("DELETE", f"/api/v1/chats/{cid}", token=tok)
print()
if fails:
    print(f"{len(fails)} check(s) failed")
    sys.exit(1)
print("all checks passed")
