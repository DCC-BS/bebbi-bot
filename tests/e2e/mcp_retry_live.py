"""Open WebUI's own MCPClient against an MCP server that answers the next n POSTs with 503 (docs/mcp.md, "Retries").

Run inside the built image, where the hooks are installed (the container of the image e2e stack will do):

    docker cp tests/e2e/mcp_retry_live.py <owui container>:/tmp/
    docker exec -e PYTHONPATH=/app/backend -e NO_PROXY=127.0.0.1 [-e DCC_ENABLE_MCP_HTTP_RETRY=False] -w /app/backend \
        <owui container> python3 /tmp/mcp_retry_live.py

Prints, per case, the time taken, whether the calling task was cancelled (it must not be) and the outcome,
then asserts them: with the hook on, up to 3 failures in a row are retried away and 9 are not; with it off, every
failure surfaces. Either way the calling task is never cancelled and the next client works. MCP_RETRY_PORT moves
the fake server off 18999.
"""
# ruff: noqa: E402

import asyncio
import os
import threading
import time

import uvicorn
from mcp.server.mcpserver import MCPServer

srv = MCPServer("t")


@srv.tool()
def add(a: int, b: int) -> int:
    return a + b


state = {"fail": 0, "seen": 0, "kinds": []}
inner = srv.streamable_http_app()


async def app(scope, receive, send):
    if scope["type"] == "http" and scope["method"] == "POST" and state["fail"] > 0:
        state["fail"] -= 1
        body = b""
        while True:
            m = await receive()
            body += m.get("body", b"")
            if not m.get("more_body"):
                break
        state["seen"] += 1
        await send({"type": "http.response.start", "status": 503, "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"Service Unavailable"})
        return
    await inner(scope, receive, send)


PORT = int(os.environ.get("MCP_RETRY_PORT", "18999"))
cfg = uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning")
server = uvicorn.Server(cfg)
threading.Thread(target=server.run, daemon=True).start()
time.sleep(2)

from open_webui.utils.mcp.client import MCPClient, create_httpx_client

print("hook on factory:", getattr(create_httpx_client, "dcc_mcp_http_retry", False))
HOOK = getattr(create_httpx_client, "dcc_mcp_http_retry", False)
URL = f"http://127.0.0.1:{PORT}/mcp"
results = {}


async def case(name, phase, n):
    c = MCPClient(server_name="t")
    task = asyncio.current_task()
    t0 = time.time()
    res = "ok"
    try:
        state["fail"] = n if phase == "connect" else 0
        await c.connect(URL)
        if phase == "list":
            state["fail"] = n
        await c.list_tool_specs()
        if phase == "call":
            state["fail"] = n
        out = await c.call_tool("add", {"a": 2, "b": 3})
        res = "ok " + str([x.get("text") for x in out])
    except BaseException as e:
        res = f"{type(e).__name__}: {str(e)[:70]}"
    finally:
        state["fail"] = 0
        await c.disconnect()
    print(f"{name:34s} {time.time() - t0:5.1f}s main_task_cancelled={task.cancelling()} -> {res}")
    results[name] = (task.cancelling(), res)


async def main():
    for name, phase, n in [
        ("no failure", "connect", 0),
        ("2x503 at connect", "connect", 2),
        ("3x503 at list", "list", 3),
        ("3x503 at call", "call", 3),
        ("9x503 at call", "call", 9),
    ]:
        await case(name, phase, n)
    # chat survives after a failed call and the next client works
    await case("after the failures", "connect", 0)


asyncio.run(main())

assert all(cancelled == 0 for cancelled, _ in results.values()), results
assert results["no failure"][1].startswith("ok"), results
assert results["after the failures"][1].startswith("ok"), results
retried_away = ("2x503 at connect", "3x503 at list", "3x503 at call")
assert all(results[n][1].startswith("ok") == bool(HOOK) for n in retried_away), results
assert not results["9x503 at call"][1].startswith("ok"), results


async def same_client():
    c = MCPClient(server_name="t")
    await c.connect(URL)
    state["fail"] = 1
    try:
        await c.call_tool("add", {"a": 1, "b": 1})
        r1 = "ok"
    except BaseException as e:
        r1 = type(e).__name__
    state["fail"] = 0
    try:
        r2 = (await c.call_tool("add", {"a": 1, "b": 1}))[0]["text"]
    except BaseException as e:
        r2 = type(e).__name__ + str(e)[:50]
    print(f"same client: failed call -> {r1}; next call on the same client -> {r2}")
    await c.disconnect()
    assert (r1 == "ok") == bool(HOOK), r1
    assert r2 == "2", r2


asyncio.run(same_client())
print("all assertions passed")
