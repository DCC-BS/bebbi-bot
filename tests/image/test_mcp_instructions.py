"""Tests for the MCP instructions hook (mcp_instructions.py) and the shipped instruction texts."""

import json
import re
import types
from pathlib import Path

import pytest

import mcp_instructions as hook

REPO = Path(__file__).resolve().parents[2]
TEXTS = REPO / "image" / "site-packages" / "dcc_mcp_instructions"


class FakeClient:
    def __init__(self, instructions):
        self.instructions = instructions


def fake_middleware(instructions="Server text: cite every decision as a Markdown link."):
    calls = []

    async def connect_mcp_server(request, server_id, user, extra_params):
        calls.append(server_id)
        if server_id == "missing":
            return None
        return FakeClient(instructions), [{"name": "tool"}]

    module = types.ModuleType("open_webui.utils.middleware")
    module.connect_mcp_server = connect_mcp_server  # ty: ignore[unresolved-attribute]
    return module, calls


@pytest.fixture
def texts_dir(tmp_path, monkeypatch):
    (tmp_path / "opencaselaw.md").write_text("Eigener Text.\n")
    (tmp_path / "grossrat.md").write_text("")  # empty: drop the server's instructions
    monkeypatch.setenv("DCC_MCP_INSTRUCTIONS_DIR", str(tmp_path))
    return tmp_path


async def test_own_text_replaces_the_servers(texts_dir):
    middleware, calls = fake_middleware()
    hook.install_mcp_instructions_hook(middleware)
    client, specs = await middleware.connect_mcp_server(None, "opencaselaw", None, {})
    assert client.instructions == "Eigener Text."
    assert specs == [{"name": "tool"}]
    assert calls == ["opencaselaw"]


async def test_empty_file_drops_and_other_servers_keep_theirs(texts_dir):
    middleware, _ = fake_middleware()
    hook.install_mcp_instructions_hook(middleware)
    dropped, _ = await middleware.connect_mcp_server(None, "grossrat", None, {})
    assert dropped.instructions is None  # the middleware appends nothing for None
    kept, _ = await middleware.connect_mcp_server(None, "data-bs", None, {})
    assert kept.instructions == "Server text: cite every decision as a Markdown link."
    by_keyword, _ = await middleware.connect_mcp_server(None, server_id="opencaselaw", user=None, extra_params={})
    assert by_keyword.instructions == "Eigener Text."
    assert await middleware.connect_mcp_server(None, "missing", None, {}) is None


def test_without_texts_or_target_nothing_changes(tmp_path, monkeypatch):
    monkeypatch.setenv("DCC_MCP_INSTRUCTIONS_DIR", str(tmp_path / "none"))
    middleware, _ = fake_middleware()
    before = middleware.connect_mcp_server
    hook.install_mcp_instructions_hook(middleware)
    assert middleware.connect_mcp_server is before

    (tmp_path / "x.md").write_text("t")
    monkeypatch.setenv("DCC_MCP_INSTRUCTIONS_DIR", str(tmp_path))
    renamed = types.ModuleType("open_webui.utils.middleware")
    hook.install_mcp_instructions_hook(renamed)  # logs an ERROR, no exception
    assert not hasattr(renamed, "connect_mcp_server")


# --- the shipped texts ------------------------------------------------------------------------------------------------


def opencaselaw_filter() -> list[str]:
    connection = json.loads((REPO / "seeder/content/tool-servers/opencaselaw.json").read_text())
    return connection["config"]["function_name_filter_list"].split(",")


def test_opencaselaw_text_routes_exactly_the_offered_tools():
    """Every offered tool has a line in the routing, and the text names no tool the filter does not offer, or the
    model looks for it. Tool names start with a verb; parameters such as published_from do not."""
    text = hook.load_instructions(TEXTS)["opencaselaw"]
    offered = set(opencaselaw_filter())
    named = set(re.findall(r"\b(?:get|search|find|list|browse|analyze)_[a-z_]+\b|\bcite\b", text))
    assert named <= offered, sorted(named - offered)
    assert offered <= named, sorted(offered - named)
    for dropped in ("attest_response", "check_claim_support", "draft_mock_decision", "search_debates", "get_business"):
        assert dropped not in offered and dropped not in text
