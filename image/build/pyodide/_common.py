"""Shared constants and helpers for the image-build Pyodide overlay scripts."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

PYODIDE_DIR = Path("/app/build/pyodide")
MANIFEST = Path(__file__).with_name("pyodide-packages.json")

_CANON_RE = re.compile(r"[-_.]+")


def die(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    raise SystemExit(1)


def canonicalize(name: str) -> str:
    """Return PEP 503 canonical package name (lowercase, replacing [-_.]+ with '-').

    load-package.ts canonicalizes the requested package name before looking up
    lockfile_packages verbatim. Non-canonical lock keys like 'et_xmlfile' cannot
    be resolved directly or via dependencies. Keys and dependencies written to the
    lock must be canonical.
    """
    return _CANON_RE.sub("-", name).lower()


def load_manifest(path: Path = MANIFEST) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))
