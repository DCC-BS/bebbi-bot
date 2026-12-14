"""Tests for image/build/pyodide/bundle-pyodide-packages.py."""

from __future__ import annotations

import http.client
import importlib.util
import io
import urllib.error
from pathlib import Path
from unittest.mock import patch

import pytest

_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "image" / "build" / "pyodide" / "bundle-pyodide-packages.py"
_SPEC = importlib.util.spec_from_file_location("bundle_pyodide_packages", _SCRIPT_PATH)
assert _SPEC is not None
assert _SPEC.loader is not None
bundle = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bundle)


class _FakeResponse:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return self._data


def _http_error(code: int, msg: str = "Service Unavailable") -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "https://cdn.jsdelivr.net/wheel.whl", code, msg, http.client.HTTPMessage(), io.BytesIO()
    )


def test_fetch_retries_on_503_then_succeeds() -> None:
    calls = 0
    sleeps: list[float] = []

    def fake_urlopen(req: object, timeout: int = 120) -> _FakeResponse:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise _http_error(503)
        return _FakeResponse(b"wheel-bytes")

    with (
        patch.object(bundle.urllib.request, "urlopen", side_effect=fake_urlopen),
        patch.object(bundle.time, "sleep", side_effect=sleeps.append),
    ):
        data = bundle.fetch("https://cdn.jsdelivr.net/wheel.whl", attempts=4, backoff=2.0)

    assert data == b"wheel-bytes"
    assert calls == 3
    assert sleeps == [2.0, 4.0]


def test_fetch_does_not_retry_on_404() -> None:
    calls = 0
    sleeps: list[float] = []

    def fake_urlopen(req: object, timeout: int = 120) -> _FakeResponse:
        nonlocal calls
        calls += 1
        raise _http_error(404, "Not Found")

    with (
        patch.object(bundle.urllib.request, "urlopen", side_effect=fake_urlopen),
        patch.object(bundle.time, "sleep", side_effect=sleeps.append),
        pytest.raises(urllib.error.HTTPError) as exc_info,
    ):
        bundle.fetch("https://cdn.jsdelivr.net/wheel.whl", attempts=4, backoff=2.0)

    assert exc_info.value.code == 404
    assert calls == 1
    assert sleeps == []


def test_fetch_raises_after_exhausting_retries() -> None:
    calls = 0
    sleeps: list[float] = []

    def fake_urlopen(req: object, timeout: int = 120) -> _FakeResponse:
        nonlocal calls
        calls += 1
        raise _http_error(503)

    with (
        patch.object(bundle.urllib.request, "urlopen", side_effect=fake_urlopen),
        patch.object(bundle.time, "sleep", side_effect=sleeps.append),
        pytest.raises(urllib.error.HTTPError) as exc_info,
    ):
        bundle.fetch("https://cdn.jsdelivr.net/wheel.whl", attempts=3, backoff=1.0)

    assert exc_info.value.code == 503
    assert calls == 3
    assert sleeps == [1.0, 2.0]


def test_fetch_retries_on_network_errors() -> None:
    calls = 0
    sleeps: list[float] = []

    def fake_urlopen(req: object, timeout: int = 120) -> _FakeResponse:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise urllib.error.URLError("connection reset")
        if calls == 2:
            raise TimeoutError("timed out")
        if calls == 3:
            raise http.client.IncompleteRead(b"partial")
        return _FakeResponse(b"ok")

    with (
        patch.object(bundle.urllib.request, "urlopen", side_effect=fake_urlopen),
        patch.object(bundle.time, "sleep", side_effect=sleeps.append),
    ):
        data = bundle.fetch("https://cdn.jsdelivr.net/wheel.whl", attempts=5, backoff=1.0)

    assert data == b"ok"
    assert calls == 4
    assert sleeps == [1.0, 2.0, 4.0]
