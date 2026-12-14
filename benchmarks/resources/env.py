"""Where the code under test lives, and how to load it.

KDKP_ROOT (default: this checkout) is the repository whose tools and kdkp_office are measured, so a branch
worktree can be measured with this harness. Inside the Open WebUI image the hooks and kdkp_office come from
site-packages, as in production, unless KDKP_ROOT points elsewhere.
"""

import importlib
import importlib.util
import os
import sys
import types
from pathlib import Path

HARNESS_ROOT = Path(__file__).resolve().parents[2]
ROOT = Path(os.environ.get("KDKP_ROOT") or HARNESS_ROOT).resolve()


def prepare_path() -> None:
    """Target repository first, so its kdkp_office and hooks win over anything installed."""
    site_packages = str(ROOT / "image" / "site-packages")
    for entry in (str(HARNESS_ROOT), str(ROOT), site_packages):
        if entry in sys.path:
            sys.path.remove(entry)
        sys.path.insert(0, entry)
    if str(ROOT) != str(HARNESS_ROOT):
        sys.path.insert(0, str(ROOT))
    sys.path.insert(0, site_packages)


def _pydantic_stand_in() -> None:
    """Open WebUI provides pydantic at runtime; a plain checkout may not. Valves only need to hold attributes."""
    try:
        import pydantic  # noqa: F401
    except ImportError:
        from tests import tool_loader  # installs the stand-in as a side effect  # noqa: F401


def load_tool(name: str):
    prepare_path()
    _pydantic_stand_in()
    install_open_webui_stubs()
    path = ROOT / "seeder" / "content" / "tools" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"kdkp_tool_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_function(name: str):
    prepare_path()
    _pydantic_stand_in()
    path = ROOT / "seeder" / "content" / "functions" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"kdkp_function_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _package(name: str) -> types.ModuleType:
    module = sys.modules.get(name)
    if module is None:
        module = types.ModuleType(name)
        module.__path__ = []
        sys.modules[name] = module
    return module


def install_open_webui_stubs() -> None:
    """The few Open WebUI names the tools import at module level (the rest is imported lazily and patched).

    Importing the real open_webui needs its configuration, a database and about 1 GB; none of it is the
    code under test. Stubbed modules are marked, so nothing mistakes them for the real thing.
    """
    if getattr(sys.modules.get("open_webui"), "_kdkp_stub", False) or "open_webui.tools.builtin" in sys.modules:
        return
    for name in ("open_webui", "open_webui.tools", "open_webui.retrieval", "open_webui.models", "open_webui.utils"):
        _package(name)
    sys.modules["open_webui"]._kdkp_stub = True

    async def search_web(**_kw):
        return "[]"

    builtin = types.ModuleType("open_webui.tools.builtin")
    builtin.search_web = search_web
    sys.modules["open_webui.tools.builtin"] = builtin

    async def get_content_from_url(_request, _url):
        return "", []

    utils = types.ModuleType("open_webui.retrieval.utils")
    utils.get_content_from_url = get_content_from_url
    sys.modules["open_webui.retrieval.utils"] = utils


def has_libreoffice() -> bool:
    import shutil

    return bool(shutil.which("soffice") or shutil.which("libreoffice"))


def import_module(name: str):
    prepare_path()
    return importlib.import_module(name)
