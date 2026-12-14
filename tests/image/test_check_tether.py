"""image/build/check-tether.py: the build check that Tether still sits where the tether_block hook blocks it."""

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "image" / "build" / "check-tether.py"

MAIN = "from open_webui.routers import tether\napp.include_router(tether.router, prefix='/api/v1/tether', tags=['tether'])\n"
ROUTER = "router = APIRouter()\n\n\n@router.websocket('/connect')\nasync def connect(ws):\n    pass\n"
HUB = (
    "class Hub:\n    async def start(self):\n        pass\n\n    async def presence(self, user_id, connection_id):\n"
    "        pass\n\n    async def presences(self, user_id):\n        pass\n\n\nhub = Hub()\n"
)


def tree(tmp_path: Path, main=MAIN, router=ROUTER, hub=HUB, extra: dict[str, str] | None = None) -> Path:
    root = tmp_path / "open_webui"
    (root / "routers").mkdir(parents=True)
    (root / "utils").mkdir()
    (root / "main.py").write_text(main)
    (root / "routers" / "tether.py").write_text(router)
    (root / "utils" / "tether.py").write_text(hub)
    for name, text in (extra or {}).items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def run(root: Path):
    return subprocess.run([sys.executable, str(SCRIPT), str(root)], capture_output=True, text=True)


def test_passes_on_the_0_13_4_layout(tmp_path):
    assert run(tree(tmp_path)).returncode == 0


def test_fails_when_the_router_moves_to_another_prefix(tmp_path):
    result = run(tree(tmp_path, main=MAIN.replace("/api/v1/tether", "/api/v1/tether2")))
    assert result.returncode == 1 and "mounts the tether router" in result.stderr


def test_fails_on_a_new_http_route(tmp_path):
    result = run(tree(tmp_path, router=ROUTER + "\n\n@router.get('/devices')\nasync def devices():\n    pass\n"))
    assert result.returncode == 1 and "routers/tether.py has routes" in result.stderr


def test_fails_when_the_hub_loses_a_method(tmp_path):
    result = run(tree(tmp_path, hub=HUB.replace("async def presences", "async def listing")))
    assert result.returncode == 1 and "Hub.presences is gone" in result.stderr


def test_fails_on_a_tether_route_in_another_router(tmp_path):
    result = run(
        tree(tmp_path, extra={"routers/users.py": "@router.get('/tether/devices')\nasync def x():\n    pass\n"})
    )
    assert result.returncode == 1 and "routers/users.py has a tether route" in result.stderr


def test_fails_on_a_second_mount_of_the_router_outside_main(tmp_path):
    extra = {"routers/audio/x.py": "app.include_router(tether.router, prefix='/other')\n"}
    result = run(tree(tmp_path, extra=extra))
    assert result.returncode == 1 and "routers/audio/x.py mounts a tether router" in result.stderr


def test_fails_on_a_tether_route_in_a_subpackage_router(tmp_path):
    extra = {"routers/audio/x.py": "@router.get('/tether/devices')\nasync def x():\n    pass\n"}
    result = run(tree(tmp_path, extra=extra))
    assert result.returncode == 1 and "routers/audio/x.py has a tether route" in result.stderr


def test_fails_on_a_websocket_that_writes_hub_connections(tmp_path):
    extra = {
        "routers/terminals.py": "from open_webui.utils.tether import hub\n\n\n@router.websocket('/t')\n"
        "async def t(ws):\n    hub.connections['x'] = ws\n"
    }
    result = run(tree(tmp_path, extra=extra))
    assert result.returncode == 1 and "routers/terminals.py uses hub.connections" in result.stderr


def test_fails_on_a_reader_that_bypasses_hub_presences(tmp_path):
    reader = "\n\nasync def reader():\n    return [k async for k in hub.redis.scan_iter(match=hub.key('u', '*'))]\n"
    result = run(tree(tmp_path, hub=HUB + reader))
    assert result.returncode == 1 and "utils/tether.py uses hub.redis outside the Hub class" in result.stderr


def test_fails_on_a_hub_method_that_scans_keys_besides_presences(tmp_path):
    scanner = (
        "    async def listing(self, user_id):\n        return [k async for k in self.redis.scan_iter(match='*')]\n\n\n"
    )
    result = run(tree(tmp_path, hub=HUB.replace("\n\nhub = Hub()", "\n" + scanner + "hub = Hub()", 1)))
    assert result.returncode == 1 and "outside Hub.presences" in result.stderr


def test_allows_the_calls_the_real_tree_makes_outside_the_hub(tmp_path):
    extra = {
        "utils/tools.py": "from open_webui.utils.tether import hub\n\nasync def f():\n    return await hub.presences('u')\n"
    }
    assert run(tree(tmp_path, extra=extra)).returncode == 0
