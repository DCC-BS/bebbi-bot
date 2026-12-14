"""Stands in for api.github.com for the feedback route (docs/feedback.md, ``DCC_FEEDBACK_GITHUB_API``).

Answers the two calls of ``user_feedback.py`` (commit an attachment, create an issue) and keeps what it got:
``GET /requests`` returns the list, ``DELETE /requests`` empties it. An issue whose text contains ``FAIL`` is refused
with 422. Attachment contents are replaced by their length.
"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REQUESTS: list[dict] = []


class Handler(BaseHTTPRequestHandler):
    def _send(self, obj, code=200):
        raw = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self._send(
            REQUESTS if self.path == "/requests" else {"message": "Not Found"}, 200 if self.path == "/requests" else 404
        )

    def do_DELETE(self):
        REQUESTS.clear()
        self._send({})

    def _write(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if "content" in body:
            body["content"] = len(body["content"])
        authorized = (self.headers.get("Authorization") or "").startswith("Bearer ")
        REQUESTS.append({"method": self.command, "path": self.path, "authorized": authorized, "body": body})
        print(self.command, self.path, flush=True)
        if "FAIL" in json.dumps(body):
            self._send({"message": "Validation Failed"}, 422)
        elif "/contents/" in self.path:
            self._send(
                {"content": {"html_url": "https://github.com/stub/blob/main" + self.path.split("/contents", 1)[1]}}, 201
            )
        else:
            self._send({"number": len(REQUESTS)}, 201)

    do_POST = do_PUT = _write

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
