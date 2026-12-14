"""Build-time check that Open WebUI's Tether still sits where the tether_block hook blocks it (docs/image.md, "Tether").

    python3 check-tether.py [/app/backend/open_webui]

Fails the image build when upstream moves or adds a Tether entry point, so a new base image cannot ship with Tether open
until someone has read the release and adapted image/site-packages/tether_block.py:

* open_webui/main.py mounts the tether router once, under /api/v1/tether (the prefix the hook refuses);
* routers/tether.py has exactly one route, a WebSocket (/connect), and no HTTP route;
* utils/tether.py defines the Hub with presences, presence and start (the hook replaces them: every Tether model, tool
  server and terminal is found through them);
* the tether router is mounted nowhere else (searched recursively), no other router (also in subpackages) has a tether
  route, and nothing else adds a WebSocket route for it;
* presence state is read only through ``hub.presences`` / ``hub.presence``: outside routers/tether.py and the Hub class,
  code calls only presences, presence, send, open and wait_for_presence on the hub, and Redis keys are scanned only in
  ``Hub.presences``.
"""

import ast
import sys
from pathlib import Path

# Presence state is read only through Hub.presences / Hub.presence (the hook replaces them). Outside the WebSocket
# handler (routers/tether.py, which the middleware refuses) and the Hub class itself, code may call only these methods.
HUB_CALLS = {"presences", "presence", "send", "open", "wait_for_presence"}
HUB_FILES = {"routers/tether.py", "utils/tether.py", "utils/mcp/tether.py"}
REDIS_SCAN_METHODS = {"scan_iter", "scan", "keys"}
WS_MOUNT_METHODS = {"add_websocket_route", "add_api_websocket_route"}


def _parse_file(path: Path, relative: str, problems: list[str]) -> ast.Module | None:
    if not path.is_file():
        problems.append(f"{relative} is gone")
        return None
    try:
        return ast.parse(path.read_text(encoding="utf-8"), filename=relative)
    except SyntaxError as exc:
        problems.append(f"{relative} does not parse: {exc}")
        return None


def _call_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _is_tether_router(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "router"
        and isinstance(node.value, ast.Name)
        and node.value.id == "tether"
    )


def _node_mentions_tether(node: ast.AST) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Name) and "tether" in child.id.lower():
            return True
        if isinstance(child, ast.Attribute) and "tether" in child.attr.lower():
            return True
        if isinstance(child, ast.Constant) and isinstance(child.value, str) and "tether" in child.value.lower():
            return True
    return False


def _string_kwarg(call: ast.Call, name: str) -> str | None:
    for kw in call.keywords:
        if kw.arg == name and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
            return kw.value.value
    return None


def _hub_attrs(node: ast.AST) -> set[str]:
    attrs: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Attribute) and isinstance(child.value, ast.Name) and child.value.id == "hub":
            attrs.add(child.attr)
    return attrs


def _count_redis_scans(node: ast.AST) -> int:
    total = 0
    for child in ast.walk(node):
        if (
            isinstance(child, ast.Call)
            and isinstance(child.func, ast.Attribute)
            and child.func.attr in REDIS_SCAN_METHODS
        ):
            total += 1
    return total


def _imports_tether(tree: ast.Module) -> tuple[bool, bool]:
    """Return (imports_tether_module, imports_connection)."""
    uses_tether = False
    imports_connection = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "open_webui.utils.tether" or alias.name.endswith(".tether"):
                    uses_tether = True
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod == "open_webui.utils.tether" or mod == "tether" or mod.endswith(".tether"):
                uses_tether = True
                if any(alias.name == "Connection" for alias in node.names):
                    imports_connection = True
            elif mod == "open_webui.utils" and any(alias.name == "tether" for alias in node.names):
                uses_tether = True
    return uses_tether, imports_connection


def _is_hub_assignment(stmt: ast.stmt) -> bool:
    if isinstance(stmt, ast.Assign):
        targets = stmt.targets
        value = stmt.value
    elif isinstance(stmt, ast.AnnAssign):
        targets = [stmt.target]
        value = stmt.value
    else:
        return False
    return (
        any(isinstance(t, ast.Name) and t.id == "hub" for t in targets)
        and isinstance(value, ast.Call)
        and isinstance(value.func, ast.Name)
        and value.func.id == "Hub"
    )


def _router_decorators(tree: ast.Module):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                if (
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Attribute)
                    and isinstance(dec.func.value, ast.Name)
                    and dec.func.value.id == "router"
                ):
                    yield dec


def _check_main(tree: ast.Module | None, problems: list[str]) -> None:
    if tree is None:
        return
    mounts: list[str] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and _call_name(node) == "include_router"
            and node.args
            and _is_tether_router(node.args[0])
        ):
            prefix = _string_kwarg(node, "prefix")
            if prefix is not None:
                mounts.append(prefix)
    if mounts != ["/api/v1/tether"]:
        problems.append(
            f"main.py mounts the tether router at {mounts or 'nowhere'}, the hook blocks /api/v1/tether only"
        )


def _check_router(tree: ast.Module | None, problems: list[str]) -> None:
    if tree is None:
        return
    decorators = [dec.func.attr for dec in _router_decorators(tree) if isinstance(dec.func, ast.Attribute)]
    if decorators != ["websocket"]:
        problems.append(f"routers/tether.py has routes {decorators}, the hook expects one WebSocket route")


def _check_hub(tree: ast.Module | None, problems: list[str]) -> None:
    if tree is None:
        return
    hub_cls = next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Hub"), None)
    methods: dict[str, ast.AsyncFunctionDef] = {
        item.name: item
        for item in (hub_cls.body if hub_cls is not None else ())
        if isinstance(item, ast.AsyncFunctionDef) and item.args.args and item.args.args[0].arg == "self"
    }
    for name in ("presences", "presence", "start"):
        if name not in methods:
            problems.append(f"utils/tether.py: Hub.{name} is gone, the hook cannot silence the hub")

    if not any(_is_hub_assignment(stmt) for stmt in tree.body):
        problems.append("utils/tether.py: no module-level hub = Hub()")

    outside_attrs: set[str] = set()
    for stmt in tree.body:
        if stmt is not hub_cls:
            outside_attrs |= _hub_attrs(stmt)
    for attr in sorted(outside_attrs - HUB_CALLS):
        problems.append(f"utils/tether.py uses hub.{attr} outside the Hub class")

    total_scans = _count_redis_scans(tree)
    presences_scans = _count_redis_scans(methods["presences"]) if "presences" in methods else 0
    if total_scans != presences_scans:
        problems.append("utils/tether.py scans or lists Redis keys outside Hub.presences")


def _has_tether_call(tree: ast.Module, names: set[str]) -> bool:
    return any(
        isinstance(node, ast.Call) and _call_name(node) in names and _node_mentions_tether(node)
        for node in ast.walk(tree)
    )


def _check_other_file(tree: ast.Module, relative: str, problems: list[str]) -> None:
    if relative != "main.py" and _has_tether_call(tree, {"include_router"}):
        problems.append(f"{relative} mounts a tether router")
    if relative != "routers/tether.py" and _has_tether_call(tree, WS_MOUNT_METHODS):
        problems.append(f"{relative} adds a tether WebSocket route")
    if (
        relative.startswith("routers/")
        and relative != "routers/tether.py"
        and any(_node_mentions_tether(dec) for dec in _router_decorators(tree))
    ):
        problems.append(f"{relative} has a tether route of its own")
    if relative == "routers/tether.py":
        return
    uses_tether, imports_connection = _imports_tether(tree)
    if not uses_tether:
        return
    if relative not in HUB_FILES and imports_connection:
        problems.append(f"{relative} imports Connection from the tether module")
    for attr in sorted(_hub_attrs(tree) - HUB_CALLS):
        problems.append(f"{relative} uses hub.{attr}: presence state must be read through hub.presences/presence")


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else "/app/backend/open_webui")
    problems: list[str] = []

    _check_main(_parse_file(root / "main.py", "main.py", problems), problems)
    _check_router(_parse_file(root / "routers/tether.py", "routers/tether.py", problems), problems)
    _check_hub(_parse_file(root / "utils/tether.py", "utils/tether.py", problems), problems)

    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        tree = _parse_file(path, relative, problems)
        if tree is not None:
            _check_other_file(tree, relative, problems)

    if problems:
        print(
            "Tether moved: adapt image/site-packages/tether_block.py and this check first (docs/image.md, Tether)",
            file=sys.stderr,
        )
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    print("Tether: one WebSocket route under /api/v1/tether, hub with presences/presence/start")
    return 0


if __name__ == "__main__":
    sys.exit(main())
