"""Tests for the post-import hook registry used by sitecustomize.

Each case runs in a fresh interpreter against a fake ``open_webui`` package on disk,
because the registry works on the real import system.
"""

import json
import subprocess
import sys
import textwrap
from pathlib import Path

SITE_PACKAGES = Path(__file__).resolve().parents[2] / "image" / "site-packages"

FAKE_PACKAGE = {
    "open_webui/__init__.py": "",
    "open_webui/config.py": "PROMPT = 'upstream'\n",
    "open_webui/middleware.py": "from open_webui.config import PROMPT\n",
    "open_webui/broken.py": "raise SystemExit('missing secret')\n",
}


def _run(tmp_path: Path, body: str) -> dict:
    for rel, source in FAKE_PACKAGE.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    script = f"import json, sys\nsys.path.insert(0, {str(SITE_PACKAGES)!r})\nfrom post_import_hooks import when_imported\nresult = {{}}\n{textwrap.dedent(body)}\nprint(json.dumps(result))\n"
    proc = subprocess.run(
        [sys.executable, "-S", "-c", script], cwd=tmp_path, capture_output=True, text=True, check=True
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_callback_runs_after_the_module_body_and_before_importers_bind_values(tmp_path):
    result = _run(
        tmp_path,
        """
        def patch(module):
            module.PROMPT = "ours"
        when_imported("open_webui.config", patch)
        import open_webui.middleware
        result["middleware"] = open_webui.middleware.PROMPT
        """,
    )
    assert result == {"middleware": "ours"}


def test_callback_does_not_run_when_the_module_is_never_imported(tmp_path):
    result = _run(
        tmp_path,
        """
        calls = []
        when_imported("open_webui.config", calls.append)
        result["calls"] = len(calls)
        result["imported"] = "open_webui.config" in sys.modules
        """,
    )
    assert result == {"calls": 0, "imported": False}


def test_callback_runs_immediately_for_an_already_imported_module(tmp_path):
    result = _run(
        tmp_path,
        """
        import open_webui.config
        calls = []
        when_imported("open_webui.config", calls.append)
        result["calls"] = len(calls)
        """,
    )
    assert result == {"calls": 1}


def test_callbacks_run_once_in_registration_order(tmp_path):
    result = _run(
        tmp_path,
        """
        calls = []
        when_imported("open_webui.config", lambda m: calls.append("a"))
        when_imported("open_webui.config", lambda m: calls.append("b"))
        import open_webui.config
        import importlib; importlib.import_module("open_webui.config")
        result["calls"] = calls
        """,
    )
    assert result == {"calls": ["a", "b"]}


def test_a_failing_callback_is_logged_and_the_import_still_succeeds(tmp_path):
    result = _run(
        tmp_path,
        """
        def boom(module):
            raise RuntimeError("hook bug")
        when_imported("open_webui.config", boom)
        import open_webui.config
        result["prompt"] = open_webui.config.PROMPT
        """,
    )
    assert result == {"prompt": "upstream"}


def test_errors_from_the_module_itself_propagate(tmp_path):
    result = _run(
        tmp_path,
        """
        calls = []
        when_imported("open_webui.broken", calls.append)
        try:
            import open_webui.broken
        except SystemExit as e:
            result["error"] = str(e)
        result["calls"] = len(calls)
        """,
    )
    assert result == {"error": "missing secret", "calls": 0}


def test_each_hook_logs_installed_or_failed_and_strict_mode_raises(tmp_path):
    body = """
        import logging
        def good(module):
            pass
        def logs_error(module):
            logging.getLogger("some_hook").error("function not found upstream")
        when_imported("open_webui.config", good)
        when_imported("open_webui.config", logs_error)
        try:
            import open_webui.config
            result["imported"] = True
        except Exception as e:
            result["raised"] = type(e).__name__
        """
    for path, source in FAKE_PACKAGE.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(source)
    script = f"import json, sys\nsys.path.insert(0, {str(SITE_PACKAGES)!r})\nfrom post_import_hooks import when_imported\nresult = {{}}\n{textwrap.dedent(body)}\nprint(json.dumps(result))\n"
    loose = subprocess.run([sys.executable, "-S", "-c", script], cwd=tmp_path, capture_output=True, text=True)
    assert json.loads(loose.stdout.strip().splitlines()[-1]) == {"imported": True}
    assert "hook good (open_webui.config) installed" in loose.stderr
    assert "hook logs_error (open_webui.config) FAILED: function not found upstream" in loose.stderr
    strict = subprocess.run(
        [sys.executable, "-S", "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={"DCC_HOOKS_STRICT": "True", "PATH": "/usr/bin:/bin"},
    )
    assert json.loads(strict.stdout.strip().splitlines()[-1]) == {"raised": "HookFailed"}
