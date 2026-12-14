#!/usr/bin/env python3
"""Bake extra Python wheels into Open WebUI's browser Pyodide runtime.

The browser runtime executes Python in the user's browser with Pyodide. The backend
Python environment and Dockerfile pip install steps do not affect it. Available imports
are determined by static files under /app/build/pyodide/ served at /pyodide/:

  * wheel files, and
  * pyodide-lock.json.

Upstream scripts/prepare-pyodide.js attempts to bake openpyxl in, but packageCacheDir
only captures wheels downloaded by pyodide.loadPackage(), not micropip.install().
Then copyPyodide() overwrites the lock with the original version. The upstream image
ships 358 lock entries and 46 wheel files. Because browser execution lacks CDN
fallbacks (load-package.ts restricts CDN fallback to Node environments), missing
wheel files produce 404 errors.

The slim image goes further: it ships no wheels at all and rewrites every lock
``file_name`` to an absolute jsdelivr URL, so the browser fetches packages from the
CDN at runtime. For every package in the manifest's dependency closure this script
downloads the wheel, verifies it against the lock sha256, and points ``file_name``
back at the local copy. The manifest lists upstream's own bundled set
(scripts/prepare-pyodide.js) too, so the slim image serves the same wheels locally as
the standard one. Lock entries outside the closure keep their CDN URL.

This script adds missing wheel files and updates the lock file. It does not modify
Open WebUI source code or rebuild the frontend.

Run as root before the chown layer.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import sys
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from _common import MANIFEST, PYODIDE_DIR, canonicalize, die, load_manifest  # noqa: E402

USER_AGENT = "kdkp-open-web-ui-pyodide-overlay/1"
RETRYABLE_HTTP_STATUS = frozenset({429, 500, 502, 503, 504})
FETCH_ATTEMPTS = 5
FETCH_BACKOFF_SECONDS = 2.0

WARNINGS: list[str] = []


def warn(msg: str) -> None:
    WARNINGS.append(msg)
    print(f"WARNING: {msg}", file=sys.stderr)


def fetch(url: str, *, attempts: int = FETCH_ATTEMPTS, backoff: float = FETCH_BACKOFF_SECONDS) -> bytes:
    """Fetch url bytes, retrying on transient HTTP and network errors."""
    # urllib respects HTTP(S)_PROXY and NO_PROXY environment variables.
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRYABLE_HTTP_STATUS or attempt == attempts:
                raise
            reason = f"HTTP {exc.code}"
        except (urllib.error.URLError, TimeoutError, http.client.HTTPException) as exc:
            if attempt == attempts:
                raise
            reason = repr(exc)
        delay = backoff * (2 ** (attempt - 1))
        print(
            f"  retry {attempt}/{attempts - 1} in {delay:.0f}s after {reason} for {url}",
            file=sys.stderr,
            flush=True,
        )
        time.sleep(delay)
    raise AssertionError("unreachable")


def fetch_verified(url: str, expected_sha256: str, dest: Path, label: str) -> None:
    """Download url to dest and verify its sha256 checksum against expected_sha256.

    Pyodide enforces lock hashes at runtime as Subresource Integrity checks.
    Mismatches fail the build here instead of breaking in the browser.
    """
    print(f"  fetch {label}\n        <- {url}")
    data = fetch(url)
    got = hashlib.sha256(data).hexdigest()
    if got != expected_sha256:
        die(
            f"sha256 mismatch for {label}\n"
            f"       url:      {url}\n"
            f"       expected: {expected_sha256}\n"
            f"       got:      {got}"
        )
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(dest)
    dest.chmod(0o644)
    print(f"        -> {dest.name} ({len(data) / 1024:.0f} KiB, sha256 ok)")


def is_remote(file_name: str) -> bool:
    return file_name.startswith(("https://", "http://"))


def ensure_lock_file_present(lock: dict, name: str, cdn_base: str, reason: str) -> bool:
    """Download wheel file for an existing lock entry if missing from disk.

    A remote ``file_name`` (slim image) is downloaded from that URL and the entry is
    rewritten to the local file name. Returns True if the file was downloaded.
    """
    entry = lock["packages"][name]
    if is_remote(entry["file_name"]):
        url = entry["file_name"]
        entry["file_name"] = url.rsplit("/", 1)[-1]
    else:
        url = cdn_base.rstrip("/") + "/" + entry["file_name"]
    dest = PYODIDE_DIR / entry["file_name"]
    if dest.exists():
        got = hashlib.sha256(dest.read_bytes()).hexdigest()
        if got != entry["sha256"]:
            die(
                f"existing wheel {entry['file_name']} does not match the lock sha256 "
                f"(expected {entry['sha256']}, got {got})"
            )
        return False
    fetch_verified(
        url,
        entry["sha256"],
        dest,
        f"{name}=={entry['version']} [in lock, missing file: {reason}]",
    )
    return True


def main() -> None:
    manifest = load_manifest(MANIFEST)
    cdn_base = manifest["cdn_base"]
    packages = manifest["packages"]

    lock_path = PYODIDE_DIR / "pyodide-lock.json"

    # Verify Pyodide directory and lock structure.
    if not PYODIDE_DIR.is_dir():
        die(f"{PYODIDE_DIR} does not exist. Upstream may have changed asset paths.")
    if not lock_path.is_file():
        die(f"{lock_path} does not exist")
    try:
        lock = json.loads(lock_path.read_text())
    except json.JSONDecodeError as exc:
        die(f"{lock_path} does not parse: {exc}")

    if "packages" not in lock or "info" not in lock:
        die("pyodide-lock.json missing 'packages' or 'info' keys")

    # Open WebUI initializes Pyodide with loadPyodide({ packages: ['micropip'] }).
    # Pyodide resolves dependencies recursively, so adding packages to micropip.depends
    # preloads them during boot.
    if "micropip" not in lock["packages"]:
        die("packages.micropip missing from pyodide-lock.json. Check frontend loadPyodide options.")

    info = lock["info"]
    expect = manifest["expect"]
    if not str(info.get("python", "")).startswith(expect["python_prefix"]):
        warn(
            f"info.python is {info.get('python')!r}, expected {expect['python_prefix']}.x. "
            f"Pure Python wheels remain valid; re-check the manifest."
        )
    if info.get("abi_version") != expect["abi_version"]:
        warn(
            f"info.abi_version is {info.get('abi_version')!r}, expected {expect['abi_version']!r}. "
            f"Update cdn_base and pyodide_version in manifest for compiled wheels."
        )

    print(
        f"pyodide-lock.json: {len(lock['packages'])} entries, "
        f"python={info.get('python')}, abi={info.get('abi_version')}"
    )

    # 1. Place wheels.
    print("\n== placing wheels ==")
    tier1: list[str] = []
    roots: list[str] = []
    downloads = 0

    manifest_names = set()
    for pkg in packages:
        name = pkg["name"]
        if canonicalize(name) != name:
            die(
                f"manifest package name {name!r} is not PEP 503 canonical. Use "
                f"{canonicalize(name)!r}. Pyodide cannot reach a non-canonical lock key."
            )
        manifest_names.add(name)
    for pkg in packages:
        name = pkg["name"]
        roots.append(name)
        if pkg["tier"] == 1:
            tier1.append(name)

        if pkg["source"] == "lock":
            # Case A: package exists in upstream lock; download wheel file if missing.
            if name not in lock["packages"]:
                die(
                    f"{name} is declared source='lock' but is not in pyodide-lock.json. "
                    f"Pin it as source='pypi' with url and sha256, or remove from manifest."
                )
            have = lock["packages"][name]["version"]
            if have != pkg["version"]:
                warn(
                    f"{name}: manifest specifies {pkg['version']}, lock ships {have}. "
                    f"Using lock version enforced by browser SRI hash."
                )
            downloads += ensure_lock_file_present(lock, name, cdn_base, "manifest root")
            continue

        # Case B: package missing from lock; download wheel and synthesize lock entry.
        dest = PYODIDE_DIR / pkg["file_name"]
        if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == pkg["sha256"]:
            print(f"  keep  {name}=={pkg['version']} (already present, sha256 ok)")
        else:
            fetch_verified(pkg["url"], pkg["sha256"], dest, f"{name}=={pkg['version']}")
            downloads += 1

        for dep in pkg["depends"]:
            if canonicalize(dep) != dep:
                die(f"{name} depends on {dep!r}, which is not canonical. Use {canonicalize(dep)!r}")
            if dep not in lock["packages"] and dep not in manifest_names:
                die(
                    f"{name} depends on {dep!r}, which is missing from both pyodide-lock.json "
                    f"and manifest. Check exact lock keys (e.g. 'typing-extensions', 'pillow')."
                )

        lock["packages"][name] = {
            "name": name,
            "version": pkg["version"],
            "file_name": pkg["file_name"],
            "install_dir": "site",
            "package_type": "package",
            "sha256": pkg["sha256"],
            "imports": pkg["imports"],
            "depends": pkg["depends"],
            "unvendored_tests": False,
        }

    # Drop non-canonical aliases of managed packages left by previous runs.
    for key in [k for k in list(lock["packages"]) if canonicalize(k) != k and canonicalize(k) in manifest_names]:
        print(f"  drop  stale non-canonical lock key {key!r}")
        del lock["packages"][key]

    # 2. Resolve dependency closure.
    # Pyodide resolves dependencies recursively. Ensure all reachable wheels exist locally.
    print("\n== resolving dependency closure ==")
    seen: set[str] = set()
    queue = deque(roots)
    while queue:
        # load-package.ts canonicalizes a dependency name before the lock lookup, so
        # upstream's own non-canonical depends (pydantic -> 'pydantic_core') resolve.
        # What must exist is the canonical lock key.
        name = canonicalize(queue.popleft())
        if name in seen:
            continue
        seen.add(name)
        entry = lock["packages"].get(name)
        if entry is None:
            die(f"dependency {name!r} has no pyodide-lock.json entry (load-package.ts looks up canonical keys)")
        if is_remote(entry["file_name"]) or not (PYODIDE_DIR / entry["file_name"]).exists():
            downloads += ensure_lock_file_present(lock, name, cdn_base, "dependency closure")
        queue.extend(entry["depends"])

    print(f"  closure = {len(seen)} packages, all wheel files present")

    # 3. Preload tier 1 packages via micropip.depends.
    depends = lock["packages"]["micropip"]["depends"]
    for name in tier1:
        if name not in depends:
            depends.append(name)
    lock["packages"]["micropip"]["depends"] = depends

    # 4. Write sorted lock file for consistent diffs.
    lock["packages"] = dict(sorted(lock["packages"].items()))
    lock_path.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n")
    lock_path.chmod(0o644)

    # 5. Verify post-conditions.
    verify = json.loads(lock_path.read_text())
    missing_entry = [n for n in seen if n not in verify["packages"]]
    missing_file = [
        n
        for n in seen
        if is_remote(verify["packages"][n]["file_name"])
        or not (PYODIDE_DIR / verify["packages"][n]["file_name"]).exists()
    ]
    not_preloaded = [n for n in tier1 if n not in verify["packages"]["micropip"]["depends"]]
    if missing_entry:
        die(f"lock entries missing after write: {missing_entry}")
    if missing_file:
        die(f"wheel files missing after write: {missing_file}")
    if not_preloaded:
        die(f"tier-1 packages not in micropip.depends: {not_preloaded}")

    total = sum((PYODIDE_DIR / verify["packages"][n]["file_name"]).stat().st_size for n in seen)
    print(f"\nOK  {downloads} downloaded, {len(seen)} packages in closure, {total / 1024 / 1024:.1f} MiB of wheels")
    print(f"OK  preload = {verify['packages']['micropip']['depends']}")
    if WARNINGS:
        print(f"\n{len(WARNINGS)} warning(s) encountered. Check manifest against upstream.")


if __name__ == "__main__":
    main()
