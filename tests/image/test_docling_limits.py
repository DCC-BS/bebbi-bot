"""Bounds for upstream's DoclingLoader (image/site-packages/docling_limits.py) against a real HTTP stub.

``DOCLING_LOAD`` is ``DoclingLoader.load`` of Open WebUI v0.13.5 (retrieval/loaders/main.py), verbatim; the hook must work
on it without copying it, and ``tests/e2e/image/pinned_source.py`` fails when the image's function differs from this copy.
"""

import json
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

import docling_limits as dl

DOCLING_LOAD = """
    def load(self) -> list[Document]:
        page_break_marker = '\\f'
        with open(self.file_path, 'rb') as f:
            headers = {}
            if self.api_key:
                headers['X-Api-Key'] = f'{self.api_key}'

            r = requests.post(
                f'{self.url}/v1/convert/file/async',
                files={
                    'files': (
                        os.path.basename(self.file_path),
                        f,
                        self.mime_type or 'application/octet-stream',
                    )
                },
                data={
                    'image_export_mode': 'placeholder',
                    'md_page_break_placeholder': page_break_marker,
                    'to_formats': ['md', 'json'],
                    # Keep Docling params as user-provided form values. Encoding nested
                    # values here would make Open WebUI responsible for Docling's API
                    # quirks and could break when Docling changes its form contract.
                    **self.params,
                },
                headers=headers,
                verify=AIOHTTP_CLIENT_SESSION_SSL,
            )

        while r.ok and r.json()['task_status'] in ['pending', 'started']:
            time.sleep(2)
            r = requests.get(
                f'{self.url}/v1/status/poll/{r.json()["task_id"]}', headers=headers, verify=AIOHTTP_CLIENT_SESSION_SSL
            )

        if r.ok:
            task = r.json()
            if task['task_status'] == 'failure':
                raise Exception(f'Error calling Docling: conversion failed - {task.get("error_message")}')
            r = requests.get(
                f'{self.url}/v1/result/{task["task_id"]}', headers=headers, verify=AIOHTTP_CLIENT_SESSION_SSL
            )

        if r.ok:
            result = r.json()
            # Docling reports failed and skipped conversions inside HTTP 200 responses.
            conversion_status = result.get('status')
            if conversion_status in ['failure', 'skipped']:
                error_details = (
                    '; '.join(filter(None, (error.get('error_message') for error in result.get('errors', []))))
                    or 'no error message provided'
                )
                raise Exception(f'Error calling Docling: conversion status {conversion_status} - {error_details}')

            document_data = result.get('document', {})
            md_content = document_data.get('md_content') or ''
            text = md_content or '<No text content found>'

            metadata = {'Content-Type': self.mime_type} if self.mime_type else {}
            if page_break_marker in md_content:
                pages = md_content.split(page_break_marker)
                json_content = document_data.get('json_content') or {}
                # Docling only marks page changes, so blank pages leave no break; take page numbers from its JSON
                page_indices = sorted(
                    {
                        item['prov'][0]['page_no'] - 1
                        for key in ('texts', 'tables', 'pictures', 'key_value_items', 'form_items')
                        for item in json_content.get(key, [])
                        if item.get('content_layer') == 'body' and item.get('prov')
                    }
                )
                if len(page_indices) != len(pages):
                    page_indices = range(len(pages))
                documents = [
                    Document(page_content=page.strip(), metadata={**metadata, 'page': page_idx})
                    for page_idx, page in zip(page_indices, pages)
                    if page.strip()
                ]
                if documents:
                    log.debug('Docling extracted text: %s', text)
                    return documents

            log.debug('Docling extracted text: %s', text)
            return [Document(page_content=text, metadata=metadata)]
        else:
            error_msg = f'Error calling Docling API: {r.reason}'
            if r.text:
                try:
                    error_data = r.json()
                    if 'detail' in error_data:
                        error_msg += f' - {error_data["detail"]}'
                except Exception:
                    error_msg += f' - {r.text}'
            raise Exception(f'Error calling Docling: {error_msg}')
"""

SOURCE = (
    "import os, time, logging\n"
    "from dataclasses import dataclass, field\n"
    "AIOHTTP_CLIENT_SESSION_SSL = True\n"
    "log = logging.getLogger('x')\n"
    "@dataclass\nclass Document:\n    page_content: str\n    metadata: dict = field(default_factory=dict)\n"
    "class DoclingLoader:\n"
    "    def __init__(self, url, api_key=None, file_path=None, mime_type=None, params=None):\n"
    "        self.url = url.rstrip('/'); self.api_key = api_key; self.file_path = file_path\n"
    "        self.mime_type = mime_type; self.params = params or {}\n"
    "    def other_loader_call(self):\n        return requests.get(self.url + '/other')\n" + DOCLING_LOAD
)

RESULT = {
    "status": "success",
    "document": {
        "md_content": "Seite eins\f\fSeite drei",
        "json_content": {
            "texts": [
                {"content_layer": "body", "prov": [{"page_no": 1}]},
                {"content_layer": "body", "prov": [{"page_no": 3}]},
            ]
        },
    },
}


MAX_POLLS = 4


class Stub(BaseHTTPRequestHandler):
    mode = "ok"
    polls = 0
    flaky_left = 0
    flaky_result_left = 0

    def log_message(self, *args):
        pass

    def reply(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.reply(200, {"task_id": "t1", "task_status": "pending"})

    def do_GET(self):
        if "/v1/status/poll/" in self.path:
            type(self).polls += 1
            if type(self).polls > MAX_POLLS:
                # Bound for a loader without the limit (the hook reverted): an error of another text than the
                # tests expect, after MAX_POLLS * 2 s, instead of a loop that never ends.
                return self.reply(200, {"task_id": "t1", "task_status": "failure"})
            if self.mode == "hang":
                time.sleep(3)
                return
            if self.mode == "stuck":
                return self.reply(200, {"task_id": "t1", "task_status": "started"})
            if type(self).flaky_left > 0:
                type(self).flaky_left -= 1
                return self.reply(502, {"detail": "Bad Gateway"})
            return self.reply(200, {"task_id": "t1", "task_status": "success"})
        if "/v1/result/" in self.path:
            if type(self).flaky_result_left > 0:
                type(self).flaky_result_left -= 1
                return self.reply(504, {"detail": "Gateway Timeout"})
            return self.reply(200, RESULT)
        self.reply(200, {"other": True})


@pytest.fixture
def stub(tmp_path, monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Stub.mode, Stub.polls, Stub.flaky_left, Stub.flaky_result_left = "ok", 0, 0, 0
    monkeypatch.setattr(dl, "RETRY_PAUSE_S", 0.05)
    yield server
    server.shutdown()


def installed(monkeypatch, tmp_path, **env):
    for key, value in env.items():
        monkeypatch.setenv(key, str(value))
    module = types.ModuleType("open_webui.retrieval.loaders.main")
    module.requests = requests  # ty: ignore[unresolved-attribute]
    exec(SOURCE, module.__dict__)  # noqa: S102 - upstream's class in its module namespace
    dl.install_docling_limits_hook(module)
    path = tmp_path / "t.pdf"
    path.write_bytes(b"%PDF")
    return module, path


def loader(module, path, server):
    return module.DoclingLoader(
        f"http://127.0.0.1:{server.server_port}", file_path=str(path), mime_type="application/pdf"
    )


def test_the_normal_path_still_gives_page_numbers(stub, tmp_path, monkeypatch):
    module, path = installed(monkeypatch, tmp_path)
    docs = loader(module, path, stub).load()
    assert [(d.page_content, d.metadata["page"]) for d in docs] == [("Seite eins", 0), ("Seite drei", 2)]


def test_a_conversion_stuck_at_started_fails_within_the_limit(stub, tmp_path, monkeypatch):
    Stub.mode = "stuck"
    module, path = installed(monkeypatch, tmp_path, DCC_DOCLING_MAX_WAIT=1)
    started = time.monotonic()
    with pytest.raises(Exception, match=r"conversion did not finish within 1s"):
        loader(module, path, stub).load()
    assert time.monotonic() - started < 6


def test_a_poll_that_never_answers_times_out(stub, tmp_path, monkeypatch):
    Stub.mode = "hang"
    module, path = installed(
        monkeypatch, tmp_path, DCC_DOCLING_REQUEST_TIMEOUT=1, DCC_DOCLING_POLL_RETRIES=1, DCC_DOCLING_MAX_WAIT=30
    )
    started = time.monotonic()
    with pytest.raises(Exception, match=r"no answer from .*/v1/status/poll/t1 within 1s"):
        loader(module, path, stub).load()
    assert time.monotonic() - started < 10
    assert Stub.polls == 2, "one repeat after the first timeout"


def test_one_or_two_gateway_errors_in_a_poll_are_repeated(stub, tmp_path, monkeypatch):
    Stub.flaky_left = 2
    module, path = installed(monkeypatch, tmp_path)
    assert len(loader(module, path, stub).load()) == 2


def test_a_gateway_error_on_the_result_is_repeated_too(stub, tmp_path, monkeypatch):
    Stub.flaky_result_left = 2
    module, path = installed(monkeypatch, tmp_path)
    assert len(loader(module, path, stub).load()) == 2 and Stub.flaky_result_left == 0


def test_more_gateway_errors_than_retries_fail_like_upstream(stub, tmp_path, monkeypatch):
    Stub.flaky_left = 5
    module, path = installed(monkeypatch, tmp_path, DCC_DOCLING_POLL_RETRIES=2)
    with pytest.raises(Exception, match="Bad Gateway"):
        loader(module, path, stub).load()
    assert Stub.flaky_left == 2, "three polls: the first and two repeats"


def test_other_loaders_of_the_module_keep_the_real_requests(stub, tmp_path, monkeypatch):
    module, path = installed(monkeypatch, tmp_path)
    assert isinstance(module.requests, dl.Bounded)
    # outside DoclingLoader.load no timeout is added and the real call is made
    seen = {}
    real_get = requests.get
    monkeypatch.setattr(requests, "get", lambda url, **kw: seen.update(kw) or real_get(url, **kw))
    assert loader(module, path, stub).other_loader_call().json() == {"other": True}
    assert "timeout" not in seen


def test_every_request_of_load_carries_connect_and_read_timeouts(stub, tmp_path, monkeypatch):
    module, path = installed(monkeypatch, tmp_path, DCC_DOCLING_CONNECT_TIMEOUT=7, DCC_DOCLING_REQUEST_TIMEOUT=50)
    timeouts = []
    for name in ("get", "post"):
        real = getattr(requests, name)
        monkeypatch.setattr(
            requests, name, lambda url, _real=real, **kw: timeouts.append(kw.get("timeout")) or _real(url, **kw)
        )
    loader(module, path, stub).load()
    assert len(timeouts) == 3 and all(t[0] == 7 and 1 <= t[1] <= 50 for t in timeouts)


def test_install_refuses_when_upstream_moved():
    module = types.ModuleType("m")
    with pytest.raises(RuntimeError, match=r"DoclingLoader\.load"):
        dl.install_docling_limits_hook(module)
