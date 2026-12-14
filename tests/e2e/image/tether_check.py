"""Tether is refused and costs Redis nothing (tether_block hook), against the owui-image stack.

    uv run python tests/e2e/image/tether_check.py            # block on (default): all checks
    DCC_ENABLE_TETHER_BLOCK=False docker compose ... up -d owui; uv run python tests/e2e/image/tether_check.py --open
        # control without the hook: Tether answers, and every chat completion SCANs Redis for presences

Without the hook, `GET /api/models` (`main.py`: `get_tether_models` -> `hub.presences`) and `GET /api/v1/tools/`
(`routers/tools.py`: `get_tether_tool_servers`) ask the Tether hub for presences; with Redis that is a SCAN of the whole
keyspace per call. With the hook (default) there is none. At 0.13.4 a chat completion only does so when a terminal is
selected, so the chat call here only has to answer 200. Needs `e2e_files.py` to have created the admin first.
"""

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:18130"
OPEN = "--open" in sys.argv
fails = []


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)
    return bool(ok)


def call(method, path, body=None, token=None, headers=None):
    h = dict(headers or {})
    if token:
        h["Authorization"] = "Bearer " + token
    data = json.dumps(body).encode() if body is not None else None
    if data:
        h["Content-Type"] = "application/json"
    try:
        r = urllib.request.urlopen(urllib.request.Request(BASE + path, data, h, method=method), timeout=300)
        return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, None


def handshake():
    """Status of a WebSocket upgrade to the Tether endpoint (raw HTTP, no client library)."""
    import socket

    s = socket.create_connection(("127.0.0.1", 18130), timeout=10)
    s.sendall(
        b"GET /api/v1/tether/connect HTTP/1.1\r\nHost: x\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n"
        b"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n"
    )
    line = s.recv(200).split(b"\r\n", 1)[0].decode()
    s.close()
    return int(line.split()[1])


st, me = call("POST", "/api/v1/auths/signin", {"email": "admin@example.com", "password": "pw-test-1234"})
if st != 200 or not me or not me.get("token"):
    print("FAIL admin sign-in; run e2e_files.py first")
    sys.exit(1)
tok = me["token"]

code = handshake()
check(code == 101 if OPEN else code == 403, f"websocket handshake to /api/v1/tether/connect answers {code}")
st, cfg = call("GET", "/api/config")
check(
    st == 200 and cfg["features"]["tether"] is OPEN,
    f"/api/config features.tether is {cfg and cfg['features'].get('tether')}",
)

if not OPEN:  # without the hook these paths fall through to the SPA page (not JSON)
    for path in ("/api/v1/tether/devices", "/api/v1/tether/connect"):
        st, _ = call("GET", path, token=tok)
        check(st == 403, f"GET {path} answers {st}, 403 expected")

mon = subprocess.Popen(
    ["docker", "exec", "owui-image-redis-1", "redis-cli", "monitor"],
    stdout=subprocess.PIPE,
    stderr=subprocess.DEVNULL,
    text=True,
)
time.sleep(1)
st, r = call(
    "POST",
    "/api/chat/completions",
    {
        "model": "gemma-4-31b",
        "stream": False,
        "max_tokens": 20,
        "messages": [{"role": "user", "content": "Sag Hallo."}],
    },
    tok,
)
check(st == 200 and r and r["choices"][0]["message"]["content"], f"chat completion answered ({st})")
st, _ = call("GET", "/api/models", token=tok)
check(st == 200, f"GET /api/models answered ({st})")
st, _ = call("GET", "/api/v1/tools/", token=tok)
check(st == 200, f"GET /api/v1/tools/ answered ({st})")
time.sleep(1)
mon.terminate()
lines = (mon.stdout.read() or "").lower().splitlines()
scans = [line for line in lines if '"scan"' in line]
tether = [line for line in lines if "tether" in line]
print(f"   redis commands seen: {len(lines)}, SCAN: {len(scans)}, mentioning tether: {len(tether)}")
if OPEN:
    check(len(scans) > 0, "control without the hook: /api/models and /api/v1/tools/ SCAN Redis for Tether presences")
else:
    check(len(scans) == 0 and len(tether) == 0, "with the hook: no SCAN and no Tether key or channel touched on Redis")
sys.exit(1 if fails else 0)
