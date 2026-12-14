"""The Pyodide section of the code interpreter prompt, as the kdkp image carries it.

The image renders it at build time from the wheels it bundled (image/build/pyodide/generate-pyodide-prompt.py).
Here the same render() runs on the manifest alone, without checking for wheels: the package lists can differ
from a real build where a wheel is missing, the instructions do not.
"""

import importlib.util
from functools import cache
from pathlib import Path

GENERATOR = Path(__file__).resolve().parents[2] / "image" / "build" / "pyodide" / "generate-pyodide-prompt.py"


@cache
def prompt() -> str:
    spec = importlib.util.spec_from_file_location("kdkp_generate_pyodide_prompt", GENERATOR)
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    direct, ondemand = [], []
    for pkg in gen.load_manifest(gen.MANIFEST)["packages"]:
        name = gen.canonicalize(pkg["name"])
        module = (pkg.get("imports") or [name])[0]
        if (pkg.get("tier") == 1 and pkg.get("prompt")) or pkg.get("frontend_autoload"):
            direct.append((name, module))
        elif pkg.get("prompt"):
            ondemand.append((name, module))
    return gen.render(direct, ondemand)
