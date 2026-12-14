"""Machines (0.13.5: renamed terminals, SSH machines, "this computer as a machine") are unreachable for a normal user
with our config (no `machines.connections`, no `TERMINAL_SERVER_CONNECTIONS`), against the owui-image stack.

    uv run python tests/e2e/image/machines_check.py        # needs e2e_files.py to have created the admin first

Open WebUI's side is `routers/machines.py`: listing and proxying need only a verified user and answer from the configured
connections (none); every route that adds a machine (SSH keypair, probe, authorize, create; this computer; managed
install/upgrade/configure/restart/uninstall) takes an admin. The WebSocket routes authenticate with a first message and
close when no machine matches. This asserts all of it as a plain user, and that the admin-only routes refuse that user.
"""

import json
import socket
import subprocess
import sys
import urllib.error
import urllib.request
import uuid

BASE = "http://127.0.0.1:18130"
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
        r = urllib.request.urlopen(urllib.request.Request(BASE + path, data, h, method=method), timeout=120)
        raw = r.read()
        return r.status, (json.loads(raw) if raw[:1] in (b"{", b"[") else raw.decode(errors="replace"))
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def ws_outcome(path, token):
    """Raw WebSocket: handshake, then the first-message auth Open WebUI asks for. Returns "refused <code>" for a refused
    handshake, "closed <code>" for a connection closed after the handshake, "open" when it stays open."""
    s = socket.create_connection(("127.0.0.1", 18130), timeout=15)
    s.sendall(
        f"GET {path} HTTP/1.1\r\nHost: x\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n"
        "Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n".encode()
    )
    head = s.recv(4096)
    status = int(head.split(b" ", 2)[1])
    if status != 101:
        s.close()
        return f"refused {status}"
    payload = json.dumps({"type": "auth", "token": token}).encode()
    mask = b"\x01\x02\x03\x04"
    size = len(payload)  # a JWT is longer than 125 bytes: 16-bit length
    frame = (
        bytes([0x81, 0x80 | 126])
        + size.to_bytes(2, "big")
        + mask
        + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    )
    s.sendall(frame)
    try:
        data = s.recv(4096)
    except TimeoutError:
        s.close()
        return "open"
    s.close()
    if data and data[0] & 0x0F == 0x8 and len(data) >= 4:
        return f"closed {int.from_bytes(data[2:4], 'big')}"
    return "open"


st, me = call("POST", "/api/v1/auths/signin", {"email": "admin@example.com", "password": "pw-test-1234"})
if st != 200:
    sys.exit("FAIL no admin: run e2e_files.py first")
admin = me["token"]
email = f"user-{uuid.uuid4().hex[:8]}@example.com"
st, user = call(
    "POST", "/api/v1/auths/add", {"name": "U", "email": email, "password": "pw-test-1234", "role": "user"}, admin
)
check(st == 200 and user and user.get("role") == "user", f"normal user created ({st})")
tok = (
    user["token"]
    if st == 200 and "token" in user
    else call("POST", "/api/v1/auths/signin", {"email": email, "password": "pw-test-1234"})[1]["token"]
)

st, who = call("GET", "/api/v1/auths/", token=tok)
check(
    st == 200 and who.get("role") == "user",
    f"the session is a plain user's ({st} {who.get('role') if st == 200 else ''})",
)
st, cfg = call("GET", "/api/config", token=tok)
features = (cfg or {}).get("features", {})
check(
    st == 200 and not features.get("enable_machines"),
    f"/api/config features.enable_machines is {features.get('enable_machines')!r}",
)

st, listed = call("GET", "/api/v1/machines/", token=tok)
check(st == 200 and listed == [], f"GET /api/v1/machines/ lists nothing ({st} {listed})")
st, _ = call("GET", "/api/v1/machines/", token=None)
check(st in (401, 403), f"GET /api/v1/machines/ without a session answers {st}")

# Adding a machine needs an admin: SSH, "this computer" (server as a machine), managed installs.
admin_only = [
    ("POST", "/api/v1/machines/ssh/keypair", {}),
    ("POST", "/api/v1/machines/ssh/probe", {"host": "127.0.0.1", "user": "root"}),
    ("POST", "/api/v1/machines/ssh/authorize", {"host": "127.0.0.1", "user": "root", "password": "x"}),
    ("POST", "/api/v1/machines/ssh", {"id": "x", "host": "127.0.0.1", "user": "root"}),
    ("GET", "/api/v1/machines/local", None),
    ("POST", "/api/v1/machines/local", {"id": "this-server"}),
    ("POST", "/api/v1/machines/managed/x/upgrade", {}),
    ("POST", "/api/v1/machines/managed/x/install", {"packages": ["curl"]}),
    ("POST", "/api/v1/machines/managed/x/configure", {}),
    ("POST", "/api/v1/machines/managed/x/restart", None),
    ("GET", "/api/v1/machines/managed/x/logs", None),
    ("DELETE", "/api/v1/machines/managed/x", None),
]
for method, path, body in admin_only:
    st, _ = call(method, path, body, tok)
    check(
        st in (401, 403),
        f"user: {method} {path} answers {st} (Open WebUI answers 401 to a non-admin on an admin route)",
    )
st, _ = call("GET", "/api/v1/machines/local", token=admin)
check(st == 200, "control: the same route answers an admin (the check above is not a routing accident)")

# Using a machine: nothing is configured, so every id is unknown.
for sid in ("this-server", "local", "ssh:x", "tether:abc"):
    st, body = call("GET", f"/api/v1/machines/{sid}/api/ports", token=tok)
    check(st in (403, 404, 400), f"user: GET /api/v1/machines/{sid}/... answers {st}")
for path in ("/api/v1/machines/this-server/execute", "/api/v1/machines/tether:abc/events"):
    outcome = ws_outcome(path, tok)
    check(outcome.startswith(("refused", "closed")), f"user: websocket {path}: {outcome}")

# Selecting a machine in a chat completion: refused (or ignored) without running anything.
for machine in ("this-server", "ssh:x"):
    st, body = call(
        "POST",
        "/api/chat/completions",
        {
            "model": "gemma-4-31b",
            "stream": False,
            "max_tokens": 10,
            "machine_id": machine,
            "messages": [{"role": "user", "content": "Sag Hallo."}],
        },
        admin,
    )
    check(
        st in (400, 403, 404, 503),
        f"chat completion with machine_id={machine} (as admin: nothing is configured, 503 machine not found) answers {st}",
    )
    st, body = call(
        "POST",
        "/api/chat/completions",
        {
            "model": "gemma-4-31b",
            "stream": False,
            "max_tokens": 10,
            "machine_id": machine,
            "messages": [{"role": "user", "content": "Sag Hallo."}],
        },
        tok,
    )
    # 400: the model is not shared with the user; 503: it is, and the machine is unknown (as for the admin). Either way
    # nothing ran.
    check(st in (400, 403, 404, 503), f"user: chat completion with machine_id={machine} answers {st}")

# No machine process or SSH key was created on the server by any of this.
out = subprocess.run(
    ["docker", "exec", "owui-image-owui-1", "sh", "-c", "ls ~/.ssh /app/backend/owui-data 2>&1 | tr '\\n' ' '"],
    capture_output=True,
    text=True,
).stdout
check(
    "id_" not in out and "machines" not in out, f"no SSH key or machine directory on the server ({out.strip()[:120]})"
)

print()
if fails:
    print(f"{len(fails)} check(s) failed")
    sys.exit(1)
print("all checks passed")
