"""Reports of requests the Airlock WAF blocked: untrusted input, signed-in users only, bounded logging, one counter."""

import json
import logging
import sys
import types

import pytest
from opentelemetry import metrics
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Mount, Route
from starlette.testclient import TestClient

import kdkp_metrics
import waf_report as hook

CHAT = "1146a8db-6adb-431e-8d81-c3e0b7a6ace0"
REQUEST_ID = "axk1ZqfnAfsuJkGljRGObwAAANY"  # from a real Airlock error page
REPORT = {"method": "POST", "path": f"/api/v1/chats/{CHAT}/view", "requestId": REQUEST_ID}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    hook._window.update(start=None, lines=0, dropped=0)
    monkeypatch.setattr(kdkp_metrics, "_event_counters", {})


@pytest.fixture
def blocks(monkeypatch):
    """Reads the counter from a real SDK provider in place of Open WebUI's; None while the series does not exist."""
    reader = InMemoryMetricReader()
    provider = MeterProvider(metric_readers=[reader])
    monkeypatch.setattr(metrics, "get_meter_provider", lambda: provider)

    def read() -> int | None:
        data = reader.get_metrics_data()
        for rm in data.resource_metrics if data else []:
            for sm in rm.scope_metrics:
                for m in sm.metrics:
                    if m.name == hook.METRIC:
                        ((point,),) = (m.data.data_points,)
                        assert dict(point.attributes) == {}  # no labels: nothing from a report can widen the series set
                        return point.value
        return None

    return read


def lines(caplog) -> list[str]:
    """The hook's log lines without the one the installer writes."""
    return [r.getMessage() for r in caplog.records if r.name == "waf_report" and "Installed" not in r.getMessage()]


@pytest.mark.parametrize(
    ("path", "cleaned"),
    [
        (f"/api/v1/chats/{CHAT}/view", "/api/v1/chats/{id}/view"),
        ("/api/v1/chats/{id}/view", "/api/v1/chats/{id}/view"),  # loader.js masks UUIDs itself
        ("/api/v1/files/", "/api/v1/files/"),  # the trailing slash is part of the upload route
        ("/api/v1/files/?process=true#x", "/api/v1/files/"),
        ("/api/v1/knowledge/42/file/add", "/api/v1/knowledge/{id}/file/add"),
        ("/api/v1/prompts/command/hans.muster@bs.ch", "/api/v1/prompts/command/{x}"),
        ("/api/v1/x/<script>alert(1)</script>", "/api/v1/x/{x}/{x}"),
        ("/ollama/api/chat", "/ollama/api/chat"),
        ("/c/" + CHAT, None),
        ("/api//v1", None),
        ("/api/" + "a/" * 20, None),
        ("/api/" + "a" * 400, None),
        (None, None),
    ],
)
def test_path_keeps_route_words_and_drops_ids_and_free_text(path, cleaned):
    assert hook.clean_path(path) == cleaned


def test_parse_accepts_a_report_and_refuses_everything_else():
    assert hook.parse(REPORT) == ("POST", "/api/v1/chats/{id}/view", REQUEST_ID)
    # No id, or one that is not Airlock's shape: the block is kept, the text is not.
    assert hook.parse({k: v for k, v in REPORT.items() if k != "requestId"})[2] == "unknown"
    assert hook.parse({**REPORT, "requestId": REQUEST_ID + "\nfake line"})[2] == "unknown"
    assert hook.parse({**REPORT, "requestId": "<b>x</b>"})[2] == "unknown"
    assert hook.parse({**REPORT, "requestId": 7})[2] == "unknown"
    for bad in (
        {**REPORT, "method": "TRACE"},
        {**REPORT, "path": "/static/loader.js"},
        {**REPORT, "path": hook.ROUTE},
        [REPORT],
        "x",
    ):
        assert hook.parse(bad) is None


def test_one_line_per_report_in_the_shape_the_dashboard_matches(caplog):
    with caplog.at_level(logging.INFO, logger="waf_report"):
        hook.record(hook.parse(REPORT), now=0)
        hook.record(hook.parse({"method": "POST", "path": "/api/v1/files/"}), now=1)
    assert lines(caplog) == [
        f"[WAFReport] Blocked by the WAF: POST /api/v1/chats/{{id}}/view (request id {REQUEST_ID})",
        "[WAFReport] Blocked by the WAF: POST /api/v1/files/ (request id unknown)",
    ]
    assert CHAT not in caplog.text


def test_logging_is_bounded_per_window(caplog, monkeypatch):
    monkeypatch.setattr(hook, "MAX_LINES", 2)
    report = hook.parse(REPORT)
    with caplog.at_level(logging.INFO, logger="waf_report"):
        for second in range(5):
            hook.record(report, now=second)
        hook.record(report, now=hook.WINDOW_SECONDS + 1)
    got = lines(caplog)
    assert sum(hook.LOG_PREFIX in line for line in got) == 3  # two in the first window, one in the next
    assert "[WAFReport] 3 more blocked requests were reported and not logged" in got


def test_the_counter_counts_every_report_also_those_not_logged(blocks, monkeypatch):
    monkeypatch.setattr(hook, "MAX_LINES", 2)
    report = hook.parse(REPORT)
    for second in range(5):
        hook.record(report, now=second)
    assert blocks() == 5


def test_the_counter_starts_at_zero_when_the_hook_installs(blocks):
    assert blocks() is None
    hook.install_waf_report_hook(make_app())
    assert blocks() == 0  # the series exists, so increase() in the alert rule sees the first block


def test_without_otel_metrics_reports_are_still_logged(caplog):
    # Open WebUI with ENABLE_OTEL_METRICS off never sets a provider: the API hands out a proxy.
    with caplog.at_level(logging.INFO, logger="waf_report"):
        hook.record(hook.parse(REPORT), now=0)
    assert len(lines(caplog)) == 1
    assert kdkp_metrics._event_counters == {}


def make_app():
    spa = Starlette(routes=[Route("/{path:path}", lambda r: PlainTextResponse("spa"), methods=["GET", "POST"])])
    return types.SimpleNamespace(app=Starlette(routes=[Mount("/", app=spa)]))


def test_route_goes_before_the_spa_and_takes_reports_from_signed_in_users_only(monkeypatch, caplog):
    users = {"good": True}

    async def signed_in(request):
        return users.get(request.headers.get("authorization", "")[7:], False)

    monkeypatch.setattr(hook, "signed_in", signed_in)
    main = make_app()
    assert hook.install_waf_report_hook(main) is True
    c = TestClient(main.app)
    good = {"Authorization": "Bearer good"}
    with caplog.at_level(logging.INFO, logger="waf_report"):
        assert c.post(hook.ROUTE, json=REPORT).status_code == 401
        assert c.post(hook.ROUTE, json=REPORT, headers={"Authorization": "Bearer bad"}).status_code == 401
        assert lines(caplog) == []
        assert c.post(hook.ROUTE, json=REPORT, headers=good).status_code == 204
        assert c.post(hook.ROUTE, content="not json", headers=good).status_code == 400
        assert c.post(hook.ROUTE, json={"method": "POST"}, headers=good).status_code == 400
        assert c.post(hook.ROUTE, content="x" * (hook.MAX_BODY + 1), headers=good).status_code == 413
    assert sum(hook.LOG_PREFIX in line for line in lines(caplog)) == 1


def test_a_failure_inside_the_route_never_reaches_open_webui(monkeypatch):
    async def signed_in(request):
        raise RuntimeError("auth backend down")

    monkeypatch.setattr(hook, "signed_in", signed_in)
    main = make_app()
    hook.install_waf_report_hook(main)
    assert TestClient(main.app).post(hook.ROUTE, content=json.dumps(REPORT)).status_code == 204


class _Request:
    def __init__(self, authorization: str = "") -> None:
        self.headers = {"authorization": authorization} if authorization else {}


@pytest.mark.parametrize(
    ("current", "role", "expected"),
    [(None, "user", True), (401, "user", False), (None, "pending", False)],
)
async def test_signed_in_asks_open_webui(monkeypatch, current, role, expected):
    class HTTPException(Exception):
        def __init__(self, status_code, detail=""):
            self.status_code, self.detail = status_code, detail

    fastapi = types.ModuleType("fastapi")
    fastapi.HTTPException, fastapi.Response, fastapi.BackgroundTasks = HTTPException, object, object
    security = types.ModuleType("fastapi.security")
    security.HTTPAuthorizationCredentials = lambda **kw: kw
    auth = types.ModuleType("open_webui.utils.auth")
    seen = {}

    async def get_current_user(request, response, background_tasks, credentials):
        seen["credentials"] = credentials
        if current:
            raise HTTPException(current)
        return types.SimpleNamespace(role=role)

    def get_verified_user(user):
        if user.role == "pending":
            raise HTTPException(401)
        return user

    auth.get_current_user, auth.get_verified_user = get_current_user, get_verified_user
    for name, module in (("fastapi", fastapi), ("fastapi.security", security), ("open_webui.utils.auth", auth)):
        monkeypatch.setitem(sys.modules, name, module)

    assert await hook.signed_in(_Request("Bearer abc")) is expected
    assert seen["credentials"] == {"scheme": "Bearer", "credentials": "abc"}
    await hook.signed_in(_Request())  # no header: Open WebUI reads the session cookie
    assert seen["credentials"] is None
