"""Unit tests for the web search tool's content shaping and truncation feedback.
No network, no OWUI.

Run: uv run pytest tests/seeder/content/test_web_search_rewrite_tool.py
"""

import asyncio
import json
import unittest

from tests.tool_loader import load_tool

# The tool imports Open WebUI internals at module level. Pass temporary stubs while loading
# so sys.modules stays clean for other test files.
_SEARCH_RESULTS = []
_PAGES = {}


async def _fake_search_web(query, count=None, __request__=None, __user__=None):
    return json.dumps(_SEARCH_RESULTS)


async def _fake_get_content_from_url(request, url):
    return _PAGES[url], []


tool_module = load_tool(
    "web_search_rewrite_tool",
    stubs={
        "open_webui.tools.builtin": {"search_web": _fake_search_web},
        "open_webui.retrieval.utils": {"get_content_from_url": _fake_get_content_from_url},
    },
)
Tools = tool_module.Tools


class CompactTests(unittest.TestCase):
    def test_drops_images_and_link_urls_keeps_link_text(self):
        md = "Intro ![logo](https://x/logo.png) see [the docs](https://x/docs) now."
        self.assertEqual(Tools._compact(md), "Intro  see the docs now.")

    def test_collapses_blank_line_runs(self):
        self.assertEqual(Tools._compact("a  \n\n\n\n  \nb\n"), "a\n\nb")


class TruncateTests(unittest.TestCase):
    def test_short_text_untouched(self):
        self.assertEqual(Tools._truncate("abc", 10), ("abc", False))

    def test_zero_limit_means_no_cap(self):
        self.assertEqual(Tools._truncate("abc" * 100, 0), ("abc" * 100, False))

    def test_cut_text_is_marked_with_counts(self):
        text = "x" * 25000
        out, cut = Tools._truncate(text, 20000)
        self.assertTrue(cut)
        self.assertTrue(out.startswith("x" * 20000))
        self.assertIn("GEKÜRZT", out)
        self.assertIn("20'000 von 25'000 Zeichen", out)

    def test_prefers_line_break_near_limit(self):
        text = "a" * 90 + "\n" + "b" * 50
        out, cut = Tools._truncate(text, 100)
        self.assertTrue(cut)
        self.assertTrue(out.startswith("a" * 90 + "\n\n[GEKÜRZT"))


class SearchFeedbackTests(unittest.TestCase):
    def setUp(self):
        _SEARCH_RESULTS[:] = [
            {"title": "Big", "link": "https://big", "snippet": "s1"},
            {"title": "Small", "link": "https://small", "snippet": "s2"},
        ]
        _PAGES.clear()
        _PAGES["https://big"] = "word " * 10000  # 50'000 chars
        _PAGES["https://small"] = "short page"
        self.events = []

    async def _emit(self, event):
        self.events.append(event)

    async def _confirm(self, _event):
        return "query"

    def _run(self, **valves):
        tools = Tools()
        for name, value in valves.items():
            setattr(tools.valves, name, value)
        return asyncio.run(
            tools.search_web(
                "query",
                __request__=object(),
                __user__={"role": "admin"},
                __event_emitter__=self._emit,
                __event_call__=self._confirm,
            )
        )

    def test_truncation_is_reported_to_user_and_model(self):
        result = self._run()

        final_status = [e for e in self.events if e["type"] == "status"][-1]["data"]
        self.assertTrue(final_status["done"])
        self.assertIn("1 von 2 Quellen wegen Grössenlimit", final_status["description"])
        self.assertIn("20'000 Zeichen", final_status["description"])

        toasts = [e for e in self.events if e["type"] == "notification"]
        self.assertEqual(len(toasts), 1)
        self.assertEqual(toasts[0]["data"]["type"], "warning")

        self.assertIn("GEKÜRZT", result)
        self.assertIn("1 of the pages above exceeded the size limit", result)
        self.assertIn("only partially read", result)

    def test_toast_can_be_disabled(self):
        result = self._run(truncation_toast=False)
        self.assertFalse([e for e in self.events if e["type"] == "notification"])
        final_status = [e for e in self.events if e["type"] == "status"][-1]["data"]
        self.assertIn("wegen Grössenlimit", final_status["description"])
        self.assertIn("only partially read", result)

    def test_no_feedback_without_truncation(self):
        _PAGES["https://big"] = "fits"
        result = self._run()
        self.assertFalse([e for e in self.events if e["type"] == "notification"])
        final_status = [e for e in self.events if e["type"] == "status"][-1]["data"]
        self.assertEqual(final_status["description"], "Websuche abgeschlossen: query")
        self.assertNotIn("size limit", result)


class NumberingTests(unittest.TestCase):
    """The <source id> the model reads and the `citation_ids` on the emitted source are the chat's numbers (0.13.5:
    one numbering over all turns, `metadata["citation_source_ids"]`)."""

    def numbers(self, links, metadata):
        parsed = [{"link": link, "title": link} for link in links]
        return Tools._source_numbers(parsed, metadata)

    def test_second_search_continues_after_the_first(self):
        meta = {}
        self.assertEqual(self.numbers(["https://a", "https://b"], meta), [1, 2])
        # b was found again: it keeps its number
        self.assertEqual(self.numbers(["https://c", "https://b", "https://d"], meta), [3, 2, 4])

    def test_turn_two_starts_after_the_numbers_of_turn_one(self):
        # Open WebUI fills citation_source_ids from the chat's saved sources: turn 1 used 1 and 2.
        meta = {"citation_source_ids": {"https://a": 1, "https://b": 2}}
        self.assertEqual(self.numbers(["https://c", "https://a"], meta), [3, 1])

    def test_a_saved_number_with_gaps_wins(self):
        meta = {"citation_source_ids": {"https://a": 4}}
        self.assertEqual(self.numbers(["https://a", "https://z"], meta), [4, 5])

    def test_without_chat_numbers_from_one(self):
        self.assertEqual(self.numbers(["https://a", "https://b"], None), [1, 2])

    def test_tags_carry_the_numbers(self):
        out = Tools()._format_results_for_model([{"title": "T", "link": "https://c", "content": "x"}], [6])
        self.assertIn('<source id="6" name="T">', out)

    def test_the_emitted_source_carries_the_numbers(self):
        events = []

        async def emit(event):
            events.append(event)

        parsed = [
            {"link": "https://c", "title": "C", "content": "x"},
            {"link": "https://a", "title": "A", "content": "y"},
        ]
        asyncio.run(Tools()._emit_sources(parsed, emit, [3, 1]))
        self.assertEqual(events[0]["data"]["citation_ids"], [3, 1])


if __name__ == "__main__":
    unittest.main()
