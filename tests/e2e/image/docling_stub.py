import json
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TASKS = {}
LOG = []


class H(BaseHTTPRequestHandler):
    def _send(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        print("POST", self.path, len(raw), flush=True)
        if self.path.endswith("/convert/file/async"):
            tid = str(uuid.uuid4())
            TASKS[tid] = 0
            self._send({"task_id": tid, "task_status": "pending"})
        else:
            self._send({}, 404)

    def do_GET(self):
        print("GET", self.path, flush=True)
        if "/v1/status/poll/" in self.path:
            tid = self.path.rsplit("/", 1)[1].split("?")[0]
            TASKS[tid] += 1
            self._send({"task_id": tid, "task_status": "success" if TASKS[tid] >= 2 else "started"})
        elif "/v1/result/" in self.path:
            self._send({
                "status": "success",
                "document": {
                    "md_content": "# Tabelle\n\n| Jahr | Wert |\n|---|---|\n| 2024 | 4711 |\n\nDocling-Stub Inhalt: Leerwohnungsziffer 0.8 Prozent.",
                    "json_content": {},
                },
                "errors": [],
            })
        else:
            self._send({"ok": True})


ThreadingHTTPServer(("0.0.0.0", 5001), H).serve_forever()
