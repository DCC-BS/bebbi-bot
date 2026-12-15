"""The second Firecrawl scrape with waitFor (image/site-packages/firecrawl_wait.py) against a real HTTP stub.

``REQUEST_FIRECRAWL_JSON`` is ``request_firecrawl_json`` of Open WebUI v0.13.5 (retrieval/web/firecrawl.py), verbatim;
the hook must work on it without copying it, and ``tests/e2e/image/pinned_source.py`` fails when the image's function
differs from this copy.
"""

import json
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest
import requests

import firecrawl_wait as fw

REQUEST_FIRECRAWL_JSON = """
def request_firecrawl_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    json: dict[str, Any] | None = None,
    timeout: float | None = None,
    verify: bool = True,
) -> dict[str, Any]:
    last_error = None

    for attempt in range(FIRECRAWL_MAX_RETRIES + 1):
        try:
            response = requests.request(
                method,
                url,
                headers=headers,
                json=json,
                timeout=timeout,
                verify=verify,
            )

            if response.status_code in FIRECRAWL_RETRY_STATUS_CODES and attempt < FIRECRAWL_MAX_RETRIES:
                delay = get_firecrawl_retry_delay(response.headers, attempt)
                log.warning(
                    'Firecrawl %s %s returned HTTP %s; retrying in %.1fs',
                    method,
                    url,
                    response.status_code,
                    delay,
                )
                time.sleep(delay)
                continue

            response.raise_for_status()
            return response.json()
        except (requests.ConnectionError, requests.Timeout) as e:
            last_error = e
            if attempt >= FIRECRAWL_MAX_RETRIES:
                break

            delay = get_firecrawl_retry_delay(None, attempt)
            log.warning('Firecrawl %s %s failed; retrying in %.1fs: %s', method, url, delay, e)
            time.sleep(delay)

    if last_error:
        raise last_error

    raise RuntimeError(f'Firecrawl {method} {url} failed without a response')
"""

# The rest of the module as far as the function needs it; the pauses between upstream's repeats (1 s, 2 s) are 0 here.
SOURCE = (
    "import logging, time\n"
    "from typing import Any\n"
    "log = logging.getLogger('x')\n"
    "FIRECRAWL_RETRY_STATUS_CODES = {429, 500, 502, 503, 504}\n"
    "FIRECRAWL_MAX_RETRIES = 2\n"
    "def get_firecrawl_retry_delay(headers, attempt):\n    return 0.0\n" + REQUEST_FIRECRAWL_JSON
)

PAGE = "https://www.gesetzessammlung.bs.ch/app/de/texts_of_law/772.110"
NO_CONTENT = (500, {"success": False, "code": "SCRAPE_ALL_ENGINES_FAILED", "error": "All scraping engines failed"})
TEXT = (200, {"success": True, "data": {"markdown": "§ 1 Zweck", "metadata": {"title": "SG 772.110"}}})


class Stub(BaseHTTPRequestHandler):
    answers: ClassVar[
        list
    ] = []  # one (status, body) per request, the last one for every further request; "hang": no answer
    seen: ClassVar[list] = []  # (path, JSON body) of every request

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        type(self).seen.append((self.path, body))
        answers = type(self).answers
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if answer == "hang":
            time.sleep(1.5)
            return
        status, payload = answer
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def stub():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Stub.answers, Stub.seen = [TEXT], []
    yield server
    server.shutdown()


def installed(monkeypatch, **env):
    for key, value in env.items():
        monkeypatch.setenv(key, str(value))
    module = types.ModuleType("open_webui.retrieval.web.firecrawl")
    module.requests = requests  # ty: ignore[unresolved-attribute]
    exec(SOURCE, module.__dict__)  # noqa: S102 - upstream's function in its module namespace
    fw.install_firecrawl_wait_hook(module)
    return module


def scrape(module, server, path="/v2/scrape", client_timeout=5.0, **extra):
    """The call of upstream's ``scrape_firecrawl_url``; ``extra`` goes into the scrape request (``timeout`` in ms)."""
    payload = {"url": PAGE, "formats": ["markdown"], "skipTlsVerification": False, "removeBase64Images": True, **extra}
    return module.request_firecrawl_json(
        "POST",
        f"http://127.0.0.1:{server.server_port}{path}",
        headers={"Content-Type": "application/json"},
        json=payload,
        timeout=client_timeout,
        verify=True,
    )


def waits():
    return [body.get("waitFor") for _, body in Stub.seen]


def test_a_page_with_text_is_one_request_without_a_wait(stub, monkeypatch):
    module = installed(monkeypatch)
    assert scrape(module, stub, timeout=45000) == TEXT[1]
    assert waits() == [None]


def test_a_page_without_text_is_scraped_once_more_with_the_wait(stub, monkeypatch):
    Stub.answers = [NO_CONTENT, TEXT]
    module = installed(monkeypatch)
    assert scrape(module, stub)["data"]["markdown"] == "§ 1 Zweck"
    assert waits() == [None, 5000]
    first, second = (body for _, body in Stub.seen)
    assert second == {**first, "waitFor": 5000}, "the same scrape, only the wait is new"


def test_the_wait_comes_from_the_environment_and_stays_within_half_the_timeout(stub, monkeypatch):
    Stub.answers = [NO_CONTENT, TEXT, NO_CONTENT, TEXT, NO_CONTENT, TEXT]
    module = installed(monkeypatch, DCC_FIRECRAWL_WAIT_FOR_MS=8000)
    scrape(module, stub, timeout=45000)
    scrape(module, stub, timeout=10000)  # Firecrawl answers 400 to a waitFor above timeout / 2
    monkeypatch.setenv("DCC_FIRECRAWL_WAIT_FOR_MS", "900000")
    scrape(module, stub)
    assert waits() == [None, 8000, None, 5000, None, 60000]


def test_a_page_that_stays_empty_ends_after_the_second_scrape(stub, monkeypatch):
    Stub.answers = [NO_CONTENT]
    module = installed(monkeypatch)
    with pytest.raises(fw.FirecrawlNoContentError, match=rf"no text at {PAGE}, also not after waiting 5000 ms"):
        scrape(module, stub)
    assert waits() == [None, 5000], "upstream alone sends the identical request three times"


def test_a_wait_of_zero_only_stops_the_repeats(stub, monkeypatch):
    Stub.answers = [NO_CONTENT]
    module = installed(monkeypatch, DCC_FIRECRAWL_WAIT_FOR_MS=0)
    with pytest.raises(fw.FirecrawlNoContentError, match=rf"no text at {PAGE} \(SCRAPE_ALL_ENGINES_FAILED\)"):
        scrape(module, stub)
    assert waits() == [None]


@pytest.mark.parametrize(
    "answer",
    [
        (500, {"success": False, "code": "SCRAPE_SSL_ERROR", "error": "certificate"}),
        (500, b"<html>Internal Server Error</html>"),
        (500, [1, 2]),
        (503, {"success": False, "code": "SCRAPE_ALL_ENGINES_FAILED"}),
    ],
)
def test_other_errors_are_repeated_as_upstream_does(stub, monkeypatch, answer):
    Stub.answers = [answer]
    module = installed(monkeypatch)
    with pytest.raises(requests.HTTPError, match=str(answer[0])):
        scrape(module, stub)
    assert waits() == [None, None, None]


def test_a_gateway_error_before_the_answer_is_still_repeated(stub, monkeypatch):
    Stub.answers = [(503, {}), NO_CONTENT, (502, {}), TEXT]
    module = installed(monkeypatch)
    assert scrape(module, stub) == TEXT[1]
    assert waits() == [None, None, 5000, 5000]


def test_no_answer_to_the_scrape_with_the_wait_is_not_repeated(stub, monkeypatch):
    Stub.answers = [NO_CONTENT, "hang"]
    module = installed(monkeypatch)
    with pytest.raises(fw.FirecrawlNoContentError, match=r"did not answer in time .* waitFor=5000 ms") as raised:
        scrape(module, stub, client_timeout=0.3)
    assert isinstance(raised.value.__cause__, requests.Timeout)
    assert waits() == [None, 5000]


def test_no_answer_to_the_first_scrape_is_repeated_as_upstream_does(stub, monkeypatch):
    Stub.answers = ["hang"]
    module = installed(monkeypatch)
    with pytest.raises(requests.Timeout):
        scrape(module, stub, client_timeout=0.3)
    assert waits() == [None, None, None]


@pytest.mark.parametrize("extra", [{"waitFor": 1000}, {"actions": [{"type": "wait", "milliseconds": 500}]}])
def test_a_scrape_that_brings_its_own_wait_is_left_alone(stub, monkeypatch, extra):
    Stub.answers = [NO_CONTENT]
    module = installed(monkeypatch)
    with pytest.raises(requests.HTTPError):
        scrape(module, stub, **extra)
    assert len(Stub.seen) == 3 and all(body == Stub.seen[0][1] for _, body in Stub.seen)


def test_search_is_left_alone(stub, monkeypatch):
    Stub.answers = [NO_CONTENT]
    module = installed(monkeypatch)
    with pytest.raises(requests.HTTPError):
        scrape(module, stub, path="/v2/search")
    assert waits() == [None, None, None]


def test_the_shim_acts_only_while_a_scrape_runs(stub, monkeypatch):
    Stub.answers = [NO_CONTENT]
    module = installed(monkeypatch)
    assert isinstance(module.requests, fw.Watched)
    with pytest.raises(fw.FirecrawlNoContentError):
        scrape(module, stub)
    assert getattr(fw._active, "attempt", None) is None
    # another caller of the module's `requests` gets the answer, not our signal
    response = module.requests.request("POST", f"http://127.0.0.1:{stub.server_port}/v2/scrape", json={}, timeout=5)
    assert response.status_code == 500 and fw.found_no_content(response)


def test_install_refuses_when_upstream_moved():
    module = types.ModuleType("m")
    with pytest.raises(RuntimeError, match="request_firecrawl_json"):
        fw.install_firecrawl_wait_hook(module)
