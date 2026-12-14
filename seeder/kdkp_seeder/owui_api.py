"""Open WebUI's REST API for the seeder Jobs: the admin key, authenticated requests and the health wait.

Standard library only, like seed.py.
"""

import json
import os
import re
import time
import urllib.error
import urllib.request

BASE = os.environ.get("OWUI_BASE_URL", "http://open-webui").rstrip("/")
KEY = os.environ.get("OWUI_API_KEY", "").strip()
TIMEOUT = int(os.environ.get("WAIT_TIMEOUT", "180"))

# A request that failed on the way (timeout, connection refused or reset) or got 502/503/504 from the ingress or
# a restarting pod is sent again, at most RETRIES times, RETRY_DELAY seconds apart, doubling: about 3 s in all.
RETRIES = 2
RETRY_DELAY = 1.0
RETRY_STATUS = frozenset({502, 503, 504})
# Only requests that do the same when sent twice. GET, PUT, DELETE (a repeated delete answers 404, which the
# janitor takes as "gone"); POST only to these paths: updates and config writes that set a whole state. Never
# create (a second resource or a 400) or toggle (flips back).
IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "PUT", "DELETE"})
IDEMPOTENT_POST = re.compile(
    r"(/update|/valves/update|/models/model/delete)(\?.*)?$"
    r"|^/api/v1/configs/[a-z_]+$"
    r"|^/api/v1/(chats/config|users/default/permissions|auths/admin/config)$"
)


def retryable(method, path):
    """Whether sending this request twice does no harm (see IDEMPOTENT_POST). Pure."""
    method = method.upper()
    return method in IDEMPOTENT_METHODS or (method == "POST" and bool(IDEMPOTENT_POST.search(path)))


def _transient(error):
    """A failure worth one more try: 502/503/504, a timeout, a refused or dropped connection."""
    if isinstance(error, urllib.error.HTTPError):
        return error.code in RETRY_STATUS
    return isinstance(error, (urllib.error.URLError, TimeoutError, ConnectionError))


def call(method, path, body=None, *, timeout=30, idempotent=None):
    """Make an authenticated HTTP request to Open WebUI and return the response.

    `body`, if given, is JSON-encoded and sent with a JSON content type. The
    caller is responsible for closing/reading the returned response object.
    Raises urllib.error.HTTPError on non-2xx status. A retryable() request is sent
    again after a transient failure (_transient), RETRIES times at most.
    """
    data = json.dumps(body).encode() if body is not None else None
    should_retry = retryable(method, path) if idempotent is None else bool(idempotent)
    attempts = 1 + (RETRIES if should_retry else 0)
    for attempt in range(attempts):
        r = urllib.request.Request(BASE + path, data=data, method=method)
        r.add_header("Authorization", "Bearer " + KEY)
        r.add_header("Content-Type", "application/json")
        try:
            return urllib.request.urlopen(r, timeout=timeout)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt + 1 >= attempts or not _transient(e):
                raise
            delay = RETRY_DELAY * 2**attempt
            print(f"{method} {path.split('?')[0]}: {e}; again in {delay:g}s", flush=True)
            if isinstance(e, urllib.error.HTTPError):
                e.close()
            time.sleep(delay)
    raise AssertionError("unreachable")


def request_json(method, path, body=None, *, timeout=30, idempotent=None):
    """Make an authenticated request, close the response, and decode any JSON body."""
    with call(method, path, body, timeout=timeout, idempotent=idempotent) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def get_json(path, absent_codes=(404,)):
    """GET `path` and return the parsed JSON body, or None if the resource is absent.

    Used to probe whether a resource already exists. `absent_codes` is the set of
    statuses that mean "not there" for this endpoint. Other HTTP errors propagate
    so real failures aren't silently treated as "not found".
    """
    try:
        with call("GET", path) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code in absent_codes:
            return None
        raise


def wait_health():
    """Poll Open WebUI's /health until it returns 200 or TIMEOUT elapses.

    Returns True once healthy, False if the deadline passes. Lets the Job start
    before Open WebUI is ready without failing the deploy on a startup race.
    """
    deadline = time.time() + TIMEOUT
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(BASE + "/health", timeout=5) as resp:
                if resp.status == 200:
                    print("open-webui healthy", flush=True)
                    return True
        except Exception as e:
            print("waiting for open-webui:", e, flush=True)
        time.sleep(5)
    return False
