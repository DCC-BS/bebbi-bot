"""CSP violation reports: both browser formats, no query strings in the log, bounded body and logging."""

import json
import logging
import types

import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Mount, Route
from starlette.testclient import TestClient

import csp_report as hook


@pytest.fixture(autouse=True)
def clean():
    hook._seen.clear()
    hook._counts.clear()
    hook._last_summary["at"] = None


REPORT_URI = {
    "csp-report": {
        "document-uri": "https://chat.example/c/123?q=secret",
        "violated-directive": "img-src",
        "effective-directive": "img-src",
        "blocked-uri": "https://evil.example/x.png?d=KNOWLEDGE-BASE-TEXT",
    }
}
REPORT_TO = [
    {
        "type": "csp-violation",
        "body": {
            "documentURL": "https://chat.example/c/9",
            "effectiveDirective": "script-src-elem",
            "blockedURL": "inline",
        },
    },
    {"type": "deprecation", "body": {}},
]


def test_both_formats_give_directive_origin_and_path():
    assert hook.violations(REPORT_URI) == [("img-src", "https://evil.example", "/c/123")]
    assert hook.violations(REPORT_TO) == [("script-src-elem", "inline", "/c/9")]
    assert hook.violations({"something": "else"}) == [] and hook.violations("x") == []


def test_query_strings_never_reach_the_log(caplog):
    with caplog.at_level(logging.INFO, logger="csp_report"):  # attaches the capture handler to that logger
        hook.record(hook.violations(REPORT_URI), now=0)
        hook.record(hook.violations(REPORT_URI), now=1)
    messages = [r.getMessage() for r in caplog.records if r.name == "csp_report"]
    text = "\n".join(messages)
    assert "evil.example" in text and "KNOWLEDGE" not in text and "secret" not in text
    assert sum("CSP would block" in m for m in messages) == 1  # a pair is announced once, then only counted


def test_tracked_pairs_are_bounded(monkeypatch):
    monkeypatch.setattr(hook, "MAX_KEYS", 3)
    hook.record([("img-src", f"https://h{i}.example", "/") for i in range(10)], now=0)
    assert len(hook._seen) == 3


def make_app():
    spa = Starlette(routes=[Route("/{path:path}", lambda r: PlainTextResponse("spa"), methods=["GET", "POST"])])
    return types.SimpleNamespace(app=Starlette(routes=[Mount("/", app=spa)]))


def test_route_goes_before_the_spa_and_answers():
    main = make_app()
    assert hook.install_csp_report_hook(main) is True
    c = TestClient(main.app)
    r = c.post(hook.ROUTE, content=json.dumps(REPORT_URI), headers={"Content-Type": "application/csp-report"})
    assert r.status_code == 204
    r = c.post(hook.ROUTE, content=json.dumps(REPORT_TO), headers={"Content-Type": "application/reports+json"})
    assert r.status_code == 204
    assert c.post(hook.ROUTE, content="not json").status_code == 400
    assert c.post(hook.ROUTE, content="x" * (hook.MAX_BODY + 1)).status_code == 413
    assert c.get(hook.ROUTE).text == "spa"
    assert ("img-src", "https://evil.example") in hook._seen
