"""Stand-in for the LLM gateway: lists the provider models the seeded base models refer to, and answers a chat
completion with a fixed text after logging the request body (`CHAT-REQUEST <json>`), so a test can read back
what Open WebUI sends to the model.

Scripted for the citation e2e (`e2e.py citations`): a request with tools whose last user message holds
"FETCH <url> ..." answers with one `fetch_webpage` tool call per URL; once the tool results are in, it answers with
a text that cites every `<source id="N">` of them as [N]. `GET /page/<n>` serves a small page to fetch."""

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODELS = {"object": "list", "data": [{"id": i, "object": "model", "owned_by": "stub"} for i in ("Gemma/Gemma-4-31B",)]}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        page = re.fullmatch(r"/page/(\d+)", self.path)
        if page:
            html = (
                f"<html><head><title>Seite {page[1]}</title></head><body><h1>Seite {page[1]}</h1>"
                f"<p>Der Inhalt der Seite {page[1]} ist ein Test.</p></body></html>"
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return
        body = json.dumps(MODELS if self.path.rstrip("/").endswith("/models") else {}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        print("CHAT-REQUEST", raw.decode(errors="replace"), flush=True)
        request = json.loads(raw or b"{}")
        scripted = self._script(request)
        if scripted is not None:
            return self._stream(scripted)
        body = json.dumps({
            "id": "stub",
            "object": "chat.completion",
            "model": "Gemma/Gemma-4-31B",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "stub"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    @staticmethod
    def _script(request: dict):
        """('tool_calls', [url, ...]) or ('content', text) for a scripted request, else None."""
        messages = request.get("messages") or []
        if not (request.get("tools") and request.get("stream") and messages):
            return None
        # What happened since the last user message (Open WebUI may add a call of its own first: list_available_skills).
        start = max(i for i, m in enumerate(messages) if m.get("role") == "user")
        since = messages[start + 1 :]
        user_text = str(messages[start].get("content"))
        fetched = any(
            call.get("function", {}).get("name") == "fetch_webpage" for m in since for call in m.get("tool_calls") or []
        )
        if fetched and since[-1].get("role") == "tool":
            turn = [str(m.get("content")) for m in since if m.get("role") == "tool"]
            ids = sorted({int(n) for text in turn for n in re.findall(r'<source id=\\?"(\d+)\\?"', text)})
            return "content", "Antwort: " + " ".join(f"Aussage [{n}]." for n in ids)
        if not fetched and "FETCH " in user_text and (not since or since[-1].get("role") == "tool"):
            return "tool_calls", re.findall(r"FETCH (\S+)", user_text)
        return None

    def _stream(self, scripted):
        kind, value = scripted
        if kind == "tool_calls":
            delta = {
                "tool_calls": [
                    {
                        "index": i,
                        "id": f"call_{i}",
                        "type": "function",
                        "function": {"name": "fetch_webpage", "arguments": json.dumps({"url": url})},
                    }
                    for i, url in enumerate(value)
                ]
            }
            finish = "tool_calls"
        else:
            delta, finish = {"content": value}, "stop"
        chunks = [
            {
                "id": "stub",
                "object": "chat.completion.chunk",
                "model": "Gemma/Gemma-4-31B",
                "choices": [{"index": 0, "delta": {"role": "assistant", **delta}, "finish_reason": None}],
            },
            {
                "id": "stub",
                "object": "chat.completion.chunk",
                "model": "Gemma/Gemma-4-31B",
                "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
            },
        ]
        payload = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        data = payload.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()  # noqa: S104
