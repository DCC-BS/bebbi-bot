"""Tether block: refused routes, silenced hub, features.tether off, loud failure when upstream moves.

Built with real FastAPI (the image ships 0.136.3): routers included flat or nested, ``APIWebSocketRoute``s.
"""

import sys
import types

import pytest
from fastapi import APIRouter, FastAPI, WebSocket
from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import PlainTextResponse
from starlette.routing import Mount, Route
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import tether_block as hook


def tether_router(reached: list) -> APIRouter:
    router = APIRouter()

    @router.websocket("/connect")
    async def connect(ws: WebSocket):
        reached.append(True)
        await ws.accept()
        await ws.send_text("connected")

    return router


def make_main(*, tether: bool = True, nested: bool = False, gzip_config: bool = False):
    """Shaped like open_webui.main: ``main.tether`` the router module, routers included with a prefix, /api/config,
    the SPA mounted last on "/"."""
    reached: list = []
    app = FastAPI()
    if gzip_config:
        app.add_middleware(GZipMiddleware, minimum_size=0)  # like Open WebUI's CompressMiddleware, inside ours
    router = tether_router(reached) if tether else APIRouter()
    if tether and nested:
        outer = APIRouter()
        outer.include_router(router, prefix="/tether")
        app.include_router(outer, prefix="/api/v1")
    elif tether:
        app.include_router(router, prefix="/api/v1/tether")
    other = APIRouter()

    @other.get("/ping")
    def ping():
        return "pong"

    app.include_router(other, prefix="/api/v1/other")

    @app.get("/api/config")
    async def config():
        return {"features": {"tether": True, "auth": True, "slim": True}, "name": "Open WebUI"}

    @app.post("/api/config")
    async def config_post():
        return {"features": {"tether": True}}

    spa = FastAPI(routes=[Route("/{path:path}", lambda r: PlainTextResponse("spa"), methods=["GET"])])
    app.router.routes.append(Mount("/", app=spa))
    return types.SimpleNamespace(app=app, tether=types.SimpleNamespace(router=router), reached=reached)


class FakeHub:
    def __init__(self):
        self.calls = []

    async def presences(self, user_id):
        self.calls.append("presences")
        return [{"connection_id": "c", "services": ["open_terminal"]}]

    async def presence(self, user_id, connection_id):
        self.calls.append("presence")
        return {"connection_id": connection_id}

    async def start(self):
        self.calls.append("start")


@pytest.fixture
def hub(monkeypatch):
    """open_webui.utils.tether with a hub that records what reaches it (the originals)."""
    fake = FakeHub()
    module = types.ModuleType("open_webui.utils.tether")
    module.hub = fake
    for name, obj in (
        ("open_webui", types.ModuleType("open_webui")),
        ("open_webui.utils", types.ModuleType("open_webui.utils")),
    ):
        monkeypatch.setitem(sys.modules, name, obj)
    sys.modules["open_webui.utils"].tether = module
    monkeypatch.setitem(sys.modules, "open_webui.utils.tether", module)
    return fake


def refused(client, path="/api/v1/tether/connect"):
    with pytest.raises(WebSocketDisconnect) as err, client.websocket_connect(path):
        pass
    return err.value.code


@pytest.mark.parametrize("nested", [False, True])
def test_the_websocket_handshake_is_refused_and_upstream_never_runs(hub, nested):
    main = make_main(nested=nested)
    assert hook.install_tether_block_hook(main) is True
    client = TestClient(main.app)
    assert refused(client) == 1008
    assert main.reached == []


def test_all_tether_paths_and_methods_answer_403_not_the_spa(hub):
    main = make_main()
    hook.install_tether_block_hook(main)
    client = TestClient(main.app)
    for path in ("/api/v1/tether", "/api/v1/tether/connect", "/api/v1/tether/anything/else", "/api/v1/tether/"):
        assert client.get(path).status_code == 403
    assert client.post("/api/v1/tether/connect").status_code == 403
    assert refused(client, "/api/v1/tether/other") == 1008


def test_neighbouring_routes_and_the_spa_stay(hub):
    main = make_main()
    hook.install_tether_block_hook(main)
    client = TestClient(main.app)
    assert client.get("/api/v1/other/ping").json() == "pong"
    assert client.get("/api/v1/tetherx").text == "spa"  # prefix match is on whole path segments
    assert client.get("/c/123").text == "spa"


def test_the_hub_lists_and_relays_nothing_and_never_starts(hub):
    """get_terminal_connections runs on every chat completion; with Redis the hub would subscribe and SCAN each time."""
    import asyncio

    main = make_main()
    hook.install_tether_block_hook(main)
    assert asyncio.run(hub.presences("u")) == [] and asyncio.run(hub.presence("u", "c")) is None
    asyncio.run(hub.start())
    assert hub.calls == []


@pytest.mark.parametrize("gzip_config", [False, True])
def test_the_config_hides_the_tether_feature(hub, gzip_config):
    main = make_main(gzip_config=gzip_config)
    assert TestClient(make_main(gzip_config=gzip_config).app).get("/api/config").json()["features"]["tether"] is True
    hook.install_tether_block_hook(main)
    client = TestClient(main.app)
    response = client.get("/api/config", headers={"Accept-Encoding": "gzip"})
    body = response.json()
    assert body["features"] == {"tether": False, "auth": True, "slim": True} and body["name"] == "Open WebUI"
    assert int(response.headers["content-length"]) == len(response.content)
    assert client.post("/api/config").json() == {"features": {"tether": True}}  # only GET is rewritten


def test_a_config_that_is_not_json_passes_unchanged(hub):
    main = make_main()
    main.app.router.routes.insert(0, Route("/api/config", lambda r: PlainTextResponse("<html>"), methods=["GET"]))
    hook.install_tether_block_hook(main)
    assert TestClient(main.app).get("/api/config").text == "<html>"


def test_a_moved_router_fails_the_hook(hub):
    main = make_main(tether=False)
    with pytest.raises(RuntimeError, match="no tether router with a WebSocket route"):
        hook.install_tether_block_hook(main)
    with pytest.raises(RuntimeError, match="no tether router"):
        hook.install_tether_block_hook(types.SimpleNamespace(app=FastAPI()))


def test_a_changed_hub_fails_the_hook(hub):
    async def noop(*args):
        return None

    sys.modules["open_webui.utils.tether"].hub = types.SimpleNamespace(presence=noop, start=noop)  # no presences
    with pytest.raises(RuntimeError, match="no presences"):
        hook.install_tether_block_hook(make_main())
