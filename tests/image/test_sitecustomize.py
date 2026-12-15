"""Tests for the hook table in sitecustomize: which installers register for which module, under which flags.

Each case imports sitecustomize in a fresh interpreter: importing it here would install hooks into the stub
``open_webui`` modules other tests put into sys.modules.
"""

import json
import subprocess
import sys
from pathlib import Path

SITE_PACKAGES = Path(__file__).resolve().parents[2] / "image" / "site-packages"

SCRIPT = f"""
import json, sys
sys.path.insert(0, {str(SITE_PACKAGES)!r})
import post_import_hooks, sitecustomize
print(json.dumps({{
    "registered": {{m: [c.__name__ for c in cs] for m, cs in post_import_hooks._callbacks.items()}},
    "hooks": [h._asdict() for h in sitecustomize.HOOKS],
}}))
"""


def _load(**env: str) -> dict:
    proc = subprocess.run(
        [sys.executable, "-S", "-c", SCRIPT],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": "/usr/bin:/bin", **env},
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_defaults_register_the_hooks_that_are_on_by_default():
    assert _load()["registered"] == {
        "open_webui.utils.logger": ["_install_log_redaction"],
        "open_webui.config": ["_install_pyodide_prompt"],
        "open_webui.retrieval.loaders.main": ["_install_docling_limits", "_install_rag_char_limit"],
        "open_webui.retrieval.web.firecrawl": ["_install_firecrawl_wait"],
        "open_webui.utils.middleware": [
            "_install_mcp_citations",
            "_install_mcp_instructions",
            "_install_rag_citations",
            "_install_knowledge_reminder",
        ],
        "open_webui.utils.mcp.client": ["_install_mcp_http_retry"],
        "open_webui.utils.subagents": ["_install_subagent_sources"],
        "open_webui.retrieval.utils": ["_install_tool_candidates"],
        "open_webui.main": ["_install_waf_report", "_install_tether_block", "_install_governance"],
        "open_webui.utils.oauth": ["_install_governance_org_capture"],
    }


def test_flags_switch_hooks_on_and_off():
    registered = _load(
        DCC_ENABLE_ENTRA_TRANSITIVE_GROUP_SYNC="yes",
        DCC_DEEP_RESEARCH_DELIVERY_SECRET="x" * 40,
        DCC_ENABLE_CSP_REPORTS="on",
        DCC_FEEDBACK_GITHUB_TOKEN="x" * 40,
        DCC_ENABLE_RAG_CITATIONS="off",
        DCC_ENABLE_KNOWLEDGE_TOOL_CANDIDATES="0",
        DCC_ENABLE_KNOWLEDGE_REMINDER="0",
        DCC_ENABLE_LOG_REDACTION="false",
        DCC_ENABLE_FIRECRAWL_WAIT="false",
        BEBBI_BOT_ENABLE_GOVERNANCE="False",
    )["registered"]
    assert "open_webui.utils.logger" not in registered
    assert registered["open_webui.utils.oauth"] == ["_install_entra_group_sync"]
    assert registered["open_webui.main"] == [
        "_install_dr_delivery",
        "_install_csp_report",
        "_install_user_feedback",
        "_install_waf_report",
        "_install_tether_block",
        "_install_migrate_governance_schema",
    ]
    assert registered["open_webui.utils.middleware"] == ["_install_mcp_citations", "_install_mcp_instructions"]
    assert "open_webui.utils.subagents" not in registered
    assert "open_webui.retrieval.utils" not in registered
    assert "open_webui.retrieval.web.firecrawl" not in registered


def test_pii_tool_approval_is_off_by_default_and_switched_on_by_its_flag():
    assert "_install_pii_tool_approval" not in _load()["registered"]["open_webui.utils.middleware"]
    registered = _load(DCC_ENABLE_PII_TOOL_APPROVAL="on")["registered"]
    assert "_install_pii_tool_approval" in registered["open_webui.utils.middleware"]


def test_hooks_that_wrap_another_hook_come_after_it():
    hooks = _load()["hooks"]
    order = [h["name"] for h in hooks]
    assert len(set(order)) == len(order)
    for i, hook in enumerate(hooks):
        for earlier in hook["after"]:
            assert earlier in order[:i], f"{hook['name']} must come after {earlier}"
            assert hooks[order.index(earlier)]["module"] == hook["module"]
