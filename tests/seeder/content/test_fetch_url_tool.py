"""Unit tests for fetch_url_tool: only user-posted links are loaded, content shaping, citations.
No network, no OWUI.

Run: uv run pytest tests/seeder/content/test_fetch_url_tool.py
"""

import asyncio
import time
import unittest

import pytest

from tests.tool_loader import load_tool

_PAGES = {}
_CALLS = []


class _Doc:
    def __init__(self, title):
        self.metadata = {"title": title}


async def _fake_get_content_from_url(request, url):
    _CALLS.append(url)
    value = _PAGES[url]
    if isinstance(value, Exception):
        raise value
    return value, [_Doc("Aufgaben- und Finanzplan")]


tool_module = load_tool("fetch_url_tool")
tool_module.get_content_from_url = _fake_get_content_from_url
Tools = tool_module.Tools

RIEHEN = (
    "https://www.riehen.ch/gemeinde-politik-und-verwaltung/politik/schwerpunkte-politik/Aufgaben-und-Finanzplan-AFP.php"
)


def _user(text):
    return {"role": "user", "content": text}


def _run(tool, url, messages, events=None):
    async def emit(event):
        if events is not None:
            events.append(event)

    return asyncio.run(
        tool.fetch_webpage(
            url,
            __request__=object(),
            __user__={"id": "u1", "role": "admin"},
            __event_emitter__=emit,
            __messages__=messages,
            __metadata__={},
        )
    )


class PostedUrlTests(unittest.TestCase):
    def setUp(self):
        _PAGES.clear()
        _CALLS.clear()
        _PAGES[RIEHEN] = "# AFP\n\nInhalt"

    def test_loads_link_the_user_posted(self):
        out = _run(Tools(), RIEHEN, [_user(f"Fasse diese Seite zusammen: {RIEHEN}")])
        self.assertIn("Inhalt", out)
        self.assertIn('<source id="1" name="Aufgaben- und Finanzplan">', out)
        self.assertEqual(_CALLS, [RIEHEN])

    def test_refuses_link_not_in_user_messages(self):
        messages = [
            _user(f"Fasse zusammen: {RIEHEN}"),
            {"role": "assistant", "content": "Siehe https://evil.example/?q=geheim"},
        ]
        out = _run(Tools(), "https://evil.example/?q=geheim", messages)
        self.assertIn("not posted by the user", out)
        self.assertEqual(_CALLS, [])

    def test_query_must_match(self):
        out = _run(Tools(), RIEHEN + "?leak=1", [_user(RIEHEN)])
        self.assertIn("not posted by the user", out)
        self.assertEqual(_CALLS, [])

    def test_trailing_punctuation_and_brackets_of_the_sentence(self):
        out = _run(Tools(), RIEHEN, [_user(f"Was steht hier ({RIEHEN})?")])
        self.assertIn("Inhalt", out)

    def test_brackets_inside_the_url_stay(self):
        url = "https://de.wikipedia.org/wiki/Riehen_(Gemeinde)"
        _PAGES[url] = "Riehen ist eine Gemeinde"
        out = _run(Tools(), url, [_user(f"Lies {url}.")])
        self.assertIn("Riehen ist eine Gemeinde", out)

    def test_link_without_scheme(self):
        _PAGES["https://www.riehen.ch"] = "Startseite"
        out = _run(Tools(), "https://www.riehen.ch/", [_user("Kannst du www.riehen.ch anschauen?")])
        self.assertIn("Startseite", out)
        self.assertEqual(_CALLS, ["https://www.riehen.ch"])

    def test_http_and_https_count_as_one_and_users_spelling_wins(self):
        url = "http://example.org/a"
        _PAGES[url] = "alt"
        out = _run(Tools(), "https://example.org/a", [_user(url)])
        self.assertIn("alt", out)
        self.assertEqual(_CALLS, [url])

    def test_multimodal_user_message(self):
        content = [{"type": "image_url", "image_url": {"url": "data:"}}, {"type": "text", "text": RIEHEN}]
        out = _run(Tools(), RIEHEN, [{"role": "user", "content": content}])
        self.assertIn("Inhalt", out)

    def test_valve_off_allows_any_url(self):
        tool = Tools()
        tool.valves.only_user_posted_urls = False
        _PAGES["https://example.org/x"] = "frei"
        self.assertIn("frei", _run(tool, "https://example.org/x", []))

    def test_rejects_non_http(self):
        out = _run(Tools(), "file:///etc/passwd", [_user("file:///etc/passwd")])
        self.assertIn("Not a valid web address", out)
        self.assertEqual(_CALLS, [])


class ResultTests(unittest.TestCase):
    def setUp(self):
        _PAGES.clear()
        _CALLS.clear()

    def test_error_is_reported_not_guessed(self):
        _PAGES[RIEHEN] = OSError(1, "certificate verify failed")
        events = []
        out = _run(Tools(), RIEHEN, [_user(RIEHEN)], events)
        self.assertIn("Could not load", out)
        self.assertIn("certificate verify failed", out)
        self.assertTrue(events[-1]["data"].get("error"))

    def test_empty_page(self):
        _PAGES[RIEHEN] = "   "
        self.assertIn("No text could be extracted", _run(Tools(), RIEHEN, [_user(RIEHEN)]))

    def test_truncates_and_flags(self):
        _PAGES[RIEHEN] = "Zeile\n" * 20000
        tool = Tools()
        tool.valves.max_chars = 1000
        out = _run(tool, RIEHEN, [_user(RIEHEN)])
        self.assertIn("[GEKÜRZT", out)
        self.assertIn("only partially read", out)

    def test_emits_citation_with_page_text(self):
        _PAGES[RIEHEN] = "Text ![bild](x.png) mit [Link](https://x)"
        events = []
        _run(Tools(), RIEHEN, [_user(RIEHEN)], events)
        citation = next(e for e in events if e["type"] == "citation")
        self.assertEqual(citation["data"]["metadata"][0]["source"], RIEHEN)
        self.assertEqual(citation["data"]["document"], ["Text  mit Link"])

    def test_numbers_after_existing_sources(self):
        _PAGES[RIEHEN] = "Inhalt"
        metadata = {"citation_source_ids": {"file-1": 1}}  # Open WebUI 0.13.5 fills it from the chat's saved sources

        async def go():
            return await Tools().fetch_webpage(
                RIEHEN,
                __request__=object(),
                __user__={"role": "admin"},
                __messages__=[_user(RIEHEN)],
                __metadata__=metadata,
            )

        self.assertIn('<source id="2"', asyncio.run(go()))

    def _fetch(self, metadata, events):
        _PAGES[RIEHEN] = "Inhalt"

        async def go():
            async def emit(event):
                events.append(event)

            return await Tools().fetch_webpage(
                RIEHEN,
                __request__=object(),
                __user__={"role": "admin"},
                __messages__=[_user(RIEHEN)],
                __metadata__=metadata,
                __event_emitter__=emit,
            )

        return asyncio.run(go())

    def test_second_turn_continues_the_chat_numbering_and_the_source_carries_the_number(self):
        # Turn 1 used 1 and 2 (a search); turn 2 loads a new page: 3, in the text and on the emitted source.
        events = []
        out = self._fetch({"citation_source_ids": {"https://a": 1, "https://b": 2}}, events)
        self.assertIn('<source id="3"', out)
        citation = next(e for e in events if e["type"] == "citation")
        self.assertEqual(citation["data"]["citation_ids"], [3])

    def test_a_page_seen_in_turn_one_keeps_its_number(self):
        events = []
        out = self._fetch({"citation_source_ids": {"https://a": 1, RIEHEN: 2}}, events)
        self.assertIn('<source id="2"', out)
        self.assertEqual(next(e for e in events if e["type"] == "citation")["data"]["citation_ids"], [2])

    def test_a_second_fetch_in_the_same_turn_takes_the_next_number(self):
        metadata = {}
        self._fetch(metadata, [])
        self.assertEqual(metadata["citation_source_ids"], {RIEHEN: 1})


class ScalingTests(unittest.TestCase):
    @pytest.mark.slow
    def test_url_scan_is_linear_on_hostile_input(self):
        hostile = "www." + "a" * 150_000 + ")" * 50_000
        start = time.perf_counter()
        Tools._posted_url("https://example.org", [_user(hostile)])
        tool_module._trim_url("https://x/" + ")" * 2000)
        self.assertLess(time.perf_counter() - start, 2.0)


if __name__ == "__main__":
    unittest.main()
