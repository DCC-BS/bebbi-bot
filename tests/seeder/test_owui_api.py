"""Tests for kdkp_seeder/owui_api.py: retries of idempotent requests."""

import io
import urllib.error

import pytest
from kdkp_seeder import owui_api

from tests.seeder.conftest import http_error as _http_error


@pytest.fixture
def server(monkeypatch):
    """urlopen answering from a script of exceptions and responses; records the methods sent."""
    sent, script = [], []

    def urlopen(request, timeout):
        sent.append(request.get_method())
        outcome = script.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    sleeps = []
    monkeypatch.setattr(owui_api.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(owui_api.time, "sleep", sleeps.append)
    return sent, script, sleeps


@pytest.mark.parametrize(
    ("method", "path", "expected"),
    [
        ("GET", "/api/v1/prompts/", True),
        ("DELETE", "/api/v1/files/x", True),
        ("POST", "/api/v1/tools/id/x/update", True),
        ("POST", "/api/v1/tools/id/x/access/update", True),
        ("POST", "/api/v1/functions/id/x/valves/update", True),
        ("POST", "/api/v1/models/model/update?id=a%2Fb", True),
        ("POST", "/api/v1/models/model/access/update", True),
        ("POST", "/api/v1/models/model/delete", True),
        ("POST", "/api/v1/configs/tool_servers", True),
        ("POST", "/api/v1/auths/admin/config", True),
        ("POST", "/api/v1/tasks/config/update", True),
        ("POST", "/api/v1/tools/create", False),
        ("POST", "/api/v1/prompts/create", False),
        ("POST", "/api/v1/groups/create", False),
        ("POST", "/api/v1/functions/id/x/toggle", False),
        ("POST", "/api/v1/functions/id/x/toggle/global", False),
    ],
)
def test_only_requests_that_can_be_sent_twice_are_retried(method, path, expected):
    assert owui_api.retryable(method, path) is expected


@pytest.mark.parametrize(
    "failure",
    [
        _http_error(502),
        _http_error(503),
        _http_error(504),
        urllib.error.URLError(ConnectionRefusedError(111, "Connection refused")),
        TimeoutError("timed out"),
        ConnectionResetError(104, "reset"),
    ],
)
def test_a_transient_failure_is_retried_with_backoff(server, failure):
    sent, script, sleeps = server
    script += [failure, "ok"]

    assert owui_api.call("GET", "/api/v1/prompts/") == "ok"
    assert sent == ["GET", "GET"]
    assert sleeps == [owui_api.RETRY_DELAY]


def test_retries_are_bounded(server):
    sent, script, sleeps = server
    script += [_http_error(503)] * 5

    with pytest.raises(urllib.error.HTTPError):
        owui_api.call("DELETE", "/api/v1/files/x")
    assert len(sent) == 1 + owui_api.RETRIES
    assert sleeps == [owui_api.RETRY_DELAY * 2**i for i in range(owui_api.RETRIES)]


@pytest.mark.parametrize("code", [400, 401, 404, 500])
def test_other_http_errors_are_not_retried(server, code):
    sent, script, _ = server
    script += [_http_error(code), "ok"]

    with pytest.raises(urllib.error.HTTPError):
        owui_api.call("GET", "/api/v1/prompts/")
    assert sent == ["GET"]


def test_a_create_is_sent_once_even_after_a_timeout(server):
    sent, script, _ = server
    script += [TimeoutError("timed out"), "ok"]

    with pytest.raises(TimeoutError):
        owui_api.call("POST", "/api/v1/tools/create", {"id": "x"})
    assert sent == ["POST"]


def test_get_json_retries_too(server):
    sent, script, _ = server
    script += [_http_error(502), io.BytesIO(b'{"a": 1}')]

    assert owui_api.get_json("/api/v1/configs/models") == {"a": 1}
    assert len(sent) == 2
