"""Tests for the extracted-text limit on uploads (image/site-packages/rag_char_limit.py).

The hook is installed on a stand-in for open_webui.retrieval.loaders.main with the same Loader.load as upstream
(v0.13.3): _get_loader, then loader.load(), then a cleanup pass over every page.
"""

import logging
import time
import types
from dataclasses import dataclass, field

import pytest

import rag_char_limit as rcl


@dataclass
class Doc:
    page_content: str
    metadata: dict = field(default_factory=dict)


def make_module(pages):
    calls = {"cleaned": 0}

    class TextLoader:
        def __init__(self, path):
            self.path = path

        def load(self):
            return [Doc(p) for p in pages]

    class Loader:
        def __init__(self, config):
            self.config = config

        def load(self, filename, file_content_type, file_path):
            loader = self._get_loader(filename, file_content_type, file_path)
            docs = loader.load()
            calls["cleaned"] += len(docs)  # upstream runs ftfy here
            return docs

        def _get_loader(self, filename, file_content_type, file_path):
            return TextLoader(file_path)

    return types.SimpleNamespace(Loader=Loader), calls


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("DCC_RAG_MAX_CHARS", raising=False)


def test_text_under_the_limit_passes_unchanged(monkeypatch):
    monkeypatch.setenv("DCC_RAG_MAX_CHARS", "100")
    module, calls = make_module(["a" * 60, "b" * 40])
    rcl.install_rag_char_limit_hook(module)
    docs = module.Loader({}).load("x.txt", "text/plain", "uploads/x")
    assert [len(d.page_content) for d in docs] == [60, 40]
    assert calls["cleaned"] == 2


def test_text_over_the_limit_is_refused_before_cleanup(monkeypatch):
    monkeypatch.setenv("DCC_RAG_MAX_CHARS", "100")
    module, calls = make_module(["a" * 60, "b" * 41])
    rcl.install_rag_char_limit_hook(module)
    with pytest.raises(rcl.TextTooLongError, match="Datei aufteilen"):
        module.Loader({}).load("x.log", "application/octet-stream", "uploads/x")
    assert calls["cleaned"] == 0


def test_message_in_millions_with_decimal_comma():
    assert rcl.message(48_312_000, 5_000_000) == (
        "Die Datei enthält 48,3 Mio. Zeichen Text, verarbeitet werden höchstens 5 Mio. "
        "Bitte die Datei aufteilen oder nur die benötigten Teile hochladen."
    )
    assert isinstance(rcl.TextTooLongError("x"), ValueError)  # Open WebUI stores str(e) as the file's error


def test_default_and_configured_limit(monkeypatch):
    assert rcl.configured_max_chars() == 5_000_000
    monkeypatch.setenv("DCC_RAG_MAX_CHARS", "2'000'000")
    assert rcl.configured_max_chars() == 2_000_000
    monkeypatch.setenv("DCC_RAG_MAX_CHARS", "viel")
    assert rcl.configured_max_chars() == 5_000_000
    monkeypatch.setenv("DCC_RAG_MAX_CHARS", "-5")
    assert rcl.configured_max_chars() == 0


def test_zero_turns_the_check_off(monkeypatch):
    monkeypatch.setenv("DCC_RAG_MAX_CHARS", "0")
    module, _ = make_module(["a" * 10_000])
    original = module.Loader._get_loader
    rcl.install_rag_char_limit_hook(module)
    assert module.Loader._get_loader is original


def test_missing_get_loader_logs_an_error(caplog):
    with caplog.at_level(logging.ERROR, logger="rag_char_limit"):
        rcl.install_rag_char_limit_hook(types.SimpleNamespace(Loader=type("Loader", (), {})))
    assert "not limited" in caplog.text


def test_pages_without_text_count_as_empty():
    assert rcl.check([Doc(""), types.SimpleNamespace(page_content=None)], 1) is not None
    assert rcl.check([], 1) == []


@pytest.mark.slow
def test_counting_is_linear_and_cheap():
    """One pass over the pages, no copies: 50 million characters in 5,000 pages are counted in milliseconds."""
    page = "x" * 10_000
    docs = [Doc(page) for _ in range(5_000)]
    start = time.perf_counter()
    with pytest.raises(rcl.TextTooLongError):
        rcl.check(docs, 5_000_000)
    assert time.perf_counter() - start < 0.5
