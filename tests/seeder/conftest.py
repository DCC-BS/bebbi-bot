"""Shared helpers and fixtures for seeder unit tests."""

import io
import json
import urllib.error
from email.message import Message
from pathlib import Path
from unittest import mock

import pytest
from kdkp_seeder import seeding as seed


def http_error(code: int, body: str = "{}") -> urllib.error.HTTPError:
    return urllib.error.HTTPError("http://owui/x", code, "x", Message(), io.BytesIO(body.encode()))


@pytest.fixture
def seeder_env(tmp_path: Path, monkeypatch, capsys):
    """Run seeder functions against a temporary CONTENT_ROOT with recorded writes."""

    class Env:
        def __init__(self):
            self.root = tmp_path
            self.calls: list[tuple[str, str, object]] = []

        def write(self, rel: str, content: str | dict | list) -> Path:
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            text = content if isinstance(content, str) else json.dumps(content)
            path.write_text(text)
            return path

        def run(self, fn, *, live=None, post_error=None):
            self.calls.clear()

            def fake_call(method, path, body=None):
                self.calls.append((method, path, body))
                if post_error is not None:
                    raise post_error
                return mock.MagicMock()

            if callable(live):
                fake_get = live
            elif isinstance(live, dict) and all(isinstance(k, str) and k.startswith("/") for k in live):
                fake_get = lambda path, absent_codes=(404,): live.get(path)
            else:
                fake_get = lambda path, absent_codes=(404,): live

            monkeypatch.setattr(seed, "CONTENT_ROOT", str(self.root))
            monkeypatch.setattr(seed, "get_json", fake_get)
            monkeypatch.setattr(seed, "call", fake_call)
            capsys.readouterr()
            rc = fn()
            return rc, list(self.calls), capsys.readouterr().out

    return Env()
