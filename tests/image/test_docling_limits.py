"""Bounds for upstream's DoclingLoader (image/site-packages/docling_limits.py) against a real HTTP stub.

``DOCLING_LOAD`` is ``DoclingLoader.load`` of Open WebUI v0.13.5 (retrieval/loaders/main.py), verbatim; the hook must work
on it without copying it, and ``tests/e2e/image/pinned_source.py`` fails when the image's function differs from this copy.
"""

import json
import socket
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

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
# What the Airlock WAF in front of docling-serve answers instead of the service (uat, 2026-12-07).
WAF_PAGE = "<!DOCTYPE html>\n<html><head><title>Fehler</title></head><body><h1>Statuscode 503</h1>" + "<p>x</p>" * 400
BUSY = (503, WAF_PAGE)


class Stub(BaseHTTPRequestHandler):
    mode = "ok"
    polls = 0
    replies: ClassVar[
        dict
    ] = {}  # request kind -> answers to give first, each (status, body); a str body is sent as HTML
    seen: ClassVar[dict] = {}  # request kind -> number of requests
    uploads: ClassVar[list] = []  # per submit: did the file's bytes arrive
    poll_delay = 0.0
    running = 0  # conversions submitted whose result was not fetched yet
    most_running = 0
    lock = threading.Lock()

    def log_message(self, *args):
        pass

    def reply(self, code, body):
        raw = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html" if isinstance(body, str) else "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def scripted(self, kind):
        type(self).seen[kind] = type(self).seen.get(kind, 0) + 1
        queue = type(self).replies.get(kind)
        if queue:
            self.reply(*queue.pop(0))
            return True
        return False

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        type(self).uploads.append(b"%PDF" in raw)
        if not self.scripted("submit"):
            with self.lock:
                type(self).running += 1
                type(self).most_running = max(self.most_running, self.running)
            self.reply(200, {"task_id": "t1", "task_status": "pending"})

    def do_GET(self):
        if "/v1/status/poll/" in self.path:
            if self.scripted("poll"):
                return None
            type(self).polls += 1
            if self.mode != "ok" and type(self).polls > MAX_POLLS:
                # Bound for a loader without the limit (the hook reverted): an error of another text than the
                # tests expect, after MAX_POLLS * 2 s, instead of a loop that never ends.
                return self.reply(200, {"task_id": "t1", "task_status": "failure"})
            if self.mode == "hang":
                time.sleep(3)
                return
            if self.mode == "stuck":
                return self.reply(200, {"task_id": "t1", "task_status": "started"})
            time.sleep(self.poll_delay)
            return self.reply(200, {"task_id": "t1", "task_status": "success"})
        if "/v1/result/" in self.path:
            if self.scripted("result"):
                return None
            with self.lock:
                type(self).running -= 1
            return self.reply(200, RESULT)
        return self.reply(200, {"other": True})


@pytest.fixture
def stub(tmp_path, monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Stub.mode, Stub.polls, Stub.replies, Stub.seen, Stub.uploads = "ok", 0, {}, {}, []
    Stub.poll_delay, Stub.running, Stub.most_running = 0.0, 0, 0
    monkeypatch.setattr(dl, "RETRY_PAUSE_S", 0.05)
    monkeypatch.setattr(dl, "RETRY_PAUSE_MAX_S", 0.2)
    yield server
    server.shutdown()


def installed(monkeypatch, tmp_path, fast=False, **env):
    for key, value in env.items():
        monkeypatch.setenv(key, str(value))
    module = types.ModuleType("open_webui.retrieval.loaders.main")
    module.requests = requests  # ty: ignore[unresolved-attribute]
    exec(SOURCE, module.__dict__)  # noqa: S102 - upstream's class in its module namespace
    if fast:  # upstream's 2 s between polls
        module.time = types.SimpleNamespace(sleep=lambda _seconds: None)  # ty: ignore[unresolved-attribute]
    dl.install_docling_limits_hook(module)
    path = tmp_path / "t.pdf"
    path.write_bytes(b"%PDF")
    return module, path


def loader(module, path, server):
    return module.DoclingLoader(
        f"http://127.0.0.1:{server.server_port}", file_path=str(path), mime_type="application/pdf"
    )


def error_of(load) -> str:
    with pytest.raises(Exception) as caught:  # upstream's contract is a plain Exception
        load()
    return str(caught.value)


def test_the_normal_path_still_gives_page_numbers(stub, tmp_path, monkeypatch):
    module, path = installed(monkeypatch, tmp_path)
    docs = loader(module, path, stub).load()
    assert [(d.page_content, d.metadata["page"]) for d in docs] == [("Seite eins", 0), ("Seite drei", 2)]


def test_a_conversion_stuck_at_started_fails_within_the_limit(stub, tmp_path, monkeypatch):
    Stub.mode = "stuck"
    module, path = installed(monkeypatch, tmp_path, DCC_DOCLING_MAX_WAIT=1)
    started = time.monotonic()
    with pytest.raises(Exception, match=r"wurde innert 1 s nicht fertig"):
        loader(module, path, stub).load()
    assert time.monotonic() - started < 6


def test_a_poll_that_never_answers_times_out(stub, tmp_path, monkeypatch):
    Stub.mode = "hang"
    module, path = installed(
        monkeypatch, tmp_path, DCC_DOCLING_REQUEST_TIMEOUT=1, DCC_DOCLING_RETRY_WINDOW=2, DCC_DOCLING_MAX_WAIT=30
    )
    started = time.monotonic()
    with pytest.raises(Exception, match=r"hat innert 1 s nicht geantwortet"):
        loader(module, path, stub).load()
    assert time.monotonic() - started < 10
    assert Stub.polls == 2, "one repeat fits into the 2 s after the first poll started"


def test_one_or_two_gateway_errors_in_a_poll_are_repeated(stub, tmp_path, monkeypatch):
    Stub.replies = {"poll": [(502, {"detail": "Bad Gateway"}), BUSY]}
    module, path = installed(monkeypatch, tmp_path, fast=True)
    assert len(loader(module, path, stub).load()) == 2


def test_a_gateway_error_on_the_result_is_repeated_too(stub, tmp_path, monkeypatch):
    Stub.replies = {"result": [(504, {"detail": "Gateway Timeout"}), BUSY]}
    module, path = installed(monkeypatch, tmp_path, fast=True)
    assert len(loader(module, path, stub).load()) == 2 and Stub.seen["result"] == 3


def test_a_gateway_that_is_busy_for_a_while_costs_time_not_the_file(stub, tmp_path, monkeypatch):
    Stub.replies = {"poll": [BUSY] * 9, "result": [BUSY] * 9}
    module, path = installed(monkeypatch, tmp_path, fast=True)
    assert len(loader(module, path, stub).load()) == 2
    assert Stub.seen == {"submit": 1, "poll": 10, "result": 10}


def test_a_request_that_fails_for_longer_than_the_window_ends_with_a_short_german_error(
    stub, tmp_path, monkeypatch, caplog
):
    Stub.replies = {"poll": [BUSY] * 100}
    module, path = installed(monkeypatch, tmp_path, fast=True, DCC_DOCLING_RETRY_WINDOW=1)
    started = time.monotonic()
    error = error_of(loader(module, path, stub).load)
    assert error == (
        "Die Dokumentkonvertierung (Docling) ist überlastet oder nicht erreichbar (HTTP 503). "
        "Bitte die Datei später erneut hochladen."
    )
    assert 0.7 < time.monotonic() - started < 3
    assert 5 < Stub.seen["poll"] < 30, "pauses of 0.05 s growing to 0.2 s for one second"
    assert "the answer starts with '<!DOCTYPE html> <html><head><title>Fehler" in caplog.messages[-1]
    assert len(caplog.messages[-1]) < 300 and all("DOCTYPE" not in line for line in caplog.messages[:-1])


def test_the_wait_limit_ends_the_repeats_and_the_error_names_the_last_answer(stub, tmp_path, monkeypatch):
    Stub.replies = {"poll": [BUSY] * 100}
    module, path = installed(monkeypatch, tmp_path, fast=True, DCC_DOCLING_MAX_WAIT=1)
    started = time.monotonic()
    assert "(HTTP 503)" in error_of(loader(module, path, stub).load)
    assert time.monotonic() - started < 3


def test_no_repeat_with_a_window_of_zero(stub, tmp_path, monkeypatch):
    Stub.replies = {"poll": [BUSY] * 2}
    module, path = installed(monkeypatch, tmp_path, fast=True, DCC_DOCLING_RETRY_WINDOW=0)
    assert "(HTTP 503)" in error_of(loader(module, path, stub).load) and Stub.seen["poll"] == 1


def test_the_pause_doubles_up_to_its_maximum_and_is_shortened_at_random(monkeypatch):
    monkeypatch.setattr(dl.random, "uniform", lambda low, high: high)
    assert [dl.pause_before(n) for n in (1, 2, 3, 4, 5, 6, 5000)] == [3, 6, 12, 24, 30, 30, 30]
    monkeypatch.undo()
    pauses = [dl.pause_before(4) for _ in range(200)]
    assert all(12 <= pause <= 24 for pause in pauses) and len(set(pauses)) > 100


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ((422, {"detail": "Unsupported file format"}), "(HTTP 422 Unprocessable Entity): Unsupported file format"),
        ((403, WAF_PAGE), "(HTTP 403 Forbidden)"),
        ((500, {"detail": "boom " * 200}), "(HTTP 500 Internal Server Error): boom boom"),
    ],
)
def test_an_error_answer_gives_status_and_detail_but_never_the_body(stub, tmp_path, monkeypatch, answer, expected):
    Stub.replies = {"submit": [answer]}
    module, path = installed(monkeypatch, tmp_path)
    error = error_of(loader(module, path, stub).load)
    assert error.startswith("Die Dokumentkonvertierung (Docling) meldet einen Fehler") and expected in error
    assert "<" not in error and len(error) < 320
    assert Stub.seen == {"submit": 1}, "not repeated"


def test_a_result_that_is_not_json_is_asked_for_again(stub, tmp_path, monkeypatch):
    Stub.replies = {"result": [(200, WAF_PAGE)]}
    module, path = installed(monkeypatch, tmp_path, fast=True)
    assert len(loader(module, path, stub).load()) == 2 and Stub.seen["result"] == 2


@pytest.mark.parametrize("body", ["", WAF_PAGE])
def test_answers_that_stay_not_json_end_with_a_text_that_says_so(stub, tmp_path, monkeypatch, body):
    Stub.replies = {"result": [(200, body)] * 100}
    module, path = installed(monkeypatch, tmp_path, fast=True, DCC_DOCLING_RETRY_WINDOW=1)
    error = error_of(loader(module, path, stub).load)
    assert error == (
        "Die Dokumentkonvertierung (Docling) hat eine ungültige Antwort geliefert (kein JSON). "
        "Bitte die Datei später erneut hochladen."
    )


def test_a_gateway_nobody_listens_on_is_named_without_its_address(tmp_path, monkeypatch):
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    module, path = installed(monkeypatch, tmp_path, DCC_DOCLING_RETRY_WINDOW=0)
    load = module.DoclingLoader(f"http://127.0.0.1:{port}", file_path=str(path)).load
    assert (
        error_of(load)
        == "Die Dokumentkonvertierung (Docling) ist nicht erreichbar. Bitte die Datei später erneut hochladen."
    )


def test_a_submit_the_gateway_refuses_with_503_is_repeated_with_the_whole_file(stub, tmp_path, monkeypatch):
    Stub.replies = {"submit": [BUSY] * 3}
    module, path = installed(monkeypatch, tmp_path, fast=True)
    assert len(loader(module, path, stub).load()) == 2
    assert Stub.uploads == [True] * 4, "requests reads the file to its end; every repeat must carry it again"


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ((502, WAF_PAGE), "(HTTP 502)"),
        ((504, {"detail": "Gateway Timeout"}), "(HTTP 504)"),
        ((200, WAF_PAGE), "(kein JSON)"),
    ],
)
def test_a_submit_that_may_have_started_a_conversion_is_not_repeated(stub, tmp_path, monkeypatch, answer, expected):
    Stub.replies = {"submit": [answer]}
    module, path = installed(monkeypatch, tmp_path, fast=True)
    assert expected in error_of(loader(module, path, stub).load)
    assert Stub.seen == {"submit": 1}


def failing_post(monkeypatch, error, times):
    """``requests.post`` reads the file as the real one does and raises ``error`` for the first ``times`` calls."""
    real_post, positions = requests.post, []

    def post(url, **kwargs):
        handle = kwargs["files"]["files"][1]
        positions.append(handle.tell())
        if len(positions) <= times:
            handle.read()
            raise error
        return real_post(url, **kwargs)

    monkeypatch.setattr(requests, "post", post)
    return positions


def test_a_submit_that_cannot_connect_is_repeated(stub, tmp_path, monkeypatch):
    module, path = installed(monkeypatch, tmp_path, fast=True)
    positions = failing_post(monkeypatch, requests.exceptions.ConnectionError("refused"), times=2)
    assert len(loader(module, path, stub).load()) == 2
    assert positions == [0, 0, 0] and Stub.uploads == [True]


def test_a_submit_that_got_no_answer_in_time_is_not_repeated(stub, tmp_path, monkeypatch):
    module, path = installed(monkeypatch, tmp_path, fast=True)
    positions = failing_post(monkeypatch, requests.exceptions.ReadTimeout("slow"), times=5)
    assert "nicht geantwortet" in error_of(loader(module, path, stub).load)
    assert positions == [0] and Stub.seen == {}


def test_a_submit_whose_file_cannot_be_put_back_is_not_repeated():
    assert dl.file_positions({"files": ("t.pdf", object(), "application/pdf")}) is None
    assert dl.rewind(None) is False
    assert dl.rewind(dl.file_positions(None)) is True, "a request without files"


def at_once(loads) -> list:
    """Run the loads in threads; each one's documents or its error text."""
    outcomes: list = [None] * len(loads)

    def run(index, load):
        try:
            outcomes[index] = load()
        except Exception as error:
            outcomes[index] = str(error)

    threads = [threading.Thread(target=run, args=item) for item in enumerate(loads)]
    for thread in threads:
        thread.start()
        time.sleep(0.02)
    for thread in threads:
        thread.join(timeout=30)
    return outcomes


@pytest.mark.parametrize("cap", [None, 2])
def test_the_cap_bounds_the_conversions_one_process_has_at_docling(stub, tmp_path, monkeypatch, cap):
    Stub.poll_delay = 0.3
    env = {} if cap is None else {"DCC_DOCLING_MAX_CONCURRENT": cap}
    module, path = installed(monkeypatch, tmp_path, fast=True, **env)
    outcomes = at_once([loader(module, path, stub).load for _ in range(6)])
    assert all(isinstance(outcome, list) and len(outcome) == 2 for outcome in outcomes), outcomes
    if cap is None:
        assert Stub.most_running > 2, "without DCC_DOCLING_MAX_CONCURRENT there is no cap"
    else:
        assert Stub.most_running == cap


def test_a_file_that_gets_no_slot_within_the_wait_limit_is_not_sent(stub, tmp_path, monkeypatch):
    Stub.mode = "stuck"
    module, path = installed(monkeypatch, tmp_path, DCC_DOCLING_MAX_CONCURRENT=1, DCC_DOCLING_MAX_WAIT=1)
    first, second = at_once([loader(module, path, stub).load for _ in range(2)])
    assert "wurde innert 1 s nicht fertig" in first
    assert second == (
        "Die Dokumentkonvertierung (Docling) ist ausgelastet: innert 1 s wurde kein Platz frei. "
        "Bitte die Datei später erneut hochladen."
    )
    assert Stub.uploads == [True], "only the first file reached Docling"


def test_a_load_that_fails_gives_its_slot_back(stub, tmp_path, monkeypatch):
    Stub.replies = {"submit": [(422, {"detail": "Unsupported file format"})]}
    module, path = installed(monkeypatch, tmp_path, fast=True, DCC_DOCLING_MAX_CONCURRENT=1)
    assert "HTTP 422" in error_of(loader(module, path, stub).load)
    assert len(loader(module, path, stub).load()) == 2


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
