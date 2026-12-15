"""The WAF report part of loader.js (docs/waf-reports.md), run in Node against a stubbed fetch.

Skipped where Node is not installed; GitHub's runners have it.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_blocked_calls_are_reported_and_the_page_call_is_untouched():
    proc = subprocess.run(
        [
            str(NODE),
            str(Path(__file__).with_name("loader_waf_report.mjs")),
            str(ROOT / "image" / "static" / "loader.js"),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    assert "reporter ok" in proc.stdout and "switch-off ok" in proc.stdout
