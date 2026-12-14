"""Badges for the sources of a background sub-agent, against the owui-image stack with the live model (vLLM Gemma).

    uv run python tests/e2e/image/background_badges.py        # needs e2e_files.py to have created the admin first

A normal user attaches a text file to a saved chat and asks the model to have a sub-agent (``delegate_task``) read it.
In a saved chat the sub-agent always runs in the background (0.13.5); its report comes back as an internal message
and starts the parent's next reply. Checked through the API: the report names no label any more in the model's
input path (the reply cites numbers), the reply carries the sub-agent's sources with the chat's citation numbers, and
every ``[n]`` of the reply is the number of one of those sources. One run uses at most two model calls at a time
(parent, sub-agent). Non-zero exit on a failed check.
"""

import json
import re
import sys
import time
import urllib.error
import urllib.request
import uuid

BASE = "http://127.0.0.1:18130"
BASE_MODEL = "gemma-4-31b"
MODEL = "badges-gemma"  # a workspace model on it: a normal user may only use registered models
fails: list[str] = []


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)
    return bool(ok)


def call(method, path, body=None, token=None, headers=None):
    h = dict(headers or {})
    if token:
        h["Authorization"] = "Bearer " + token
    data = body
    if isinstance(body, dict | list):
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    try:
        r = urllib.request.urlopen(urllib.request.Request(BASE + path, data, h, method=method), timeout=300)
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:500]
    raw = r.read()
    try:
        return r.status, json.loads(raw or b"null")
    except ValueError:
        return r.status, raw


def signin(email, password):
    st, body = call("POST", "/api/v1/auths/signin", {"email": email, "password": password})
    return body["token"] if st == 200 else None


admin = signin("admin@example.com", "pw-test-1234")
if not admin:
    sys.exit("FAIL no admin: run e2e_files.py first")
USER = ("badges@example.com", "pw-badges-1234")
token = signin(*USER)
if not token:
    call(
        "POST",
        "/api/v1/auths/add",
        {"name": "Badges", "email": USER[0], "password": USER[1], "role": "user"},
        admin,
    )
    token = signin(*USER)
if not token:
    sys.exit("FAIL no normal user")

GRANT = [{"principal_type": "user", "principal_id": "*", "permission": "read"}]
for model_id, base in ((BASE_MODEL, None), (MODEL, BASE_MODEL)):
    st, got = call(
        "POST",
        "/api/v1/models/create",
        {
            "id": model_id,
            "name": model_id,
            "base_model_id": base,
            "params": {"function_calling": "native", "temperature": 0},
            "meta": {"capabilities": {"builtin_tools": True, "file_context": False}},
            "access_grants": GRANT,
            "is_active": True,
        },
        admin,
    )
    print(f"model {model_id}: {st}")

st, listed = call("GET", "/api/models?refresh=true", token=token)
check(
    st == 200 and MODEL in [m["id"] for m in listed["data"]],
    f"the normal user sees {MODEL}: {[m['id'] for m in listed['data']] if st == 200 else st}",
)

# 1. a file with two clearly separated facts
TEXT = (
    "# Reglement Dienstreisen\n\n## § 1 Reisekosten\nDie Reisekosten werden bis zu einem Betrag von 4711 Franken "
    "pro Jahr vergütet. Darüber hinaus braucht es die Zustimmung der Amtsleitung.\n\n## § 2 Übernachtung\n"
    "Eine Übernachtung wird mit höchstens 137 Franken pro Nacht erstattet; Frühstück ist darin enthalten.\n"
)
boundary = "----e2e" + uuid.uuid4().hex
multipart = (
    f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="Reglement.md"\r\n'
    f"Content-Type: text/markdown\r\n\r\n{TEXT}\r\n--{boundary}--\r\n"
).encode()
st, up = call(
    "POST",
    "/api/v1/files/?process=true&process_in_background=false",
    multipart,
    token,
    {"Content-Type": f"multipart/form-data; boundary={boundary}"},
)
if not check(st == 200 and isinstance(up, dict) and up.get("id"), f"file uploaded ({st})"):
    sys.exit(1)
file_ref = {"type": "file", "id": up["id"], "url": up["id"], "name": "Reglement.md", "size": len(TEXT)}


def scenario(model, knowledge_name=None):
    """One delegation to the end. With a knowledge model, retrieval makes upstream emit its own sources event."""
    print(f"--- {model}")
    # 2. a saved chat with the question, started as the frontend does
    u1, a1 = str(uuid.uuid4()), str(uuid.uuid4())
    question = (
        "Rufe jetzt delegate_task genau einmal auf (file_ids mit der ID dieser Datei: "
        f"{up['id']}). Aufgabe an den Sub-Agenten: Lies die Datei Reglement.md mit den Datei-Werkzeugen und nenne "
        "mit Quellenangaben [n] die Obergrenze der Reisekosten pro Jahr und den Höchstbetrag pro Übernachtung. "
        "Beantworte danach nichts selbst, sondern schreibe nur einen Satz, dass der Sub-Agent läuft. "
        "Sobald der Bericht des Sub-Agenten da ist, antworte mit beiden Beträgen und übernimm seine Quellenmarker [n]."
    )
    user_message = {
        "id": u1,
        "parentId": None,
        "childrenIds": [a1],
        "role": "user",
        "content": question,
        "files": [file_ref],
        "models": [model],
        "timestamp": int(time.time()),
    }
    assistant = {
        "id": a1,
        "parentId": u1,
        "childrenIds": [],
        "role": "assistant",
        "content": "",
        "done": False,
        "model": model,
        "timestamp": int(time.time()),
    }
    st, chat = call(
        "POST",
        "/api/v1/chats/new",
        {
            "chat": {
                "title": "e2e badges",
                "models": [model],
                "history": {"currentId": a1, "messages": {u1: user_message, a1: assistant}},
                "messages": [],
                "params": {},
                "files": [file_ref],
            }
        },
        token,
    )
    if not check(st == 200 and chat.get("id"), f"chat created ({st})"):
        return
    chat_id = chat["id"]
    st, out = call(
        "POST",
        "/api/chat/completions",
        {
            "stream": True,
            "model": model,
            "messages": [{"role": "user", "content": question}],
            "params": {"function_calling": "native"},
            "files": [file_ref],
            "features": {},
            "session_id": "e2e-" + uuid.uuid4().hex[:8],
            "chat_id": chat_id,
            "id": a1,
            "parent_id": u1,
            "user_message": user_message,
            "background_tasks": {},
        },
        token,
    )
    check(st == 200, f"completion started ({st}) {str(out)[:200] if st != 200 else ''}")

    def messages():
        st, got = call("GET", f"/api/v1/chats/{chat_id}", token=token)
        return ((got or {}).get("chat") or {}).get("history", {}).get("messages", {}) if st == 200 else {}

    # 3. wait for: the dispatching reply, the internal report, the reply to it (done, with content)
    deadline = time.time() + 600
    report = reply = None
    while time.time() < deadline:
        msgs = messages()
        reports = [
            m for m in msgs.values() if (m.get("meta") or {}).get("type") == "subagent" and m.get("role") == "user"
        ]
        if reports:
            report = reports[0]
            replies = [msgs[c] for c in report.get("childrenIds") or [] if c in msgs]
            if replies and replies[0].get("done") is True and replies[0].get("content"):
                reply = replies[0]
                break
        time.sleep(5)
    first = messages().get(a1) or {}
    print("first reply:", (first.get("content") or "")[:200].replace("\n", " "))
    if not check(
        report is not None, "a background sub-agent was dispatched and its report arrived as an internal message"
    ):
        return
    if not check(reply is not None, "the parent answered the report"):
        return
    print("report:", report["content"][-600:].replace("\n", " "))
    print("reply:", reply["content"][:600].replace("\n", " "))

    check_badges(reply, knowledge_name)


def check_badges(reply, knowledge_name):
    """The badges of the reply: its sources, their numbers and the markers."""
    sources = reply.get("sources") or []
    numbers = {n for s in sources for n in s.get("citation_ids") or []}
    check(
        bool(sources) and all(s.get("citation_ids") for s in sources),
        f"the reply has sources with numbers {sorted(numbers)}",
    )
    check(
        any("Reglement" in (s.get("source") or {}).get("name", "") for s in sources),
        "a source is a place of Reglement.md: " + ", ".join((s.get("source") or {}).get("name", "?") for s in sources),
    )
    markers = {
        int(n)
        for group in re.findall(r"\[(\d+(?:\s*,\s*\d+)*)\](?!\()", reply["content"])
        for n in re.split(r"\s*,\s*", group)
    }
    check(
        bool(markers) and markers <= numbers,
        f"every [n] of the reply is the number of a source: markers {sorted(markers)}",
    )
    if knowledge_name:
        names = [(s.get("source") or {}).get("name", "") for s in sources]
        check(
            any(knowledge_name in n for n in names),
            f"the retrieval sources of the knowledge model are still on the reply next to the sub-agent's: {names}",
        )
        by_key: dict = {}
        for source in sources:
            for meta, number in zip(source.get("metadata") or [], source.get("citation_ids") or [], strict=False):
                by_key.setdefault(meta.get("source") or (source.get("source") or {}).get("id"), set()).add(number)
        check(all(len(n) == 1 for n in by_key.values()), f"a source keeps one number over the whole reply: {by_key}")
    labels = re.findall(r"\[[^\]\d][^\]]*·[^\]]*\]", reply["content"])
    check(not labels, f"no [label] marker is left in the reply: {labels}")
    check(
        bool(re.search(r"4[.,'’]?711", reply["content"])) and "137" in reply["content"], "the reply names both amounts"
    )


# 4b. a knowledge model: upstream's retrieval puts its sources event on the reply, the background sources must join it
KNOWLEDGE = "# Wissensbasis\n\n## Dienstreisen allgemein\nDienstreisen werden von der Amtsleitung bewilligt.\n"
mp = (
    f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="Wissen.md"\r\n'
    f"Content-Type: text/markdown\r\n\r\n{KNOWLEDGE}\r\n--{boundary}--\r\n"
).encode()
st, kb_file = call(
    "POST",
    "/api/v1/files/?process=true&process_in_background=false",
    mp,
    admin,
    {"Content-Type": f"multipart/form-data; boundary={boundary}"},
)
st2, kb = call(
    "POST",
    "/api/v1/knowledge/create",
    {"name": "e2e Wissen", "description": "e2e", "access_grants": GRANT},
    admin,
)
st3, _ = (
    call("POST", f"/api/v1/knowledge/{kb['id']}/file/add", {"file_id": kb_file["id"]}, admin) if st2 == 200 else (0, 0)
)
KB_MODEL = "badges-gemma-kb"
call(
    "POST",
    "/api/v1/models/create",
    {
        "id": KB_MODEL,
        "name": KB_MODEL,
        "base_model_id": BASE_MODEL,
        "params": {"function_calling": "native", "temperature": 0},
        "meta": {
            "capabilities": {"builtin_tools": True, "file_context": True},
            "knowledge": [{"type": "collection", "id": kb["id"], "name": "e2e Wissen"}],
        },
        "access_grants": GRANT,
        "is_active": True,
    },
    admin,
)
check(st == 200 and st2 == 200 and st3 == 200, f"knowledge base with Wissen.md for {KB_MODEL} ({st}/{st2}/{st3})")
call("GET", "/api/models?refresh=true", token=token)

scenario(MODEL)
scenario(KB_MODEL, "Wissen.md")

print()
print("FAILED: " + "; ".join(fails) if fails else "all checks passed")
sys.exit(1 if fails else 0)
