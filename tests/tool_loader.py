"""Load an Open WebUI tool or function from seeder/content for unit tests."""

import importlib.util
import sys
import types
from pathlib import Path

CONTENT_DIR = Path(__file__).resolve().parent.parent / "seeder" / "content"
TOOLS_DIR = CONTENT_DIR / "tools"
FUNCTIONS_DIR = CONTENT_DIR / "functions"


def _load(directory: Path, name: str, stubs: dict[str, dict[str, object]] | None = None):
    saved: dict[str, types.ModuleType | None] = {}
    try:
        for mod_name, attrs in (stubs or {}).items():
            parts = mod_name.split(".")
            for i in range(1, len(parts)):
                parent = ".".join(parts[:i])
                if parent not in sys.modules:
                    saved.setdefault(parent, None)
                    sys.modules[parent] = types.ModuleType(parent)
            saved.setdefault(mod_name, sys.modules.get(mod_name))
            mod = types.ModuleType(mod_name)
            for key, value in attrs.items():
                setattr(mod, key, value)
            sys.modules[mod_name] = mod

        spec = importlib.util.spec_from_file_location(name, directory / f"{name}.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        for mod_name, previous in saved.items():
            if previous is None:
                sys.modules.pop(mod_name, None)
            else:
                sys.modules[mod_name] = previous


def load_tool(name: str, *, stubs: dict[str, dict[str, object]] | None = None):
    return _load(TOOLS_DIR, name, stubs)


def load_function(name: str, *, stubs: dict[str, dict[str, object]] | None = None):
    return _load(FUNCTIONS_DIR, name, stubs)
