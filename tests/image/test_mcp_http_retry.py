"""Tests for the MCP HTTP retry hook (mcp_http_retry.py)."""

import json
import types

import httpx2
import pytest

import mcp_http_retry as hook

URL = "https://mcp-grosserrat.statistik.bs.ch/mcp"


class Script(httpx2.AsyncBaseTransport):
    """Answers with the given statuses in order (an exception class raises); records the bodies it got."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.bodies: list[bytes] = []
        self.closed = False

    async def handle_async_request(self, request):
        self.bodies.append(await request.aread())
        step = self.steps.pop(0)
        if isinstance(step, type) and issubclass(step, Exception):
            raise step("boom", request=request)
        status, headers = step if isinstance(step, tuple) else (step, {})
        return httpx2.Response(status, headers=headers, json={"jsonrpc": "2.0", "id": 1, "result": {}})

    async def aclose(self):
        self.closed = True


def transport(inner, retries=5):
    waits: list[float] = []

    async def sleep(seconds):
        waits.append(seconds)

    return hook.RetryTransport(inner, retries, sleep=sleep), waits


async def post(t, method="tools/list"):
    async with httpx2.AsyncClient(transport=t) as client:
        return await client.post(URL, json={"jsonrpc": "2.0", "id": 1, "method": method})


async def test_503_burst_is_retried_with_backoff_and_the_body_resent():
    inner = Script(503, 503, 200)
    t, waits = transport(inner)
    response = await post(t)
    assert response.status_code == 200
    assert waits == [0.5, 1.0]
    assert len(set(inner.bodies)) == 1 and b"tools/list" in inner.bodies[0]  # same JSON-RPC request each time


@pytest.mark.parametrize("status", [502, 503, 504])
async def test_every_gateway_status_is_retried_for_other_methods(status):
    assert {502, 503, 504} == hook.RETRY_STATUSES
    for method in ("initialize", "tools/list", "resources/read"):
        t, waits = transport(Script(status, 200))
        assert (await post(t, method)).status_code == 200
        assert waits == [0.5]


@pytest.mark.parametrize("status", [502, 504])
async def test_tool_calls_are_not_retried_after_502_or_504(status):
    t, waits = transport(Script(status, 200))
    assert (await post(t, "tools/call")).status_code == status
    assert waits == []


async def test_tool_calls_are_retried_after_503_and_connect_errors():
    t, waits = transport(Script(503, httpx2.ConnectError, httpx2.ConnectTimeout, 200))
    assert (await post(t, "tools/call")).status_code == 200
    assert waits == [0.5, 1.0, 2.0]


async def test_tool_calls_are_not_retried_after_a_dropped_connection():
    t, waits = transport(Script(httpx2.RemoteProtocolError, 200))
    with pytest.raises(httpx2.RemoteProtocolError):
        await post(t, "tools/call")
    assert waits == []


async def test_a_batch_with_a_tool_call_and_an_unreadable_body_count_as_calls():
    async def send(content):
        t, waits = transport(Script(504, 200))
        async with httpx2.AsyncClient(transport=t) as client:
            return (await client.post(URL, content=content)).status_code, waits

    batch = json.dumps([
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call"},
    ])
    assert await send(batch) == (504, [])
    assert await send(b"not json") == (504, [])
    assert await send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"})) == (200, [0.5])


async def test_connection_errors_are_retried():
    t, waits = transport(Script(httpx2.ConnectError, httpx2.RemoteProtocolError, 200))
    assert (await post(t)).status_code == 200
    assert waits == [0.5, 1.0]


async def test_after_the_last_retry_the_503_goes_through():
    t, waits = transport(Script(503, 503, 503), retries=2)
    assert (await post(t)).status_code == 503
    assert waits == [0.5, 1.0]
    t, _ = transport(Script(httpx2.ConnectError, httpx2.ConnectError), retries=1)
    with pytest.raises(httpx2.ConnectError):
        await post(t)


async def test_other_statuses_are_not_retried():
    for status in (200, 400, 401, 404, 500):
        t, waits = transport(Script(status))
        assert (await post(t)).status_code == status
        assert waits == []


async def test_short_retry_after_wins_long_one_is_ignored():
    t, waits = transport(Script((503, {"Retry-After": "2"}), (503, {"Retry-After": "120"}), 200))
    assert (await post(t)).status_code == 200
    assert waits == [2.0, 1.0]


async def test_close_reaches_the_inner_transport():
    inner = Script()
    t, _ = transport(inner)
    await t.aclose()
    assert inner.closed


# --- installation ----------------------------------------------------------------------------------------------------


def fake_mcp_client_module():
    def build(headers=None, auth=None):
        # like Open WebUI 0.12.4's create_httpx_client, with a proxy mount as HTTPS_PROXY creates one
        return httpx2.AsyncClient(headers=headers, auth=auth, mounts={"https://": httpx2.AsyncHTTPTransport()})

    module = types.ModuleType("open_webui.utils.mcp.client")
    module.create_httpx_client = build  # ty: ignore[unresolved-attribute]
    return module


async def test_install_wraps_the_factory_and_the_proxy_mounts(monkeypatch):
    monkeypatch.setenv("DCC_MCP_HTTP_RETRIES", "3")
    module = fake_mcp_client_module()
    hook.install_mcp_http_retry_hook(module)
    for name in hook.FACTORIES:
        client = getattr(module, name)(headers={"Accept": "application/json"})
        assert isinstance(client._transport, hook.RetryTransport)
        assert client._transport.retries == 3
        assert all(isinstance(t, hook.RetryTransport) for t in client._mounts.values() if t is not None)
        assert client.headers["Accept"] == "application/json"
        await client.aclose()


def test_install_off_or_without_target(monkeypatch):
    monkeypatch.setenv("DCC_MCP_HTTP_RETRIES", "0")
    module = fake_mcp_client_module()
    before = module.create_httpx_client
    hook.install_mcp_http_retry_hook(module)
    assert module.create_httpx_client is before
    monkeypatch.setenv("DCC_MCP_HTTP_RETRIES", "5")
    renamed = types.ModuleType("open_webui.utils.mcp.client")
    hook.install_mcp_http_retry_hook(renamed)  # logs an ERROR, no exception
    assert not hasattr(renamed, "create_httpx_client")
