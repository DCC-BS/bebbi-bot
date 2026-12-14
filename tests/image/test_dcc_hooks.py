"""Tests for dcc_hooks: the on/off parser every hook flag uses, and reading a wrapped call's arguments."""

import subprocess
import sys
import types
from pathlib import Path

import pytest

import dcc_hooks
import rag_citations as rc

SITE_PACKAGES = Path(__file__).resolve().parents[2] / "image" / "site-packages"


@pytest.mark.parametrize("value", ["true", "True", "1", "yes", "ON", " on "])
def test_on_values(monkeypatch, value):
    monkeypatch.setenv("DCC_X", value)
    assert dcc_hooks.switch("DCC_X", False) is True


@pytest.mark.parametrize("value", ["false", "False", "0", "no", "off", "OFF"])
def test_off_values(monkeypatch, value):
    monkeypatch.setenv("DCC_X", value)
    assert dcc_hooks.switch("DCC_X", True) is False


@pytest.mark.parametrize("value", [None, "", "maybe"])
def test_unset_empty_or_unknown_gives_the_default(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("DCC_X", raising=False)
    else:
        monkeypatch.setenv("DCC_X", value)
    assert dcc_hooks.switch("DCC_X", True) is True
    assert dcc_hooks.switch("DCC_X", False) is False


def test_knowledge_prefetch_off_means_off(monkeypatch):
    async def process_chat_payload(request, form_data, user, metadata, model):
        return form_data

    def middleware():
        module = types.ModuleType("open_webui.utils.middleware")
        module.CITATION_TOOL_NAMES = ("query_knowledge_files",)  # ty: ignore[unresolved-attribute]
        module.get_citation_source_from_tool_result = lambda *a, **k: []  # ty: ignore[unresolved-attribute]
        module.get_source_context = lambda *a, **k: ""  # ty: ignore[unresolved-attribute]
        module.chat_completion_files_handler = process_chat_payload  # ty: ignore[unresolved-attribute]
        module.execute_tool_call = process_chat_payload  # ty: ignore[unresolved-attribute]
        module.process_chat_payload = process_chat_payload  # ty: ignore[unresolved-attribute]
        module.Chats = types.SimpleNamespace()  # ty: ignore[unresolved-attribute]
        module.is_saved_chat_id = lambda chat_id: True  # ty: ignore[unresolved-attribute]
        module.get_citation_ids = lambda source, source_ids: []  # ty: ignore[unresolved-attribute]
        return module

    monkeypatch.setenv("DCC_ENABLE_KNOWLEDGE_PREFETCH", "off")
    off = middleware()
    rc.install_rag_citations_hook(off)
    assert off.process_chat_payload.__wrapped__ is process_chat_payload  # only the background-sources wrapper
    monkeypatch.setenv("DCC_ENABLE_KNOWLEDGE_PREFETCH", "on")
    on = middleware()
    rc.install_rag_citations_hook(on)
    assert on.process_chat_payload.__wrapped__.__wrapped__ is process_chat_payload


def test_arguments_of_follows_wrappers_and_gives_nothing_for_a_call_that_does_not_fit():
    def upstream(tool_name, tool_params, tool_result, tool_id=""):
        return None

    def wrapper(*args, **kwargs):
        return upstream(*args, **kwargs)

    wrapper.__wrapped__ = upstream  # ty: ignore[unresolved-attribute]
    bind = dcc_hooks.arguments_of(wrapper)
    assert bind(("t", {}), {"tool_result": "r"}) == {"tool_name": "t", "tool_params": {}, "tool_result": "r"}
    assert bind(("t",), {}) == {}


LOG_SCRIPT = """
import logging, sys, types
sys.path.insert(0, {site!r})
from dcc_hooks import hook_logger
from post_import_hooks import when_imported
if {configured}:
    logging.basicConfig(stream=sys.stdout, format="ROOT %(message)s")  # what Open WebUI sets up (loguru: the same)
log = hook_logger("some_hook", "Some")
log.info("ready")
def install(module):
    log.error("upstream changed")
sys.modules["fake_target"] = types.ModuleType("fake_target")
when_imported("fake_target", install)
"""


def _log_run(configured: bool) -> subprocess.CompletedProcess:
    script = LOG_SCRIPT.format(site=str(SITE_PACKAGES), configured=configured)
    return subprocess.run(
        [sys.executable, "-S", "-c", script], capture_output=True, text=True, env={"PATH": "/usr/bin"}
    )


def test_hook_lines_are_printed_once_before_and_after_open_webui_configures_logging():
    before = _log_run(configured=False)
    assert before.stdout == ""
    assert [line.split("] ", 1)[1] for line in before.stderr.splitlines()] == [
        "[INFO] [Some] ready",
        "[ERROR] [Some] upstream changed",
        "[ERROR] [PostImport] hook install (fake_target) FAILED: [Some] upstream changed",
    ]

    after = _log_run(configured=True)
    assert after.stderr == ""
    assert after.stdout.splitlines() == [
        "ROOT [Some] ready",
        "ROOT [Some] upstream changed",
        "ROOT [PostImport] hook install (fake_target) FAILED: [Some] upstream changed",
    ]
