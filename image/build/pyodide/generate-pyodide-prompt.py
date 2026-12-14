#!/usr/bin/env python3
"""Generate the Pyodide section of Open WebUI's code interpreter system prompt.

Upstream CODE_INTERPRETER_PYODIDE_PROMPT in config.py describes stock Pyodide without
listing extra libraries, and states that micropip.install is unavailable. That prevents
the model from calling micropip.install for tier 2 wheels bundled by
bundle-pyodide-packages.py.

This script generates a replacement prompt from pyodide-packages.json (including
packages marked ``frontend_autoload: true``), writing it to site-packages as
kdkp_pyodide_prompt.PROMPT. sitecustomize.py assigns it to open_webui.config at Python
startup before utils/middleware.py imports the configuration constant.

Run during image build after bundle-pyodide-packages.py.
"""

from __future__ import annotations

import json
import sys
import sysconfig
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from _common import MANIFEST, PYODIDE_DIR, canonicalize, die, load_manifest  # noqa: E402

OUT = Path(sysconfig.get_paths()["purelib"]) / "kdkp_pyodide_prompt.py"

# Packages referenced in the prompt example. Build fails if removed from manifest.
EXAMPLE_DIRECT = "openpyxl"
EXAMPLE_ONDEMAND = "fpdf2"

WARNINGS: list[str] = []


def warn(msg: str) -> None:
    WARNINGS.append(msg)
    print(f"WARN  {msg}", file=sys.stderr)


def usable(lock: dict, name: str) -> bool:
    """Return True if package is in the lock and its wheel exists on disk."""
    entry = lock["packages"].get(name)
    if entry is None:
        return False
    return (PYODIDE_DIR / entry["file_name"]).exists()


def render(direct: list[tuple[str, str]], ondemand: list[tuple[str, str]]) -> str:
    def fmt(pairs: list[tuple[str, str]]) -> str:
        return ", ".join(f"`{n}`" if n == mod else f"`{n}` (imports as `{mod}`)" for n, mod in pairs)

    direct_fmt = fmt(direct)
    ondemand_fmt = fmt(ondemand)

    return (
        "\n\n##### Pyodide Environment\n\n"
        "- This Python environment runs via Pyodide in the browser. "
        "`pip install` and `subprocess` are not available, and there is no network access.\n"
        f"- Import these directly, no setup needed: {direct_fmt}.\n"
        f'- These are bundled offline and load on demand. Call `await micropip.install("<name>")` '
        f"once, then import: {ondemand_fmt}.\n"
        "- `micropip.install` resolves only the names on that second list, reading them from a "
        "local bundle rather than the network. For anything else, work with the libraries above.\n\n"
        "Example of both:\n\n"
        "```python\n"
        "import openpyxl\n"
        'wb = openpyxl.load_workbook("/mnt/uploads/budget.xlsx")\n'
        "print(wb.sheetnames)\n\n"
        "import micropip\n"
        'await micropip.install("fpdf2")\n'
        "import fpdf\n"
        "pdf = fpdf.FPDF()\n"
        "pdf.add_page()\n"
        'pdf.set_font("Helvetica", size=12)\n'
        'pdf.cell(text="Hallo Basel")\n'
        'print(len(pdf.output()), "bytes")\n'
        "```\n\n"
        "##### File System\n\n"
        "- User-uploaded files are available at `/mnt/uploads/`. "
        "When the user asks you to work with their files, read from this directory.\n"
        "- Use `import os; os.listdir('/mnt/uploads')` to discover available files.\n"
        "- This file system lives in the user's browser memory only. Files you write there are "
        "not attached to the chat, have no download link, and are lost when the user reloads or "
        "closes the browser tab.\n"
        "- To give the user a file you computed or generated in code (test data, an evaluation, a "
        "chart): save it to `/mnt/uploads/` as .xlsx, .docx, .pptx, .pdf, .csv, .txt, .md, .png or "
        ".jpg, then call `attach_file` with its path. Never copy data from the code output into "
        "`create_xlsx` or another tool: that is slow and error-prone.\n"
        "- For a short document or table whose content you write yourself, use `create_docx`, "
        "`create_xlsx`, `create_pptx` or `create_pdf` (Kanton Basel-Stadt layout).\n"
        "- Only if `attach_file` is not available: tell the user how to download the file: click "
        "the «Tabs» button (split-panel icon) at the top right of the chat, open «Dateien», select "
        "the file and click the download icon, and that the file disappears when the page is "
        "reloaded. Never claim a file is attached or linked unless a tool attached it."
    )


def main() -> None:
    lock_path = PYODIDE_DIR / "pyodide-lock.json"
    if not lock_path.exists():
        die(f"{lock_path} not found. Run bundle-pyodide-packages.py first.")
    lock = json.loads(lock_path.read_text())
    manifest = load_manifest(MANIFEST)

    advertised: list[tuple[int, str, str]] = []
    autoload_entries: list[tuple[str, str]] = []
    for pkg in manifest["packages"]:
        name = canonicalize(pkg["name"])
        module = (pkg.get("imports") or [name])[0]
        if pkg.get("prompt"):
            if not usable(lock, name):
                die(f"{name} is marked prompt:true but has no wheel in {PYODIDE_DIR}")
            advertised.append((pkg["tier"], name, module))
        if pkg.get("frontend_autoload"):
            autoload_entries.append((name, module))

    direct: list[tuple[str, str]] = [(n, m) for tier, n, m in advertised if tier == 1]

    autoloaded = set()
    for name, module in autoload_entries:
        if not usable(lock, name):
            warn(f"{name} is in frontend auto-install list but has no wheel. Skipping.")
            continue
        autoloaded.add(name)
        if name not in [n for n, _ in direct]:
            direct.append((name, module))

    ondemand: list[tuple[str, str]] = []
    for tier, name, module in advertised:
        if tier == 1:
            continue
        if name in autoloaded:
            # Frontend auto-installs this import; advertise as direct import.
            print(f"NOTE  {name} is tier 2 but frontend-autoloaded; advertised as direct import")
            continue
        ondemand.append((name, module))

    for want, where in ((EXAMPLE_DIRECT, direct), (EXAMPLE_ONDEMAND, ondemand)):
        if canonicalize(want) not in [n for n, _ in where]:
            die(f"example references {want}, which is not advertised")

    prompt = render(direct, ondemand)
    OUT.write_text(
        f'"""Generated by image/build/pyodide/generate-pyodide-prompt.py at image build time."""\n\nPROMPT = {prompt!r}\n'
    )

    print(f"OK  wrote {OUT}")
    print(f"OK  direct   = {[n for n, _ in direct]}")
    print(f"OK  ondemand = {[n for n, _ in ondemand]}")
    if WARNINGS:
        print(f"\n{len(WARNINGS)} warning(s):")
        for w in WARNINGS:
            print(f"  - {w}")


if __name__ == "__main__":
    main()
