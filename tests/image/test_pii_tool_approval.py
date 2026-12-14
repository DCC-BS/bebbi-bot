"""Tests for the PII tool approval hook (pii_tool_approval.py): a stub execute_tool_call, a fake GLiNER and a fake
browser answering the confirmation dialog."""

import asyncio
import json
import types

import pytest

import pii_tool_approval as hook

# execute_tool_call of v0.13.4, reduced: runs the tool and returns (params, result, tool, tool_type).
RAN = []


async def execute_tool_call(form_data, metadata, event_caller, tool_call, history=None):
    name = tool_call["name"]
    tool = metadata["tools"][name]
    params = json.loads(tool_call["arguments"])
    RAN.append(name)
    tool_call["status"] = "completed"
    return params, f"result of {name}", tool, tool.get("type", "")


class Gliner:
    """Answers like POST /extract_entities: {"entities": {label: [{"text", "confidence"}]}}."""

    def __init__(self, entities=None, error=None):
        self.entities = entities or {}
        self.error = error
        self.requests = []

    async def __call__(self, url, body, headers, timeout):
        self.requests.append({"url": url, "body": body, "headers": headers, "timeout": timeout})
        if self.error:
            raise self.error
        return {"entities": self.entities}


class Browser:
    """The user's tab: answers Open WebUI's confirmation dialog."""

    def __init__(self, answer=True, delay=0.0):
        self.answer = answer
        self.delay = delay
        self.events = []

    async def __call__(self, event):
        self.events.append(event)
        if self.delay:
            await asyncio.sleep(self.delay)
        return self.answer


class Middleware(types.ModuleType):
    def __init__(self):
        super().__init__("open_webui.utils.middleware")
        self.execute_tool_call = execute_tool_call
        self.statuses = []

    async def get_event_emitter(self, metadata, update_db=True):
        async def emit(event):
            self.statuses.append(event)

        return emit


SETTINGS = hook.Settings(gliner_url="https://gliner.test", api_key="key")
MCP = {"type": "mcp", "tool_id": "server:mcp:grossrat"}
PERSON = {"Person": [{"text": "Hans Muster", "confidence": 0.93}]}


@pytest.fixture(autouse=True)
def _clear_runs():
    RAN.clear()


def wrapped(gliner, settings=SETTINGS):
    middleware = Middleware()
    return hook.wrap_execute_tool_call(execute_tool_call, middleware, settings, post=gliner), middleware


def call_args(browser=None, name="grossrat_search", tool=MCP, params=None):
    params = {"query": "Anfrage von Hans Muster"} if params is None else params
    metadata = {"tools": {name: tool}, "chat_id": "c1", "message_id": "m1"}
    call = {"name": name, "arguments": json.dumps(params)}
    return {"form_data": {}, "metadata": metadata, "event_caller": browser, "tool_call": call}


async def test_personal_data_opens_the_dialog_and_ok_runs_the_call():
    gliner = Gliner(PERSON)
    wrapper, middleware = wrapped(gliner)
    browser = Browser(True)
    args = call_args(browser)

    params, result, _, tool_type = await wrapper(**args)

    assert (params, result, tool_type) == ({"query": "Anfrage von Hans Muster"}, "result of grossrat_search", "mcp")
    assert RAN == ["grossrat_search"]
    [event] = browser.events
    assert event["type"] == "confirmation"
    assert event["data"]["title"] == hook.TITLE
    assert "**grossrat_search**" in event["data"]["message"]
    assert "Person: «Hans Muster»" in event["data"]["message"]
    assert event["data"]["message"].endswith(
        "Bestätigen Sie nur, wenn der Aufruf keine Personendaten enthält. Sonst brechen Sie ab."
    )
    [status] = middleware.statuses
    assert status["type"] == "status"
    assert status["data"]["description"].endswith(": erlaubt")
    request = gliner.requests[0]
    assert request["url"] == "https://gliner.test/extract_entities"
    assert request["headers"] == {"Authorization": "Bearer key"}
    assert request["body"]["text"] == "Anfrage von Hans Muster"
    assert request["body"]["entity_types"] == hook.DEFAULT_LABELS


async def test_cancel_refuses_the_call_and_tells_the_model_why():
    wrapper, middleware = wrapped(Gliner(PERSON))
    args = call_args(Browser(False))

    _, result, tool, tool_type = await wrapper(**args)

    assert RAN == []
    assert args["tool_call"]["status"] == "failed"
    assert result.startswith("Error: the user did not allow this tool call")
    assert "(Person)" in result
    assert (tool, tool_type) == (MCP, "mcp")
    assert middleware.statuses[0]["data"]["description"].endswith(": abgelehnt")


async def test_without_a_browser_session_the_call_is_refused():
    wrapper, _ = wrapped(Gliner(PERSON))
    _, result, _, _ = await wrapper(**call_args(None))
    assert RAN == []
    assert result.startswith("Error:")


async def test_no_answer_within_the_timeout_refuses_the_call():
    settings = hook.Settings("https://gliner.test", confirm_timeout=1)
    wrapper, _ = wrapped(Gliner(PERSON), settings)
    _, result, _, _ = await wrapper(**call_args(Browser(True, delay=5)))
    assert RAN == []
    assert result.startswith("Error:")


async def test_no_findings_runs_the_call_without_asking():
    wrapper, middleware = wrapped(Gliner())
    browser = Browser()
    await wrapper(**call_args(browser))
    assert RAN == ["grossrat_search"]
    assert browser.events == []
    assert middleware.statuses == []


async def test_findings_below_the_threshold_do_not_count():
    wrapper, _ = wrapped(Gliner({"Person": [{"text": "Basel", "confidence": 0.3}]}))
    browser = Browser()
    await wrapper(**call_args(browser))
    assert browser.events == []


async def test_an_allowed_call_is_not_asked_again_but_a_changed_one_is():
    gliner = Gliner(PERSON)
    wrapper, _ = wrapped(gliner)
    browser = Browser(True)
    args = call_args(browser)
    await wrapper(**args)
    await wrapper(**args)  # resumed call: same arguments
    assert len(browser.events) == 1
    assert len(gliner.requests) == 1

    args["tool_call"]["arguments"] = json.dumps({"query": "Hans Muster und Anna Beispiel"})
    await wrapper(**args)
    assert len(browser.events) == 2


@pytest.mark.parametrize(
    ("name", "tool", "settings", "checked"),
    [
        ("grossrat_search", MCP, SETTINGS, True),
        ("get_weather", {"type": "external"}, SETTINGS, True),
        ("query_knowledge_files", {"type": "builtin"}, SETTINGS, False),
        ("my_tool", {"type": ""}, SETTINGS, False),
        ("query_knowledge_files", {"type": "builtin"}, hook.Settings("u", tool_types=("*",)), True),
        ("grossrat_search", MCP, hook.Settings("u", skip_tools=("grossrat_",)), False),
        ("web_search", {"type": "builtin"}, hook.Settings("u", tools=("web_search",)), True),
        ("ask_user", {"type": "builtin"}, hook.Settings("u", tool_types=("*",)), False),
    ],
)
async def test_scope(name, tool, settings, checked):
    gliner = Gliner(PERSON)
    wrapper, _ = wrapped(gliner, settings)
    browser = Browser(True)
    await wrapper(**call_args(browser, name=name, tool=tool))
    assert bool(gliner.requests) is checked
    assert bool(browser.events) is checked
    assert [name] == RAN


async def test_gliner_down_asks_when_failing_closed():
    wrapper, middleware = wrapped(Gliner(error=OSError("connection refused")))
    browser = Browser(False)
    _, result, _, _ = await wrapper(**call_args(browser))
    assert browser.events[0]["data"]["title"] == hook.TITLE_UNAVAILABLE
    assert RAN == []
    assert result.startswith("Error:")
    assert "fehlgeschlagen: abgelehnt" in middleware.statuses[0]["data"]["description"]


async def test_gliner_down_runs_the_call_when_failing_open():
    settings = hook.Settings("https://gliner.test", fail_closed=False)
    wrapper, _ = wrapped(Gliner(error=OSError("connection refused")), settings)
    browser = Browser()
    await wrapper(**call_args(browser))
    assert RAN == ["grossrat_search"]
    assert browser.events == []


async def test_an_unexpected_gliner_answer_counts_as_a_failure():
    async def post(url, body, headers, timeout):
        return {"detail": "Not Found"}

    middleware = Middleware()
    wrapper = hook.wrap_execute_tool_call(execute_tool_call, middleware, SETTINGS, post=post)
    browser = Browser(True)
    await wrapper(**call_args(browser))
    assert browser.events[0]["data"]["title"] == hook.TITLE_UNAVAILABLE


async def test_arguments_without_text_are_not_sent():
    gliner = Gliner(PERSON)
    wrapper, _ = wrapped(gliner)
    await wrapper(**call_args(params={"limit": 5, "__labels__": {"running": "Hans Muster"}}))
    assert gliner.requests == []
    assert RAN == ["grossrat_search"]


async def test_unknown_tools_and_malformed_arguments_are_left_to_upstream():
    gliner = Gliner(PERSON)
    wrapper, _ = wrapped(gliner)
    args = call_args()
    args["metadata"]["tools"] = {}
    with pytest.raises(KeyError):  # the stub fails where upstream answers 'Tool "..." not found'
        await wrapper(**args)
    args = call_args()
    args["tool_call"]["arguments"] = "{broken"
    with pytest.raises(ValueError):
        await wrapper(**args)
    assert gliner.requests == []


def test_strings_walks_nested_arguments_and_skips_hidden_fields():
    params = {"q": "a", "filters": [{"name": "b"}, 3], "__approval__": {"why": "c"}, "empty": " "}
    assert list(hook.strings(params)) == ["a", "b"]


def test_findings_are_deduplicated_and_sorted_by_score():
    findings = hook.findings_from(
        {
            "entities": {
                "Person": [
                    {"text": "Hans Muster", "confidence": 0.6},
                    {"text": "Hans Muster ", "confidence": 0.9},
                ],
                "E-Mail-Adresse": [{"text": "hans@example.ch", "confidence": 0.99}],
            }
        },
        0.5,
    )
    assert findings == [
        hook.Finding("E-Mail-Adresse", "hans@example.ch", 0.99),
        hook.Finding("Person", "Hans Muster", 0.9),
    ]


def test_anony_mate_labels_are_shown_by_their_german_name():
    findings = hook.findings_from(
        {"entities": {"e-mail-adresse": [{"text": "a@b.ch", "confidence": 0.9}], "custom": [{"text": "x"}]}}, 0.5
    )
    assert [f.label for f in findings] == ["custom", "E-Mail-Adresse"]


def test_the_default_types_are_anony_mates_labels():
    assert list(hook.DEFAULT_LABELS) == [
        "person",
        "e-mail-adresse",
        "telefonnummer",
        "adresse",
        "ahv-nummer",
        "iban",
        "geburtsdatum",
    ]
    assert hook.DISPLAY_NAMES["ahv-nummer"] == "AHV-Nummer"


def test_the_message_names_at_most_five_findings():
    findings = [hook.Finding("Person", f"P{i}", 0.9) for i in range(7)]
    message = hook.found_message("t", findings)
    assert "«P4»" in message and "«P5»" not in message and "- und 2 weitere" in message


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", hook.DEFAULT_LABELS),
        ("Person, IBAN", {"Person": "Person", "IBAN": "IBAN"}),
        ('{"Person": "Name einer Person"}', {"Person": "Name einer Person"}),
        ("{broken", hook.DEFAULT_LABELS),
    ],
)
def test_labels_from_the_environment(monkeypatch, raw, expected):
    monkeypatch.setenv("DCC_PII_LABELS", raw)
    assert hook._labels() == expected


def test_install_needs_the_gliner_url(monkeypatch):
    middleware = Middleware()

    monkeypatch.delenv("DCC_PII_GLINER_URL", raising=False)
    with pytest.raises(RuntimeError, match="DCC_PII_GLINER_URL"):
        hook.install_pii_tool_approval_hook(middleware)

    monkeypatch.setenv("DCC_PII_GLINER_URL", "https://gliner.test/")
    original = middleware.execute_tool_call
    hook.install_pii_tool_approval_hook(middleware)
    assert middleware.execute_tool_call.__wrapped__ is original


def test_install_fails_when_upstream_moved(monkeypatch):
    monkeypatch.setenv("DCC_PII_GLINER_URL", "https://gliner.test")
    middleware = Middleware()
    del middleware.execute_tool_call
    with pytest.raises(RuntimeError, match="execute_tool_call"):
        hook.install_pii_tool_approval_hook(middleware)
