"""Unit tests for the context_usage filter's pure logic. No network, no OWUI.

Run: uv run pytest tests/seeder/content/test_context_usage.py
"""

import asyncio
import json
import unittest

from tests.tool_loader import load_function

context_usage = load_function("context_usage")

GEMMA = {"id": "bebbi-bot", "info": {"base_model_id": "Gemma/Gemma-4-31B"}}
# Numbers a real vLLM 0.26 turn produced, after normalize_usage.
USAGE = {
    "prompt_tokens": 5171,
    "completion_tokens": 11,
    "total_tokens": 5182,
    "input_tokens": 5171,
    "output_tokens": 11,
}


class TestFmt(unittest.TestCase):
    def test_below_thousand_is_exact(self):
        self.assertEqual(context_usage._fmt(512), "512")
        self.assertEqual(context_usage._fmt(0), "0")
        self.assertEqual(context_usage._fmt(999), "999")

    def test_thousands_get_one_decimal(self):
        self.assertEqual(context_usage._fmt(11943), "11.9k")
        self.assertEqual(context_usage._fmt(1234), "1.2k")

    def test_trailing_zero_decimal_is_dropped(self):
        self.assertEqual(context_usage._fmt(256000), "256k")
        self.assertEqual(context_usage._fmt(32768), "32.8k")


class TestContextSize(unittest.TestCase):
    def setUp(self):
        self.f = context_usage.Filter()
        self.f.valves.context_sizes = {"Gemma/Gemma-4-31B": 256000}

    def test_resolves_through_base_model_id(self):
        # Workspace models carry their own id; the sizes are keyed on the vLLM one.
        self.assertEqual(self.f._context_size(GEMMA), 256000)

    def test_falls_back_to_plain_id(self):
        self.assertEqual(self.f._context_size({"id": "Gemma/Gemma-4-31B"}), 256000)

    def test_unknown_model_has_no_size(self):
        self.assertIsNone(self.f._context_size({"id": "who/Knows"}))

    def test_no_model_has_no_size(self):
        self.assertIsNone(self.f._context_size(None))

    def test_empty_map_has_no_size(self):
        self.f.valves.context_sizes = {}
        self.assertIsNone(self.f._context_size(GEMMA))

    def test_nonsense_size_is_rejected(self):
        for bad in ("big", 0, -1, None):
            self.f.valves.context_sizes = {"Gemma/Gemma-4-31B": bad}
            self.assertIsNone(self.f._context_size(GEMMA), bad)


class TestLine(unittest.TestCase):
    def setUp(self):
        self.f = context_usage.Filter()
        self.f.valves.context_sizes = {"Gemma/Gemma-4-31B": 198944}

    def test_matches_what_the_live_run_rendered(self):
        self.assertEqual(self.f._line(USAGE, GEMMA), "Kontext 5.2k / 198.9k (3%) · Eingabe 5.2k · Ausgabe 11")

    def test_unknown_window_drops_the_percentage(self):
        self.assertEqual(self.f._line(USAGE, {"id": "who/Knows"}), "Kontext 5.2k · Eingabe 5.2k · Ausgabe 11")


class TestOutlet(unittest.TestCase):
    def setUp(self):
        self.f = context_usage.Filter()
        self.f.valves.context_sizes = {"Gemma/Gemma-4-31B": 198944}
        self.events = []

    async def _emitter(self, event):
        self.events.append(event)

    def _body(self, **over):
        message = {"id": "m1", "role": "assistant", "content": "Hallo.", "usage": dict(USAGE)}
        message.update(over)
        return {"messages": [{"role": "user", "content": "Hi"}, message]}

    def _run(self, body, emitter=True, **kw):
        return asyncio.run(
            self.f.outlet(body, __model__=GEMMA, __event_emitter__=self._emitter if emitter else None, **kw)
        )

    def test_emits_one_done_status(self):
        self._run(self._body())
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.events[0]["type"], "status")
        data = self.events[0]["data"]
        self.assertEqual(data["description"], "Kontext 5.2k / 198.9k (3%) · Eingabe 5.2k · Ausgabe 11")
        # Without done=True the collapsed row shimmers forever (StatusItem.svelte).
        self.assertIs(data["done"], True)

    def test_body_is_returned_untouched(self):
        body = self._body()
        before = json.dumps(body, sort_keys=True)
        self.assertIs(self._run(body), body)
        self.assertEqual(json.dumps(body, sort_keys=True), before)

    def test_background_tasks_are_skipped(self):
        self._run(self._body(), __metadata__={"task": "title_generation"})
        self.assertEqual(self.events, [])

    def test_missing_usage_is_skipped(self):
        body = self._body()
        del body["messages"][-1]["usage"]
        self._run(body)
        self.assertEqual(self.events, [])

    def test_empty_usage_is_skipped(self):
        self._run(self._body(usage={}))
        self.assertEqual(self.events, [])

    def test_usage_without_counters_is_skipped(self):
        # 0.12.5 saves {"incomplete": True} for a reply cut off before the
        # provider reported usage (utils/middleware.py); "Kontext 0" would be wrong.
        self._run(self._body(usage={"incomplete": True}))
        self.assertEqual(self.events, [])

    def test_incomplete_usage_with_counters_is_shown(self):
        self._run(self._body(usage={**USAGE, "incomplete": True}))
        self.assertEqual(len(self.events), 1)

    def test_no_assistant_message_is_skipped(self):
        self._run({"messages": [{"role": "user", "content": "Hi"}]})
        self.assertEqual(self.events, [])

    def test_no_emitter_is_survivable(self):
        # The API path can run outlet filters without an emitter.
        body = self._body()
        self.assertIs(self._run(body, emitter=False), body)


if __name__ == "__main__":
    unittest.main()
