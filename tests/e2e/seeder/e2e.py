"""End-to-end check of seed.py and janitor.py against a local Open WebUI stack.

    docker compose -p owui-seeder -f tests/e2e/seeder/compose.yml up -d db minio
    uv run python tests/e2e/seeder/e2e.py bucket      # once: creates the S3 bucket Open WebUI expects
    docker compose -p owui-seeder -f tests/e2e/seeder/compose.yml up -d owui
    uv run python tests/e2e/seeder/e2e.py seed        # seeder twice, GET everything back, diff with content/
    # The office tools only load in our image (kdkp_office), so for a seed check that includes them layer
    # compose.image.yml and name the image; DR_SERVICE_TOKEN=x DR_SERVICE_URL=http://bebbi-deep-research:8088
    # also seeds the Deep Research functions:
    #   OWUI_IMAGE_UNDER_TEST=open-webui:v0.13.5-kdkp-local docker compose -p owui-seeder \
    #     -f tests/e2e/seeder/compose.yml -f tests/e2e/seeder/compose.image.yml up -d owui
    uv run python tests/e2e/seeder/e2e.py janitor     # builds test data, janitor dry run, then for real
    docker compose -p owui-seeder -f tests/e2e/seeder/compose.yml up -d mail
    uv run python tests/e2e/seeder/e2e.py retention   # chat retention: notice mails, then deletion
    uv run python tests/e2e/seeder/e2e.py governance  # governance API (hook mounted into the container), janitor mails
    uv run python tests/e2e/seeder/e2e.py citations   # two turns with fetch_webpage: chat-wide citation numbers (our image)
    docker compose -p owui-seeder -f tests/e2e/seeder/compose.yml down -v

Test accounts only. The admin is created on first run (the first signup is the admin).
"""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import boto3
import psycopg

HERE = Path(__file__).resolve().parent
SEEDER = HERE.parents[2] / "seeder"
BASE = os.environ.get("OWUI_BASE_URL", "http://127.0.0.1:18131")
DB = os.environ.get("E2E_DATABASE_URL", "postgresql://owui:owui@127.0.0.1:18141/owui")
S3 = {
    "S3_BUCKET_NAME": "owui",
    "S3_ENDPOINT_URL": os.environ.get("E2E_S3_URL", "http://127.0.0.1:18142"),
    "S3_ACCESS_KEY_ID": "minioadmin",
    "S3_SECRET_ACCESS_KEY": "minioadmin",
    "S3_REGION_NAME": "us-east-1",
    "S3_ADDRESSING_STYLE": "path",
}
MAIL_API = os.environ.get("E2E_MAIL_API", "http://127.0.0.1:18143/api/v1")
ADMIN = ("admin@test.local", "testpass-admin")
FAILED = []


def has_error(log):
    return any(line.startswith("ERROR") for line in log.splitlines())


def ensure_bucket():
    s3 = boto3.client(
        "s3",
        endpoint_url=S3["S3_ENDPOINT_URL"],
        aws_access_key_id=S3["S3_ACCESS_KEY_ID"],
        aws_secret_access_key=S3["S3_SECRET_ACCESS_KEY"],
        region_name="us-east-1",
    )
    if S3["S3_BUCKET_NAME"] not in [b["Name"] for b in s3.list_buckets()["Buckets"]]:
        s3.create_bucket(Bucket=S3["S3_BUCKET_NAME"])


def check(ok, what):
    print(("ok    " if ok else "FAIL  ") + what, flush=True)
    if not ok:
        FAILED.append(what)


def req(method, path, body=None, token=None, raw=None, ctype="application/json"):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    r = urllib.request.Request(BASE + path, data=data, method=method)  # noqa: S310
    if token:
        r.add_header("Authorization", "Bearer " + token)
    if data is not None:
        r.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:  # noqa: S310
            text = resp.read()
            return json.loads(text) if text else None
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {path}: {e.code} {e.read().decode(errors='replace')[:300]}") from e


def get_or_none(path, token):
    try:
        return req("GET", path, token=token)
    except RuntimeError:
        return None


def admin_token():
    try:
        return req("POST", "/api/v1/auths/signup", {"name": "Admin", "email": ADMIN[0], "password": ADMIN[1]})["token"]
    except RuntimeError:
        return req("POST", "/api/v1/auths/signin", {"email": ADMIN[0], "password": ADMIN[1]})["token"]


def api_key(token):
    path = "/api/v1/auths/api_key"
    try:
        return req("GET", path, token=token)["api_key"]
    except RuntimeError:
        return req("POST", path, token=token)["api_key"]


def add_user(admin, name, role="user"):
    email = f"{name}@test.local"
    created = req(
        "POST",
        "/api/v1/auths/add",
        {"name": name, "email": email, "password": "testpass-" + name, "role": role},
        token=admin,
    )
    return created["id"], created["token"]


def upload(token, name, content=b"hello"):
    boundary = uuid.uuid4().hex
    body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
            f"Content-Type: text/plain\r\n\r\n"
        ).encode()
        + content
        + f"\r\n--{boundary}--\r\n".encode()
    )
    out = req(
        "POST",
        "/api/v1/files/?process=false",
        token=token,
        raw=body,
        ctype=f"multipart/form-data; boundary={boundary}",
    )
    return out["id"]


def run(script, env, cwd=SEEDER):
    # The janitor imports the governance rules from the Open WebUI image's hook (seeder/Dockerfile copies them).
    rules = str(SEEDER.parent / "image" / "site-packages")
    full = {**os.environ, "OWUI_BASE_URL": BASE, "PYTHONPATH": rules, **env}
    p = subprocess.run([sys.executable, script], cwd=cwd, env=full, capture_output=True, text=True, check=False)
    return p.returncode, p.stdout + p.stderr


# --- seed ------------------------------------------------------------------------------------
def seed_cmd():
    key = api_key(admin_token())
    env = {"OWUI_API_KEY": key, "CONTENT_ROOT": str(SEEDER / "content")}
    rc1, out1 = run("seed.py", env)
    print(out1)
    rc2, out2 = run("seed.py", env)
    print(out2)
    check(rc1 == 0 and not has_error(out1), "first run: exit 0, no ERROR")
    check(rc2 == 0 and not has_error(out2), "second run: exit 0, no ERROR")
    changed = [
        ln
        for ln in out2.splitlines()
        if " unchanged" not in ln and " skipped " not in ln and not ln.startswith("open-webui healthy")
    ]
    check(not changed, f"second run is a no-op (unexpected lines: {changed})")
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        for table, col in (
            ("model_history", "model_id"),
            ("tool_history", "tool_id"),
            ("function_history", "function_id"),
            ("skill_history", "skill_id"),
        ):
            cur.execute(f"SELECT {col}, count(*) FROM {table} GROUP BY 1")  # noqa: S608
            counts = dict(cur.fetchall())
            # One row per resource from the create; every effective update adds one.
            print(f"{table}: {counts}")
    verify_content(key)
    probe_tool_is_active(admin_token())
    return finish()


def probe_tool_is_active(admin):
    """0.13.0 tool.is_active: a tool is created on, an update (the seeder's only write to an existing tool) leaves a
    switched-off tool off, GET by id still returns it (the seeder looks tools up that way) while the list hides it."""
    code = '"""\ntitle: probe\n"""\n\n\nclass Tools:\n    def hi(self) -> str:\n        """hi"""\n        return "x"\n'
    body = {"id": "probe_is_active", "name": "probe", "content": code, "meta": {"description": "d", "manifest": {}}}
    if get_or_none("/api/v1/tools/id/probe_is_active", admin):
        req("DELETE", "/api/v1/tools/id/probe_is_active/delete", token=admin)
    created = req("POST", "/api/v1/tools/create", body, token=admin)
    check(created.get("is_active") is True, "new tool is active without being told to")
    check(req("POST", "/api/v1/tools/id/probe_is_active/toggle", token=admin).get("is_active") is False, "toggle: off")
    check("probe_is_active" not in [x["id"] for x in req("GET", "/api/v1/tools/", token=admin)], "list hides it")
    live = req("GET", "/api/v1/tools/id/probe_is_active", token=admin)
    check(live and live.get("is_active") is False, "GET by id still returns it")
    req("POST", "/api/v1/tools/id/probe_is_active/update", {**body, "content": code + "# v2\n"}, token=admin)
    check(req("GET", "/api/v1/tools/id/probe_is_active", token=admin)["is_active"] is False, "update keeps it off")
    req("DELETE", "/api/v1/tools/id/probe_is_active/delete", token=admin)


def verify_model_flags(cfg, live):
    mid, meta = cfg["id"], (live or {}).get("meta") or {}
    check(meta.get("builtinTools", {}).get("tools") is False, f"models/{mid}: create_tool category off")
    # 0.13.4: chats (search_users), visualizations and video_generation are denied for every seeded model too
    for key in ("chats", "users", "visualizations", "video_generation"):
        check(meta.get("builtinTools", {}).get(key) is False, f"models/{mid}: builtin category {key} off")
    if "capabilities" in (cfg.get("meta") or {}):
        check((meta.get("capabilities") or {}).get("video_generation") is False, f"models/{mid}: video_generation off")
    if cfg.get("base_model_id"):  # 0.13.1: preload is off by default; files are read through files_tool only
        check((meta.get("capabilities") or {}).get("file_context") is False, f"models/{mid}: preload off")
        check(meta.get("builtinTools", {}).get("files") is False, f"models/{mid}: builtin file tools off")
        check("files_tool" in meta.get("toolIds", []), f"models/{mid}: files_tool attached")
        if "fetch_url_tool" in (cfg.get("meta") or {}).get("toolIds", []):
            check("fetch_url_tool" in meta.get("toolIds", []), f"models/{mid}: fetch_url_tool attached")


def verify_content(key):
    sys.path.insert(0, str(SEEDER))
    os.environ.update(OWUI_BASE_URL=BASE, OWUI_API_KEY=key, CONTENT_ROOT=str(SEEDER / "content"))
    from kdkp_seeder import seeding as seed

    for res in seed.RESOURCES:
        for path in sorted((SEEDER / "content" / res["name"]).glob("*" + res["ext"])):
            rid, payload, fields = seed.load(res, str(path))
            if seed.missing_env(fields.get("requires_env")):
                continue  # not seeded on purpose
            live = seed.fetch_existing(res, rid)
            same = live is not None and not seed.needs_update(live, payload)
            check(same, f"{res['name']}/{rid} matches content/")
            if res["api"] == "tools":  # 0.13.0 tool.is_active: created on, GET by id reports it
                check(live is not None and live.get("is_active") is True, f"tools/{rid} is active")
            if res["api"] in seed.SHARED_APIS:
                # sharing as read back: the public read grant is there (and the live object does report grants)
                check(
                    live is not None and "access_grants" in live and not seed.grants_missing(live, payload),
                    f"{res['name']}/{rid} is shared with everyone",
                )
    for path in sorted((SEEDER / "content" / "models").glob("*.json")):
        doc = json.loads(path.read_text())
        for cfg in doc if isinstance(doc, list) else [doc]:
            if seed.missing_env(cfg.get("requires_env")):
                continue
            payload = seed.model_payload(cfg)
            live = seed.get_json("/api/v1/models/model?id=" + urllib.parse.quote(payload["id"], safe=""))
            check(live is not None and not seed.model_needs_update(live, payload), f"models/{payload['id']} matches")
            verify_model_flags(cfg, live)
    # 0.13.4: the seeder echoes the live permissions, so features.subagents (default True) is not reset
    perms = seed.get_json("/api/v1/users/default/permissions") or {}
    check((perms.get("features") or {}).get("subagents") is not False, "permissions: features.subagents not reset")
    for path in sorted((SEEDER / "content" / "configs").glob("*.json")):
        ns = seed.config_namespace(path.stem)
        want = json.loads(path.read_text())
        live = seed.get_json(seed.config_paths(ns)[0])
        check(live is not None and seed.deep_merge(live, want) == live, f"configs/{path.stem} applied")


# --- janitor ---------------------------------------------------------------------------------
def age(cur, file_id):
    cur.execute("UPDATE file SET created_at = created_at - 7*86400 WHERE id = %s", (file_id,))


def janitor_cmd():  # noqa: C901 - one long scenario, locals shared by the steps
    admin = admin_token()
    key = api_key(admin)
    seed_env = {"OWUI_API_KEY": key, "CONTENT_ROOT": str(SEEDER / "content")}
    run("seed.py", seed_env)
    tag = uuid.uuid4().hex[:6]
    alice_id, alice = add_user(admin, f"alice{tag}")
    bob_id, bob = add_user(admin, f"bob{tag}", role="admin")  # admin so Bob may create every resource type

    # Files. Everything is aged a week so MIN_AGE_HOURS=24 applies as in production.
    f_deleted_chat = upload(alice, "deleted-chat.txt")
    f_temp = upload(alice, "temp-chat.txt")
    f_abandoned = upload(alice, "abandoned.txt")
    f_kept_chat = upload(alice, "kept-chat.txt")
    f_history_only = upload(alice, "history-only.txt")
    f_bob = upload(bob, "bob.txt")
    f_bob_kb = upload(bob, "bob-kb.txt")
    f_note_new = upload(alice, "note-page.txt")  # attached to a note page (0.12.5 note.data.pages)
    f_note_old = upload(alice, "note-legacy.txt")  # listed in a pre-0.12.5 note.data.files, never rewritten

    def chat(token, fid, title):
        msg = {"id": "m1", "role": "user", "content": "x", "files": [{"type": "file", "id": fid, "name": "f"}]}
        body = {"chat": {"title": title, "history": {"messages": {"m1": msg}, "currentId": "m1"}, "messages": [msg]}}
        return req("POST", "/api/v1/chats/new", body, token=token)["id"]

    c_deleted = chat(alice, f_deleted_chat, "to delete")
    c_kept = chat(alice, f_kept_chat, "kept")
    # The kept chat names its file only in its messages: take the chat_file link away, so the file's survival below
    # proves that the janitor's reference scan reads the messages (0.13.5: chat_message rows, JSON columns).
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM chat_file WHERE chat_id = %s", (c_kept,))
        # Tags: at 0.13.4 meta.tags, at 0.13.5 resource_tag (migration b7d4f1a2c960)
        conn.commit()
    for cid, name in ((c_kept, f"keep{tag}"), (c_deleted, f"gone{tag}")):
        req("POST", f"/api/v1/chats/{cid}/tags", {"name": name}, token=alice)
    req("DELETE", f"/api/v1/chats/{c_deleted}", token=alice)
    # Notes hold their attachments in pages since 0.12.5 (models/notes.py migrate_page_files). New style: the
    # API stores the page content with the file link. Old style: a row written before 0.12.5, files still in
    # note.data.files, which Open WebUI only migrates on read. Neither file is in chat_file or knowledge_file.
    link = f"/api/v1/files/{f_note_new}/content"
    n_new = req(
        "POST",
        "/api/v1/notes/create",
        {
            "title": "page note",
            "data": {"content": {"json": None, "html": f'<a href="{link}">p</a>', "md": f"[p]({link})"}},
        },
        token=alice,
    )["id"]
    n_old = req("POST", "/api/v1/notes/create", {"title": "legacy note", "data": {}}, token=alice)["id"]
    legacy = {
        "content": {"json": None, "html": "", "md": ""},
        "files": [{"type": "file", "id": f_note_old, "name": "n"}],
    }
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        cur.execute("UPDATE note SET data = %s::json WHERE id = %s", (json.dumps(legacy), n_old))
        cur.execute("SELECT data::text FROM note WHERE id = %s", (n_new,))
        stored_new = cur.fetchone()[0]
        conn.commit()
    check(f_note_new in stored_new and '"pages"' in stored_new, "note attachment is stored inside note.data.pages")
    # A temporary chat is never saved; its upload is the same abandoned row.
    # A file referenced only by an old model version (history snapshot), not by the live model.
    model_id = f"hist-{tag}"
    base = {"id": model_id, "base_model_id": "Gemma/Gemma-4-31B", "name": "history", "params": {}}
    req(
        "POST",
        "/api/v1/models/create",
        {**base, "meta": {"knowledge": [{"type": "file", "id": f_history_only, "name": "h"}]}},
        token=admin,
    )
    req("POST", "/api/v1/models/model/update", {**base, "meta": {"description": "v2"}}, token=admin)

    # A user model that violates the policy.
    bad = f"bad-{tag}"
    req(
        "POST",
        "/api/v1/models/create",
        {
            "id": bad,
            "base_model_id": "Gemma/Gemma-4-31B",
            "name": "violator",
            "params": {},
            "meta": {
                "capabilities": {
                    "image_generation": True,
                    "terminal": True,
                    "video_generation": True,
                    "web_search": True,
                    "vision": True,
                },
                "builtinTools": {
                    "web_search": True,
                    "skills": True,
                    "notes": True,
                    "time": True,
                    "tools": True,
                    "chats": True,
                    "users": True,
                    "visualizations": True,
                    "video_generation": True,
                },
                "defaultFeatureIds": ["image_generation", "web_search"],
            },
            "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}],
        },
        token=admin,
    )

    # Bob's data, then Bob is deleted.
    req(
        "POST",
        "/api/v1/models/create",
        {"id": f"bobmodel-{tag}", "base_model_id": "Gemma/Gemma-4-31B", "name": "bob model", "meta": {}, "params": {}},
        token=bob,
    )
    req("POST", "/api/v1/prompts/create", {"command": f"/bob{tag}", "name": "bob", "content": "x"}, token=bob)
    req("POST", "/api/v1/notes/create", {"title": "bob note", "data": {}}, token=bob)
    req("POST", "/api/v1/folders/", {"name": "bob folder"}, token=bob)
    req("POST", "/api/v1/calendars/create", {"name": "bob cal"}, token=bob)
    req(
        "POST",
        "/api/v1/skills/create",
        {"id": f"bobskill-{tag}", "name": f"bob skill {tag}", "content": "x", "meta": {}},
        token=bob,
    )
    req("POST", "/api/v1/knowledge/create", {"name": "bob kb", "description": "d"}, token=bob)
    # Alice's knowledge base holds a file Bob uploaded: it must survive Bob's deletion. The link
    # is written by SQL because /file/add needs the embedding service to have processed the file.
    kb_alice = req("POST", "/api/v1/knowledge/create", {"name": "kb of a live user", "description": "d"}, token=admin)[
        "id"
    ]
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO knowledge_file (id, knowledge_id, file_id, user_id, created_at, updated_at)"
            " VALUES (%s, %s, %s, %s, 1, 1)",
            (str(uuid.uuid4()), kb_alice, f_bob_kb, alice_id),
        )
    # 0.13.0 auth_session rows (renewable logins): Open WebUI's user deletion leaves them, the janitor removes them.
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        for sid, uid in ((f"sess-bob-{tag}", bob_id), (f"sess-alice-{tag}", alice_id)):
            cur.execute(
                "INSERT INTO auth_session (id, user_id, data, created_at, updated_at, expires_at)"
                " VALUES (%s, %s, '{}'::json, 1, 1, %s)",
                (sid, uid, int(time.time()) + 3600),
            )
        conn.commit()
    # A chat whose meta holds a NUL escape (chat import lets users write meta): Postgres refuses json operators on it,
    # which breaks 0.13.5's internal-chat lookup when a note is deleted. Made late: while it exists,
    # `DELETE /api/v1/chats/{id}` answers 500 at 0.13.4 and 0.13.5 alike (json operators over every chat's meta).
    c_nul = chat(alice, f_kept_chat, "nul meta")
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        cur.execute("UPDATE chat SET meta = %s::json WHERE id = %s", ('{"bad": "\\u0000"}', c_nul))
        conn.commit()
    req("DELETE", f"/api/v1/users/{bob_id}", token=admin)

    # Orphan embedding and orphan S3 object.
    ghost = str(uuid.uuid4())
    s3 = boto3.client(
        "s3",
        endpoint_url=S3["S3_ENDPOINT_URL"],
        aws_access_key_id=S3["S3_ACCESS_KEY_ID"],
        aws_secret_access_key=S3["S3_SECRET_ACCESS_KEY"],
        region_name="us-east-1",
    )
    orphan_key = f"{ghost}_orphan.txt"
    s3.put_object(Bucket="owui", Key=orphan_key, Body=b"x")
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='document_chunk'")
        has_chunks = bool(cur.fetchall())
        if not has_chunks:
            # Open WebUI creates this table with the first embedding; no model is wired up here.
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
            cur.execute(
                "CREATE TABLE document_chunk (id text PRIMARY KEY, vector vector(1536), collection_name text,"
                " text text, vmetadata jsonb)"
            )
        cur.execute(
            "INSERT INTO document_chunk (id, vector, collection_name, text, vmetadata)"
            " VALUES (%s, array_fill(1, ARRAY[1536])::vector, %s, 't', '{}')",
            (str(uuid.uuid4()), f"file-{ghost}"),
        )
        for fid in (
            f_deleted_chat,
            f_temp,
            f_abandoned,
            f_kept_chat,
            f_history_only,
            f_bob,
            f_bob_kb,
            f_note_new,
            f_note_old,
        ):
            age(cur, fid)
        conn.commit()

    upgrade = os.environ.get("E2E_UPGRADE_CMD")
    if upgrade:
        # Everything above was created through the API of the old version. Switch the image (the new one migrates the
        # database at startup, 0.13.5: chat history into chat_message rows, tags into resource_tag), then go on.
        started = time.time()
        subprocess.run(upgrade, shell=True, check=True)  # noqa: S602 - a command of the person running the test
        for _ in range(120):
            try:
                urllib.request.urlopen(f"{BASE}/health", timeout=3).read()  # noqa: S310
                break
            except OSError:
                time.sleep(2)
        print(f"upgrade: image switched and healthy after {time.time() - started:.0f}s", flush=True)
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM chat_message WHERE chat_id = %s AND files::text LIKE %s", (c_kept, f"%{f_kept_chat}%")
        )
        in_rows = cur.fetchone()[0]
        cur.execute("SELECT chat::text LIKE %s FROM chat WHERE id = %s", (f"%{f_kept_chat}%", c_kept))
        in_blob = cur.fetchone()[0]
        cur.execute("SELECT to_regclass('resource_tag') IS NOT NULL")
        has_links = cur.fetchone()[0]
        conn.commit()
    if has_links:  # 0.13.5
        check(in_rows == 1, "kept chat: the file is named in a chat_message row (files column)")
        check(in_blob is False, "kept chat: chat.chat no longer holds the message (0.13.5)")
    env = {
        **S3,
        "OWUI_API_KEY": key,
        "DATABASE_URL": DB,
        "VECTOR_RECHECK_SECONDS": "1",
        "MIN_AGE_HOURS": "0.0003",
        "STORAGE_PROVIDER": "s3",
        "CONTENT_ROOT": str(SEEDER / "content"),
    }
    time.sleep(2)
    rc, dry = run("janitor.py", {**env, "DRY_RUN": "true"})
    print(dry)
    check(rc == 0, "dry run exits 0")
    check(not has_error(dry), "dry run logs no ERROR")
    snapshot = counts()
    run("janitor.py", {**env, "DRY_RUN": "true"})
    check(counts() == snapshot, "dry run changes nothing")
    for needle, what in (
        (f_deleted_chat, "deleted chat's file"),
        (f_abandoned, "abandoned upload"),
        (f_temp, "temporary chat upload"),
        (f"file-{ghost}", "orphan embedding"),
        (f"s3: {ghost}_ ", "orphan S3 object"),
        (bad, "policy violator"),
    ):
        check(needle in dry, f"dry run reports {what}")
    check(orphan_key not in dry, "dry run logs the S3 key without the file name")
    check(f_kept_chat not in dry.split("report:")[0], "dry run leaves the referenced file alone")
    check(f_history_only not in dry.split("report:")[0], "file used only by a model version is not dangling")
    check(f_note_new not in dry.split("report:")[0], "file attached to a note page is not dangling (dry run)")
    check(f_note_old not in dry.split("report:")[0], "file in a legacy note.data.files is not dangling (dry run)")

    rc, real = run("janitor.py", {**env, "DRY_RUN": "false"})
    print(real)
    check(rc == 0 and not has_error(real), "real run exits 0, no ERROR")
    with psycopg.connect(DB) as conn, conn.cursor() as cur:

        def exists(sql, *a):
            cur.execute(sql, a)
            return cur.fetchone()[0] > 0

        for fid, what in ((f_deleted_chat, "deleted chat file"), (f_temp, "temp"), (f_abandoned, "abandoned")):
            check(not exists("SELECT count(*) FROM file WHERE id=%s", fid), f"{what} deleted")
        check(exists("SELECT count(*) FROM file WHERE id=%s", f_kept_chat), "referenced file kept")
        check(exists("SELECT count(*) FROM file WHERE id=%s", f_history_only), "history-only file kept")
        check(exists("SELECT count(*) FROM file WHERE id=%s", f_note_new), "file attached to a note page kept")
        check(exists("SELECT count(*) FROM file WHERE id=%s", f_note_old), "file in a legacy note.data.files kept")
        check(not exists("SELECT count(*) FROM file WHERE id=%s", f_bob), "deleted user's file deleted")
        check(
            exists("SELECT count(*) FROM file WHERE id=%s", f_bob_kb),
            "deleted user's file in a live knowledge base kept",
        )
        check(
            not exists("SELECT count(*) FROM document_chunk WHERE collection_name=%s", f"file-{ghost}"), "chunks gone"
        )
        if has_links:
            check(
                exists("SELECT count(*) FROM resource_tag WHERE resource_type='chat' AND resource_id=%s", c_kept),
                "kept chat: tag link kept",
            )
            check(exists("SELECT count(*) FROM tag WHERE id=%s", f"keep{tag}"), "kept chat: tag kept")
            check(
                not exists("SELECT count(*) FROM resource_tag WHERE resource_id=%s", c_deleted),
                "deleted chat: no tag link",
            )
            check(not exists("SELECT count(*) FROM tag WHERE id=%s", f"gone{tag}"), "deleted chat: tag gone")
            check(exists("SELECT count(*) FROM chat WHERE id=%s", c_nul), "chat with a NUL meta kept")
        check(not exists("SELECT count(*) FROM model WHERE user_id=%s", bob_id), "deleted user's models gone")
        check(not exists("SELECT count(*) FROM auth_session WHERE user_id=%s", bob_id), "deleted user's sessions gone")
        check(exists("SELECT count(*) FROM auth_session WHERE user_id=%s", alice_id), "live user's session kept")
        for table in ("prompt", "skill", "note", "folder", "calendar", "knowledge"):
            check(not exists(f"SELECT count(*) FROM {table} WHERE user_id=%s", bob_id), f"deleted user's {table} gone")  # noqa: S608
        check(
            not exists("SELECT count(*) FROM model_history WHERE model_id=%s", f"bobmodel-{tag}"),
            "deleted model's history gone",
        )
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket="owui").get("Contents", [])]
    check(orphan_key not in keys, "orphan S3 object deleted")
    check(any(k.startswith(f_kept_chat) for k in keys), "referenced file's S3 object kept")
    live = req("GET", f"/api/v1/models/model?id={bad}", token=admin)["meta"]
    check(live["capabilities"].get("image_generation") is False, "violator: image generation off")
    check(live["capabilities"].get("terminal") is False, "violator: terminal off")
    check(live["capabilities"].get("web_search") is True, "violator: allowed web search capability kept")
    check(live["builtinTools"].get("web_search") is False, "violator: builtin web_search tool off")
    check(live["builtinTools"].get("skills") is True, "violator: allowed skills tool kept")
    check(live["builtinTools"].get("notes") is False, "violator: notes tool off")
    check(live["builtinTools"].get("tools") is False, "violator: create_tool category (tools) off")
    check(
        live["builtinTools"].get("chats") is False,
        "violator: chats category (search_chats, view_chat) off",
    )
    check(live["builtinTools"].get("users") is False, "violator: users category (search_users) off")
    check(live["builtinTools"].get("visualizations") is False, "violator: visualizations category off")
    check(live["builtinTools"].get("video_generation") is False, "violator: video_generation category off")
    check(live["capabilities"].get("video_generation") is False, "violator: video_generation capability off")
    check(live["builtinTools"].get("time") is True, "violator: allowed time tool kept")
    check(live["capabilities"].get("vision") is True, "violator: allowed vision kept")
    check(live.get("defaultFeatureIds") == ["web_search"], "violator: only the allowed default feature left")
    check(
        any(
            g["principal_id"] == "*" for g in req("GET", f"/api/v1/models/model?id={bad}", token=admin)["access_grants"]
        ),
        "violator: sharing untouched",
    )
    seeded = req("GET", "/api/v1/models/model?id=bebbi-bot", token=admin)["meta"]["builtinTools"]
    sys.path.insert(0, str(SEEDER))
    from kdkp_seeder import seeding as seed

    declared = seed.model_payload(
        next(
            m
            for m in json.loads((SEEDER / "content" / "models" / "default.json").read_text())
            if m["id"] == "bebbi-bot"
        )
    )["meta"]["builtinTools"]
    check(seeded == declared, f"seeded model left to the seeder (live {seeded}, content {declared})")
    web = req("GET", "/api/v1/models/model?id=web-suche", token=admin)["meta"]
    check(web["capabilities"].get("web_search") is True and web.get("defaultFeatureIds"), "seeded web-suche untouched")
    rc, again = run("janitor.py", {**env, "DRY_RUN": "true"})
    check(rc == 0 and "dangling" in again and " 0 dangling" in again, "second dry run finds no dangling files")
    return finish()


# --- retention -------------------------------------------------------------------------------
DAY = 86400


def mails():
    """Messages in the Mailpit sink as (to, subject, text)."""
    with urllib.request.urlopen(f"{MAIL_API}/messages") as r:  # noqa: S310
        listed = json.load(r)["messages"]
    out = []
    for m in listed:
        with urllib.request.urlopen(f"{MAIL_API}/message/{m['ID']}") as r:  # noqa: S310
            full = json.load(r)
        out.append((m["To"][0]["Address"], m["Subject"], full["Text"]))
    return out


def clear_mails():
    urllib.request.urlopen(urllib.request.Request(f"{MAIL_API}/messages", method="DELETE")).close()  # noqa: S310


def view_rows(cid):
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM chat_view_state WHERE chat_id = %s", (cid,))
        return cur.fetchone()[0]


def add_chat_children(carol, carol_id, c_old, c_soon):
    # 0.13.0: a user's panel layout per chat (written through the API), and comments on a chat with a reaction and
    # an inbox notification (ENABLE_COMMENTS is off, so the rows are written by SQL). Deleting a chat removes them all.
    view = {
        "schemaVersion": 1,
        "selectedTerminalId": None,
        "panels": {
            "tabs": [{"id": "t1", "kind": "files", "label": "Files"}],
            "activeId": "t1",
            "history": ["t1"],
            "groups": [{"id": "g1", "tabIds": ["t1"], "activeId": "t1"}],
            "activeGroupId": "g1",
            "layout": {"type": "group", "groupId": "g1"},
        },
    }
    for cid in (c_old, c_soon):
        req("POST", f"/api/v1/chats/{cid}/view", {"state": view}, token=carol)
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        for cid in (c_old, c_soon):
            cur.execute(
                "INSERT INTO comment (id, user_id, resource_type, resource_id, content, created_at, updated_at)"
                " VALUES (%s, %s, 'chat', %s, 'x', 1, 1)",
                (f"cm-{cid}", carol_id, cid),
            )
            cur.execute(
                "INSERT INTO comment_reaction (id, user_id, comment_id, name, created_at) VALUES (%s, %s, %s, 'x', 1)",
                (f"cr-{cid}", carol_id, f"cm-{cid}"),
            )
            cur.execute(
                "INSERT INTO notification (id, user_id, event_type, event_key, actor_type, resource_type, resource_id,"
                " data, created_at, updated_at) VALUES (%s, %s, 'comment.created', %s, 'system', 'chat', %s, '{}'::json, 1, 1)",
                (f"nt-{cid}", carol_id, f"k-{cid}", cid),
            )
        conn.commit()
    n_view = req("GET", f"/api/v1/chats/{c_old}/view", token=carol)["state"]
    check(bool(n_view), "chat view state is stored through POST /api/v1/chats/{id}/view")


def check_chat_children(exists, c_old, c_soon):
    check(view_rows(c_old) == 0 and view_rows(c_soon) == 1, "view state goes with the deleted chat only")
    check(
        not exists("comment", f"cm-{c_old}") and not exists("comment_reaction", f"cr-{c_old}"),
        "comment and reaction on the deleted chat deleted",
    )
    check(not exists("notification", f"nt-{c_old}"), "notification about the deleted chat deleted")
    check(
        exists("comment", f"cm-{c_soon}")
        and exists("comment_reaction", f"cr-{c_soon}")
        and exists("notification", f"nt-{c_soon}"),
        "comment, reaction and notification of the kept chat stay",
    )


def retention_cmd():
    admin = admin_token()
    key = api_key(admin)
    tag = uuid.uuid4().hex[:6]
    carol_id, carol = add_user(admin, f"carol{tag}")
    dave_id, dave = add_user(admin, f"dave{tag}")
    f_old = upload(carol, "old-chat.txt")

    def chat(token, title, fid=None):
        msg = {"id": "m1", "role": "user", "content": "x"}
        if fid:
            msg["files"] = [{"type": "file", "id": fid, "name": "f"}]
        body = {"chat": {"title": title, "history": {"messages": {"m1": msg}, "currentId": "m1"}, "messages": [msg]}}
        return req("POST", "/api/v1/chats/new", body, token=token)["id"]

    c_old = chat(carol, f"Alter Chat {tag}", f_old)
    c_soon = chat(carol, f"Bald alt {tag}")
    c_reused = chat(carol, f"Wieder benutzt {tag}")
    c_fresh = chat(carol, f"Neu {tag}")
    d_old = chat(dave, f"Dave alt {tag}")
    d_noticed = chat(dave, f"Dave gewarnt {tag}")
    _eve_id, eve = add_user(admin, f"eve{tag}")
    e_crafted = chat(eve, "Importiert")
    sub_child = chat(carol, f"Sub-agent: Recherche {tag}")  # hidden child of c_old
    sub_orphan = chat(carol, f"Sub-agent: verwaist {tag}")  # hidden, parent gone
    c_note = chat(carol, f"Notiz {tag}")  # internal, but the user sees it in the note editor
    c_arch = chat(carol, f"Archiviert {tag}")  # archived chats expire like the others (0.12.4 changed archiving)
    req("POST", f"/api/v1/chats/{c_arch}/archive", token=carol)
    # Tags: one only on the old chat (goes with it), one also on a chat that stays.
    for cid, name in ((c_old, f"nuralt{tag}"), (c_old, f"geteilt{tag}"), (c_soon, f"geteilt{tag}")):
        req("POST", f"/api/v1/chats/{cid}/tags", {"name": name}, token=carol)
    now = int(time.time())
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        for cid, days in (
            (c_old, 400),
            (c_soon, 350),
            (c_reused, 400),
            (c_fresh, 10),
            (d_old, 400),
            (d_noticed, 300),
            (e_crafted, 400),
            (sub_child, 30),
            (sub_orphan, 400),
            (c_note, 400),
            (c_arch, 400),
        ):
            cur.execute("UPDATE chat SET updated_at = %s WHERE id = %s", (now - days * DAY, cid))
        # Users can write chat.meta (chat import): a crafted marker and a NUL escape must not break anything.
        cur.execute(
            "UPDATE chat SET meta = %s::json WHERE id = %s",
            ('{"dcc_retention": {"notified_at": "x"}, "bad": "\\u0000"}', e_crafted),
        )
        for cid, parent in ((sub_child, c_old), (sub_orphan, str(uuid.uuid4()))):
            cur.execute(
                "UPDATE chat SET meta = %s::json WHERE id = %s",
                (json.dumps({"internal": True, "type": "subagent", "parent_chat_id": parent}), cid),
            )
        cur.execute(
            "UPDATE chat SET meta = %s::json WHERE id = %s", (json.dumps({"internal": True, "type": "note"}), c_note)
        )
        # A tag id with a NUL (chat import) cannot be a tag row; the deletion must still go through.
        cur.execute("SELECT meta::text FROM chat WHERE id = %s", (c_old,))
        meta = json.loads(cur.fetchone()[0])
        meta["tags"] = [*meta.get("tags", []), "kaputt\u0000tag"]
        cur.execute("UPDATE chat SET meta = %s::json WHERE id = %s", (json.dumps(meta), c_old))
        # Dave was warned two days ago about another chat: no second mail within the interval.
        # (The table exists: the governance hook migrated the bebbi_bot_ tables when Open WebUI started.)
        cur.execute(
            "INSERT INTO bebbi_bot_retention_notice (chat_id, user_id, chat_updated_at, notified_at) VALUES (%s, %s, %s, %s)",
            (d_noticed, dave_id, now - 300 * DAY, now - 2 * DAY),
        )
        cur.execute("UPDATE file SET created_at = created_at - 7*86400 WHERE id = %s", (f_old,))
        old_feedback, new_feedback = str(uuid.uuid4()), str(uuid.uuid4())
        for fid, days in ((old_feedback, 400), (new_feedback, 10)):
            cur.execute(
                "INSERT INTO feedback (id, user_id, version, type, data, meta, snapshot, created_at, updated_at)"
                " VALUES (%s, %s, 0, 'rating', '{}', %s, '{}', %s, %s)",
                (fid, carol_id, json.dumps({"chat_id": c_old}), now - days * DAY, now - days * DAY),
            )
        conn.commit()

    # 0.12.5: moving a chat into a folder keeps its date (models/chats.py update_chat_folder_id_by_id no longer
    # sets updated_at), and retention keys on chat.updated_at, so a folder move does not postpone the deletion.
    folder = req("POST", "/api/v1/folders/", {"name": f"Ordner {tag}"}, token=carol)["id"]
    req("POST", f"/api/v1/chats/{c_soon}/folder", {"folder_id": folder}, token=carol)
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        cur.execute("SELECT updated_at, folder_id FROM chat WHERE id = %s", (c_soon,))
        moved = cur.fetchone()
    check(moved == (now - 350 * DAY, folder), f"folder move keeps chat.updated_at ({moved})")
    # 0.13.4: pinning (and archiving) no longer sets chat.updated_at either, so neither postpones the deletion.
    req("POST", f"/api/v1/chats/{c_soon}/pin", token=carol)
    req("POST", f"/api/v1/chats/{c_soon}/archive", token=carol)
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        cur.execute("SELECT updated_at, pinned, archived FROM chat WHERE id = %s", (c_soon,))
        pinned = cur.fetchone()
    check(pinned == (now - 350 * DAY, True, True), f"pin and archive keep chat.updated_at ({pinned})")
    req("POST", f"/api/v1/chats/{c_soon}/archive", token=carol)
    req("POST", f"/api/v1/chats/{c_soon}/pin", token=carol)

    add_chat_children(carol, carol_id, c_old, c_soon)

    def exists(table, rid):
        with psycopg.connect(DB) as conn, conn.cursor() as cur:
            cur.execute(f"SELECT count(*) FROM {table} WHERE id = %s", (rid,))  # noqa: S608
            return cur.fetchone()[0] > 0

    env = {
        **S3,
        "OWUI_API_KEY": key,
        "DATABASE_URL": DB,
        "MIN_AGE_HOURS": "0.0003",
        "STORAGE_PROVIDER": "s3",
        "CONTENT_ROOT": str(SEEDER / "content"),
        "RETENTION_DAYS": "365",
        "SMTP_HOST": "127.0.0.1",
        "SMTP_PORT": os.environ.get("E2E_SMTP_PORT", "18144"),
        "MAIL_FROM": "Bebbi Bot <noreply@test.local>",
        "WEBUI_URL": "https://chat.test",
    }
    clear_mails()
    rc, out = run("janitor.py", {**env, "SMTP_HOST": "", "DRY_RUN": "false"})
    check(rc == 1 and "ERROR retention: SMTP_HOST" in out, "live retention refuses to run without SMTP_HOST")
    rc, out = run("janitor.py", {**env, "SMTP_HOST": "", "DRY_RUN": "false", "RETENTION_DRY_RUN": "true"})
    check(rc == 0 and f"notice to user {carol_id}" in out, "retention dry run works before SMTP is configured")

    rc, dry = run("janitor.py", {**env, "DRY_RUN": "true"})
    check(rc == 0 and not has_error(dry), "dry run exits 0, no ERROR")
    check(f"notice to user {carol_id}" in dry, "dry run reports the notice to Carol")
    check(f"notice to user {dave_id}" not in dry, "dry run: no notice to Dave within the interval")
    check(mails() == [], "dry run sends no mail")

    rc, first = run("janitor.py", {**env, "DRY_RUN": "false"})
    print(first)
    check(rc == 0 and not has_error(first), "first real run exits 0, no ERROR")
    sent = mails()
    to_carol = [t for to, _, t in sent if to == f"carol{tag}@test.local"]
    check(len(to_carol) == 1, f"one notice to Carol ({len(to_carol)})")
    check(not [to for to, _, _ in sent if to == f"dave{tag}@test.local"], "no notice to Dave within the interval")
    check([to for to, _, _ in sent if to == f"eve{tag}@test.local"], "crafted chat.meta breaks nothing: Eve is warned")
    text = to_carol[0] if to_carol else ""
    for what, cid in (("old", c_old), ("soon", c_soon), ("reused", c_reused), ("note", c_note), ("archived", c_arch)):
        check(f"https://chat.test/c/{cid} " in text, f"notice links the {what} chat")
    check(f"Alter Chat {tag}" not in text, "notice names chats by link, not by title")
    check(f"/c/{c_fresh}" not in text, "notice leaves the fresh chat out")
    check(f"/c/{sub_child}" not in text and f"/c/{sub_orphan}" not in text, "notice leaves hidden internal chats out")
    check(any(line.strip() == "Bebbi Bot: https://chat.test" for line in text.splitlines()), "notice links Bebbi Bot")
    for cid, what in ((c_old, "old"), (c_soon, "soon"), (c_reused, "reused"), (d_old, "Dave's old")):
        check(exists("chat", cid), f"{what} chat kept on the day of the notice")
    check(exists("chat", sub_child), "internal child of a kept chat kept")
    check(exists("chat", c_note), "note chat kept on the day of the notice")
    check(exists("chat", c_arch), "archived chat kept on the day of the notice")
    check(not exists("chat", sub_orphan), "expired internal chat without parent deleted")
    check(not exists("feedback", old_feedback), "year-old feedback deleted")
    check(exists("feedback", new_feedback), "recent feedback kept")

    # Two weeks later; Carol used one chat again in the meantime.
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE bebbi_bot_retention_notice SET notified_at = notified_at - 15 * 86400 WHERE user_id = %s",
            (carol_id,),
        )
        cur.execute("UPDATE chat SET updated_at = %s WHERE id = %s", (now - DAY, c_reused))
        conn.commit()
    clear_mails()
    rc, second = run("janitor.py", {**env, "DRY_RUN": "false"})
    print(second)
    check(rc == 0 and not has_error(second), "second real run exits 0, no ERROR")
    check(not exists("chat", c_old), "expired chat deleted after the notice period")
    check(not exists("chat", sub_child), "its internal child deleted with it")
    check(not exists("chat", c_note), "note chat deleted after its notice period")
    check(not exists("chat", c_arch), "archived chat deleted after its notice period")
    check(not exists("file", f_old), "its file deleted in the same run")
    check_chat_children(exists, c_old, c_soon)
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM tag WHERE user_id = %s", (carol_id,))
        tags = {r[0] for r in cur.fetchall()}
    check(f"nuralt{tag}" not in tags, "tag used only by the deleted chat removed")
    check(f"geteilt{tag}" in tags, "tag still used by another chat kept")
    # 0.13.5: a chat's tags are resource_tag rows (migration b7d4f1a2c960); the deleted chat's links go, the other chat's stay
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        cur.execute("SELECT resource_id FROM resource_tag WHERE user_id = %s AND resource_type = 'chat'", (carol_id,))
        linked = [r[0] for r in cur.fetchall()]
    check(c_old not in linked, "tag links of the deleted chat removed (resource_tag)")
    check(c_soon in linked, "tag link of the chat that stays kept (resource_tag)")
    check(exists("chat", c_soon), "chat a year old only in two weeks kept")
    check(exists("chat", c_reused), "chat used again after the notice kept")
    check(exists("chat", c_fresh), "fresh chat kept")
    check(not [m for m in mails() if f"carol{tag}" in m[0]], "no second notice to Carol")
    return finish()


# --- governance ------------------------------------------------------------------------------
GOV = "/api/v1/bebbi-bot/governance"
KA_GROUP = "AP_PD-StatA_OpenWebUi-KnowledgeAdmin"


def gov(method, path, token, body=None):
    """(status, json) of a governance API call; errors are answers here, not exceptions."""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + GOV + path, data=data, headers=headers, method=method)  # noqa: S310
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:  # noqa: S310
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def governance_cmd():
    admin = admin_token()
    key = api_key(admin)
    tag = uuid.uuid4().hex[:6]
    anna_id, anna = add_user(admin, f"anna{tag}")
    ben_id, ben = add_user(admin, f"ben{tag}")
    status, me = gov("GET", "/me", anna)  # also creates the tables
    check(status == 200, f"API answers for a signed-in user ({status} {me})")
    check(gov("GET", "/me", None)[0] == 401, "API refuses requests without login")
    check(gov("GET", "/admin", anna)[0] == 403, "admin view refused for a user")

    groups = {g["name"]: g["id"] for g in req("GET", "/api/v1/groups/", token=admin)}
    gid = (
        groups.get(KA_GROUP)
        or req("POST", "/api/v1/groups/create", {"name": KA_GROUP, "description": "e2e"}, token=admin)["id"]
    )
    req("POST", f"/api/v1/groups/id/{gid}/users/add", {"user_ids": [anna_id]}, token=admin)

    kbs = {}
    for name in ("declared", "due", "undeclared", "fresh"):
        kbs[name] = req("POST", "/api/v1/knowledge/create", {"name": f"{name} {tag}", "description": "d"}, token=admin)[
            "id"
        ]
    now = int(time.time())
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        cur.execute("UPDATE knowledge SET user_id = %s WHERE id = ANY(%s)", (anna_id, list(kbs.values())))
        cur.execute(
            "UPDATE knowledge SET created_at = %s WHERE id = ANY(%s)",
            (now - 30 * DAY, [kbs["declared"], kbs["due"], kbs["undeclared"]]),
        )
        # What the Entra hook stores at login.
        for uid, company, dept in (
            (anna_id, "Präsidialdepartement", "Statistisches Amt\\Data Competence Center"),
            (ben_id, "Finanzdepartement", "Steuerverwaltung"),
        ):
            cur.execute(
                "INSERT INTO bebbi_bot_gov_user_org (user_id, company, department, updated_at) VALUES (%s, %s, %s, %s)",
                (uid, company, dept, now),
            )
        conn.commit()

    _, me = gov("GET", "/me", anna)
    check(me["is_knowledge_admin"] is True, "Anna is a knowledge admin (group member)")
    check(len(me["scope_options"]) == 4, f"Anna can choose 4 scopes ({[o['label'] for o in me['scope_options']]})")
    form = {
        "scope": ["Präsidialdepartement", "Statistisches Amt"],
        "purpose": "Entscheide",
        "contact": f"Anna.{tag}@bs.ch; team{tag}@dsb.bs.ch",
        "personal_data": False,
        "dsfa_ref": "",
        "swa_done": True,
        "head_approval": "Max Leiter",
    }
    for name in ("declared", "due"):
        status, out = gov("PUT", f"/knowledge/{kbs[name]}/declaration", anna, form)
        check(status == 200 and out["item"]["status"] == "ok", f"Anna declares '{name}' ({status})")
    status, out = gov("PUT", f"/knowledge/{kbs['declared']}/declaration", ben, form)
    check(status == 404, "Ben cannot declare Anna's knowledge base")
    status, out = gov(
        "PUT", f"/knowledge/{kbs['fresh']}/declaration", anna, form | {"personal_data": True, "scope": []}
    )
    check(status == 400 and "Datenpool" in out["detail"], "personal data cannot be visible canton-wide")
    status, out = gov("PUT", f"/knowledge/{kbs['fresh']}/declaration", anna, form | {"contact": "Anna"})
    check(status == 400 and out["detail"].startswith("Kontakt"), "the contact must be canton addresses")
    anna_dir = {e["id"] for e in gov("GET", "/directory", anna)[1]["entries"]}
    ben_dir = {e["id"] for e in gov("GET", "/directory", ben)[1]["entries"]}
    check(kbs["declared"] in anna_dir, "directory shows the entry inside Statistisches Amt")
    check(kbs["declared"] not in ben_dir, "directory hides it from the Finanzdepartement")

    # Access requests go to the declared contact addresses, as stored (lower case, each once).
    entry = next(e for e in gov("GET", "/directory", anna)[1]["entries"] if e["id"] == kbs["declared"])
    check(
        entry["contacts"] == [f"anna.{tag}@bs.ch", f"team{tag}@dsb.bs.ch"],
        f"access requests go to the contact addresses ({entry['contacts']})",
    )
    _, me = gov("GET", "/me", anna)
    check(me["directory_count"] >= 1 and me["owned_knowledge"] == 4, f"/me counts ({me['directory_count']})")

    duties = gov("GET", "/duties", ben)[1]
    status, out = gov("POST", "/role-requests", ben, {"accept": True, "duties_version": duties["version"]})
    check(status == 200 and out["request"]["status"] == "requested", "Ben requests the role")
    ben_request = out["request"]["id"]
    status, out = gov(
        "POST", f"/admin/role-requests/{ben_request}", admin, {"action": "approve", "status": "requested"}
    )
    check(status == 400, "the head of the Dienststelle no longer confirms: no approve step")
    admin_view = gov("GET", "/admin", admin)[1]
    check(
        any(k["id"] == kbs["undeclared"] and k["status"] == "missing" for k in admin_view["knowledge"]),
        "admin view lists the undeclared knowledge base",
    )
    check(
        any(a["id"] == anna_id and not a["granted_request"] for a in admin_view["knowledge_admins"]),
        "admin view flags Anna as group member without a granted request",
    )

    # Dora: granted 40 days ago, but never in the group (no login since, or Entra missed). Her notes add up.
    dora_id, dora = add_user(admin, f"dora{tag}")
    dora_request = gov("POST", "/role-requests", dora, {"accept": True, "duties_version": duties["version"]})[1][
        "request"
    ]["id"]
    gov(
        "POST",
        f"/admin/role-requests/{dora_request}",
        admin,
        {"action": "grant", "status": "requested", "note": "AD-Antrag 7"},
    )
    dora_row = next(r for r in gov("GET", "/admin", admin)[1]["requests"] if r["id"] == dora_request)
    check(
        (dora_row["status"], dora_row["note"]) == ("granted", "AD-Antrag 7"),
        f"DCC grants a request directly ({dora_row['status']!r}, {dora_row['note']!r})",
    )

    # Knowledge admins from before the page: DCC records Cleo's earlier grant and asks Anna to confirm by mail.
    cleo_id, _cleo = add_user(admin, f"cleo{tag}")
    req("POST", f"/api/v1/groups/id/{gid}/users/add", {"user_ids": [cleo_id]}, token=admin)
    status, view = gov("POST", f"/admin/knowledge-admins/{cleo_id}", admin, {"action": "record", "note": "Antrag 2025"})
    cleo_row = next((a for a in view.get("knowledge_admins", []) if a["id"] == cleo_id), {})
    check(status == 200 and cleo_row.get("granted_kind") == "recorded", f"DCC records Cleo's earlier grant ({status})")
    status, view = gov("POST", f"/admin/knowledge-admins/{anna_id}", admin, {"action": "mail"})
    anna_row = next((a for a in view.get("knowledge_admins", []) if a["id"] == anna_id), {})
    check(
        status == 200 and (anna_row.get("ack_mail") or {}).get("state") == "pending",
        f"DCC asks for Anna's confirmation mail ({status})",
    )
    check(gov("POST", f"/admin/knowledge-admins/{anna_id}", admin, {"action": "mail"})[0] == 409, "only one at a time")

    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE bebbi_bot_gov_declaration SET next_due_at = %s WHERE knowledge_id = %s", (now - DAY, kbs["due"])
        )
        cur.execute(
            "UPDATE bebbi_bot_gov_role_request SET updated_at = %s WHERE id = %s", (now - 40 * DAY, dora_request)
        )
        cur.execute("DELETE FROM bebbi_bot_gov_event WHERE kind = 'weekly_report'")  # earlier runs of this test
        # Earlier runs' Doras would fill the report section (50 rows shown) and push this one out.
        cur.execute(
            'DELETE FROM bebbi_bot_gov_role_request WHERE id <> %s AND user_id IN (SELECT id FROM "user"'
            " WHERE email LIKE 'dora%%@test.local')",
            (dora_request,),
        )
        conn.commit()

    env = {
        **S3,
        "OWUI_API_KEY": key,
        "DATABASE_URL": DB,
        "STORAGE_PROVIDER": "s3",
        "CONTENT_ROOT": str(SEEDER / "content"),
        "SMTP_HOST": "127.0.0.1",
        "SMTP_PORT": os.environ.get("E2E_SMTP_PORT", "18144"),
        "MAIL_FROM": "Bebbi Bot <dcc@test.local>",
        "WEBUI_URL": "https://chat.test",
    }
    clear_mails()
    rc, dry = run("janitor.py", {**env, "DRY_RUN": "false", "GOVERNANCE_DRY_RUN": "true"})
    check(rc == 0 and f"remind user {anna_id}" in dry and not mails(), "governance dry run reports, sends nothing")
    rc, first = run("janitor.py", {**env, "DRY_RUN": "false"})
    print("\n".join(line for line in first.splitlines() if line.startswith(("governance", "ERROR"))))
    check(rc == 0 and not has_error(first), "janitor run exits 0, no ERROR")
    sent = mails()
    to_anna = [
        t
        for to, subject, t in sent
        if to == f"anna{tag}@test.local" and "bestätigen" in subject and "Pflichten" not in subject
    ]
    check(len(to_anna) == 1, f"one reminder to Anna ({len(to_anna)})")
    text = to_anna[0] if to_anna else ""
    check(text.startswith("Hallo "), "mails say Du and Hallo")
    ack = [t for to, subject, t in sent if to == f"anna{tag}@test.local" and "Pflichten" in subject]
    check(
        len(ack) == 1 and "https://chat.test/bebbi-bot/governance/#/rolle" in ack[0] and "8.1-pflichten" in ack[0],
        f"confirmation mail to Anna links the role page and the duties ({len(ack)})",
    )
    check(not any(to == f"cleo{tag}@test.local" for to, _, _ in sent), "no duties mail for a recorded grant")
    check(f"undeclared {tag}: nicht deklariert" in text, "reminder lists the undeclared knowledge base")
    check(f"due {tag}: Bestätigung überfällig" in text, "reminder lists the overdue one")
    check(f"- declared {tag}:" not in text and f"fresh {tag}" not in text, "reminder leaves confirmed and new ones out")
    to_ben = [t for to, _, t in sent if to == f"ben{tag}@test.local"]
    check(
        len(to_ben) == 1 and "Datenpool-Verbot" in to_ben[0] and "Das DCC prüft ihn" in to_ben[0], "duties mail to Ben"
    )
    report = [t for to, s, t in sent if to == "dcc@test.local" and "Wochenbericht" in s]
    check(len(report) == 1, "weekly report to DCC")
    rtext = report[0] if report else ""
    check(
        f"due {tag}" in rtext and f"ben{tag}" in rtext and f"anna{tag}" in rtext,
        "report lists overdue, request, member",
    )
    check(
        f"dora{tag}" in rtext and "noch nicht in" in rtext,
        "report lists the role granted 40 days ago whose user was never in the group",
    )

    # Another of Anna's knowledge bases becomes due: she was reminded today, so no second mail.
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE bebbi_bot_gov_declaration SET next_due_at = %s WHERE knowledge_id = %s",
            (now - DAY, kbs["declared"]),
        )
        conn.commit()
    clear_mails()
    rc, _ = run("janitor.py", {**env, "DRY_RUN": "false"})
    check(rc == 0 and mails() == [], "second run sends nothing again (one reminder per owner and interval)")

    # Anna confirms the duties on the role page; the next run mails her the text she confirmed.
    status, out = gov("POST", "/role-acknowledgement", anna, {"accept": True, "duties_version": duties["version"]})
    check(status == 200 and out["request"]["kind"] == "acknowledgement", f"Anna confirms the duties ({status})")
    clear_mails()
    run("janitor.py", {**env, "DRY_RUN": "false"})
    acked = [t for to, subject, t in mails() if to == f"anna{tag}@test.local" and "Deine Bestätigung" in subject]
    check(len(acked) == 1 and "Datenpool-Verbot" in acked[0], "duties mail after the confirmation")

    # Dora reaches the group: recorded once. Removed again later (role taken back in Entra): not reported.
    req("POST", f"/api/v1/groups/id/{gid}/users/add", {"user_ids": [dora_id]}, token=admin)
    run("janitor.py", {**env, "DRY_RUN": "false"})
    req("POST", f"/api/v1/groups/id/{gid}/users/remove", {"user_ids": [dora_id]}, token=admin)
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM bebbi_bot_gov_event WHERE kind = 'grant_applied' AND subject = %s", (dora_request,)
        )
        check(cur.fetchone()[0] == 1, "a grant seen in the group is recorded once")
        cur.execute("DELETE FROM bebbi_bot_gov_event WHERE kind = 'weekly_report'")
        conn.commit()
    clear_mails()
    run("janitor.py", {**env, "DRY_RUN": "false"})
    report = [t for to, s, t in mails() if to == "dcc@test.local" and "Wochenbericht" in s]
    check(
        len(report) == 1 and f"dora{tag}" not in report[0],
        "a role removed from the group after it was applied is not reported as never applied",
    )

    req("DELETE", f"/api/v1/knowledge/{kbs['declared']}/delete", token=admin)
    run("janitor.py", {**env, "DRY_RUN": "false"})
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM bebbi_bot_gov_declaration WHERE knowledge_id = %s", (kbs["declared"],))
        check(cur.fetchone()[0] == 0, "declaration of a deleted knowledge base removed")

    page = urllib.request.urlopen(f"{BASE}/bebbi-bot/governance/")  # noqa: S310
    body = page.read().decode()
    check(
        "<title>Bebbi Bot Governance Manager</title>" in body,
        "page served at /bebbi-bot/governance/ (needs bun run generate)",
    )
    return finish()


# --- citation numbers over two turns ---------------------------------------------------------------------------
def citations_cmd():
    """Two turns with fetch_webpage against the scripted stub (llm_stub.py). 0.13.5 numbers sources over the whole chat
    (`citation_ids`, a saved number is the badge): turn 1 loads two pages (1 and 2), turn 2 a third one, which must be
    3 in the text the model reads, on the emitted and saved source, and survive citation_cleanup (/api/chat/completed).
    """
    admin = admin_token()
    run("seed.py", {"OWUI_API_KEY": api_key(admin), "CONTENT_ROOT": str(SEEDER / "content")})
    tag = uuid.uuid4().hex[:6]
    _, user = add_user(admin, f"cite{tag}")
    chat_id = req("POST", "/api/v1/chats/new", {"chat": {"title": "Zitate", "history": {"messages": {}}}}, token=user)[
        "id"
    ]
    history: dict[str, dict] = {}
    chain: list[dict] = []
    session = str(uuid.uuid4())

    def turn(text):
        uid, aid = str(uuid.uuid4()), str(uuid.uuid4())
        parent = chain[-1]["id"] if chain else None
        history[uid] = {"id": uid, "role": "user", "content": text, "parentId": parent, "childrenIds": [aid]}
        history[aid] = {
            "id": aid, "role": "assistant", "content": "", "parentId": uid, "childrenIds": [],
            "model": "bebbi-bot", "done": False,
        }  # fmt: skip
        if parent:
            history[parent]["childrenIds"] = [uid]
        chat = {"title": "Zitate", "history": {"messages": history, "currentId": aid}, "messages": [*chain]}
        req("POST", f"/api/v1/chats/{chat_id}", {"chat": chat}, token=user)
        messages = [{"role": m["role"], "content": m["content"]} for m in chain] + [{"role": "user", "content": text}]
        req(
            "POST",
            "/api/chat/completions",
            {
                "model": "bebbi-bot", "stream": True, "messages": messages, "chat_id": chat_id, "id": aid,
                "session_id": session, "tool_ids": ["fetch_url_tool"], "params": {"function_calling": "native"},
                "user_message": history[uid], "parent_id": uid,
            },
            token=user,
        )  # fmt: skip
        done = None
        for _ in range(90):
            time.sleep(1)
            done = req("GET", f"/api/v1/chats/{chat_id}", token=user)["chat"]["history"]["messages"].get(aid)
            if done and done.get("done") and done.get("content"):
                break
        else:
            raise RuntimeError(f"no answer to {text!r}: {done}")
        # What the browser does after the answer: the outlet filters (citation_cleanup) may change the text.
        completed = req(
            "POST",
            "/api/chat/completed",
            {
                "model": "bebbi-bot", "chat_id": chat_id, "session_id": session, "id": aid,
                "messages": [*({k: m[k] for k in ("id", "role", "content")} for m in chain), history[uid], done],
            },
            token=user,
        )  # fmt: skip
        history[aid] = done
        chain.extend([history[uid], done])
        return done, completed["messages"][-1]["content"]

    pages = [f"http://llm:8000/page/{n}" for n in (1, 2, 3)]
    first, first_text = turn(f"FETCH {pages[0]} FETCH {pages[1]}")
    numbers1 = sorted(n for s_ in first.get("sources") or [] for n in s_.get("citation_ids") or [])
    check(numbers1 == [1, 2], f"turn 1: the sources carry the numbers 1 and 2 (saved: {numbers1})")
    check("[1]" in first_text and "[2]" in first_text, f"turn 1: markers [1] and [2] kept ({first_text!r})")
    second, second_text = turn(f"FETCH {pages[2]}")
    sources = second.get("sources") or []
    check(
        [s_.get("citation_ids") for s_ in sources] == [[3]],
        f"turn 2: the new page is number 3 on its source, not 1 ({[s_.get('citation_ids') for s_ in sources]})",
    )
    check("[3]" in second_text, f"turn 2: marker [3] survives citation_cleanup ({second_text!r})")
    check("[1]" not in second_text, "turn 2: no marker of turn 1's numbering")
    return finish()


def counts():
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        out = {}
        for t in ("file", "model", "model_history", "document_chunk", "prompt", "skill", "note", "folder", "calendar"):
            cur.execute(f"SELECT count(*) FROM {t}")  # noqa: S608
            out[t] = cur.fetchone()[0]
        return out


def finish():
    print(f"\n{len(FAILED)} failed" if FAILED else "\nall checks passed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    cmds = {
        "seed": seed_cmd,
        "janitor": janitor_cmd,
        "retention": retention_cmd,
        "governance": governance_cmd,
        "citations": citations_cmd,
        "bucket": lambda: ensure_bucket() or 0,
    }
    if len(sys.argv) != 2 or sys.argv[1] not in cmds:
        sys.exit(__doc__)
    sys.exit(cmds[sys.argv[1]]())
