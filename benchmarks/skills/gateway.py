# ruff: noqa: C901  (server handler and CLI entry points are long but flat)
"""A model gateway between Open WebUI and the model: it records every request Open WebUI
sends, and either forwards it to the real endpoint or answers it itself.

* `proxy`: forwards to an OpenAI-compatible endpoint (the real Gemma) and streams the
  answer back. What reached the model (system prompt, tool list, sizes) is what the
  checks read, so a live run shows exactly what Open WebUI put into the request.
* `ideal` / `lazy`: a scripted stand-in for the model, used by the smoke run to prove the
  harness, the checks and the report without an endpoint. `ideal` follows each scenario's
  script (loads the skill, pages, greps ...), `lazy` never calls a tool.

Not a benchmark result of any model: mock runs only show that the machinery works.
"""

import html
import json
import os
import re
import threading
import time
import urllib.request
import uuid
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Proxy env may be set around the gateway (prod provides HTTP(S)_PROXY through the deployment); the model
# endpoint is on the local Docker network and must be reached directly.
NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
MENTION = re.compile(r"<\$[a-z0-9_-]+(?:\|[^>]*)?>")


@dataclass
class Context:
    """What a scripted model sees of one request."""

    system: str
    user: str  # the last user message
    tools: list  # tool names offered
    calls: list = field(default_factory=list)  # [(name, args dict, result text)] since the last user message
    tool_choice: str = ""  # "none" on Open WebUI's final-answer request (tool-call limit reached)
    messages: list = field(default_factory=list)  # the request's messages, as sent


def _text(content) -> str:
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content or ""


# Open WebUI 0.13.4 puts the lists it used to add to the system prompt (available skills, attached knowledge, memories)
# and the full text of activated skills into the tool history as hidden calls after the last user message, and only
# when they changed (`hidden_tool_result`, `preload_skills`). They are context, not the model's own calls. Their ids are
# `output_id("fc")` = "fc_" + 24 hex characters; a model's call carries the id its server made up.
HIDDEN_TOOLS = ("list_available_skills", "list_attached_knowledge", "recall_memories", "view_skill")
HIDDEN_ID = re.compile(r"^fc_[0-9a-f]{24}$")


def is_hidden_call(call: dict) -> bool:
    return (call.get("function") or {}).get("name") in HIDDEN_TOOLS and bool(HIDDEN_ID.match(str(call.get("id"))))


def context_of(body: dict) -> Context:
    """What a model sees of the request. The results of the calls Open WebUI added itself (`is_hidden_call`) count as
    system text, and the calls are not among `calls`."""
    messages = body.get("messages") or []
    last_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=-1)
    results = {m.get("tool_call_id"): _text(m.get("content")) for m in messages if m.get("role") == "tool"}
    hidden = [c.get("id") for m in messages[last_user + 1 :] for c in m.get("tool_calls") or [] if is_hidden_call(c)]
    system = "\n\n".join(
        [_text(m.get("content")) for m in messages if m.get("role") == "system"]
        + [results[i] for i in hidden if results.get(i)]
    )
    calls = []
    for m in messages[last_user + 1 :]:
        for call in m.get("tool_calls") or []:
            if call.get("id") in hidden:
                continue
            fn = call.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {}
            calls.append((fn.get("name"), args, results.get(call.get("id"), "")))
    tools = [(t.get("function") or {}).get("name") for t in body.get("tools") or []]
    choice = body.get("tool_choice")
    choice = choice if isinstance(choice, str) else ""
    user = _text(messages[last_user].get("content")) if last_user >= 0 else ""
    return Context(system, user, tools, calls, choice, messages)


def has_tool_results(body: dict) -> bool:
    return any(m.get("role") == "tool" for m in body.get("messages") or [])


def without_tools(body: dict, names) -> dict:
    """body with the named tools removed from its tool list (the A/B arm that does not offer them)."""
    if not names or not body.get("tools"):
        return body
    return {**body, "tools": [t for t in body["tools"] if (t.get("function") or {}).get("name") not in names]}


def with_system_suffix(body: dict, suffix: str) -> dict:
    """body with suffix appended to its system message when it offers execute_code.

    Production runs the code interpreter in Pyodide, and Open WebUI then appends the Pyodide prompt to the system
    message (utils/middleware.py, native function calling). The stand-in engine here is Jupyter, which gets no such
    prompt, so the runner hands the gateway the prompt the image would carry."""
    names = {(t.get("function") or {}).get("name") for t in body.get("tools") or []}
    if not suffix or "execute_code" not in names:
        return body
    messages = [dict(m) for m in body.get("messages") or []]
    for m in messages:
        if m.get("role") == "system":
            m["content"] = f"{_text(m.get('content'))}\n{suffix}"
            break
    else:
        messages.insert(0, {"role": "system", "content": suffix})
    return {**body, "messages": messages}


def summarize(body: dict) -> dict:
    ctx = context_of(body)
    tools = body.get("tools") or []
    return {
        "time": time.time(),
        "model": body.get("model"),
        "system": ctx.system,
        "user": ctx.user,
        "tools": ctx.tools,
        "tools_chars": len(json.dumps(tools, ensure_ascii=False)),
        "tool_specs": {(t.get("function") or {}).get("name"): len(json.dumps(t, ensure_ascii=False)) for t in tools},
        "messages_chars": len(json.dumps(body.get("messages") or [], ensure_ascii=False)),
        "tool_results": len(ctx.calls),
        "tool_choice": ctx.tool_choice,
        "messages_n": len(body.get("messages") or []),
        # assistant messages that carry their earlier reasoning back to the model (0.13.5, vLLM provider type: `reasoning`)
        "reasoning_in_history": sum(
            1
            for m in body.get("messages") or []
            if m.get("role") == "assistant" and (m.get("reasoning") or m.get("reasoning_content"))
        ),
        # the message list in one line each (role, and the tools a message calls): shows what Open WebUI added
        "shape": [
            m.get("role", "?")
            + (
                ":" + ",".join((c.get("function") or {}).get("name", "?") for c in m["tool_calls"])
                if m.get("tool_calls")
                else ""
            )
            for m in body.get("messages") or []
        ],
    }


def _md_table(rows: list[list[str]]) -> list[str]:
    """Render a 2D table as GitHub-flavoured Markdown rows, matching Docling output."""
    if not rows:
        return []
    width = max(len(r) for r in rows)
    clean = [[c.replace("|", "\\|").strip() for c in r] + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(clean[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
    lines.extend("| " + " | ".join(r) + " |" for r in clean[1:])
    return lines


def office_text(data: bytes) -> str:
    """Markdown stand-in for Docling on Office Open XML uploads: headings and Markdown tables
    for .docx and .pptx, one line per row with cell values for .xlsx."""
    import io
    import xml.etree.ElementTree as ET
    import zipfile

    out: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        if "xl/workbook.xml" in names:
            shared = []
            if "xl/sharedStrings.xml" in names:
                xml = z.read("xl/sharedStrings.xml").decode("utf-8", "replace")
                shared = [
                    "".join(re.findall(r"<t(?: [^>]*)?>([^<]*)</t>", si))
                    for si in re.findall(r"<si>(.*?)</si>", xml, re.S)
                ]
            for name in sorted(n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)):
                xml = z.read(name).decode("utf-8", "replace")
                for row in re.findall(r"<row[^>]*>(.*?)</row>", xml, re.S):
                    cells = []
                    for attrs, body in re.findall(r"<c([^>]*)>(.*?)</c>", row, re.S):
                        v = re.search(r"<v>([^<]*)</v>", body)
                        inline = re.search(r"<is><t(?: [^>]*)?>([^<]*)</t></is>", body)
                        if inline:
                            cells.append(html.unescape(inline.group(1)))
                        elif v:
                            cells.append(shared[int(v.group(1))] if 't="s"' in attrs else v.group(1))
                    out.append(" | ".join(cells))
            return "\n".join(out)
        if "word/document.xml" in names:
            raw = z.read("word/document.xml")
            try:
                root = ET.fromstring(raw)  # noqa: S314 - local benchmark fixture zip
            except ET.ParseError:
                xml = raw.decode("utf-8", "replace")
                for para in re.split(r"</w:p>", xml):
                    runs = re.findall(r"<w:t(?: [^>]*)?>([^<]*)</w:t>", para)
                    if "".join(runs).strip():
                        out.append(html.unescape("".join(runs)))
                return "\n".join(out)
            w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
            body = root.find(f"{w}body")
            for child in body if body is not None else ():
                if child.tag == f"{w}p":
                    txt = "".join(t.text or "" for t in child.iter(f"{w}t")).strip()
                    if not txt:
                        continue
                    style_el = child.find(f"{w}pPr/{w}pStyle")
                    style = (style_el.get(f"{w}val") or "") if style_el is not None else ""
                    m = re.search(r"(?:heading|überschrift)\s*(\d)", style, re.I)
                    out.append(f"{'#' * int(m.group(1))} {txt}" if m else txt)
                elif child.tag == f"{w}tbl":
                    rows = [
                        [
                            " ".join(
                                "".join(t.text or "" for t in p.iter(f"{w}t")).strip() for p in tc.iter(f"{w}p")
                            ).strip()
                            for tc in tr.findall(f"{w}tc")
                        ]
                        for tr in child.findall(f"{w}tr")
                    ]
                    out.extend(_md_table([r for r in rows if any(r)]))
            return "\n".join(out)
        slides = sorted((int(m.group(1)), n) for n in names if (m := re.fullmatch(r"ppt/slides/slide(\d+)\.xml", n)))
        if slides:
            a = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
            for num, name in slides:
                out.append(f"## Folie {num}")
                root = ET.fromstring(z.read(name))  # noqa: S314 - local benchmark fixture zip
                table_paras = set()
                for tbl in root.iter(f"{a}tbl"):
                    rows = []
                    for tr in tbl.findall(f"{a}tr"):
                        row = []
                        for tc in tr.findall(f"{a}tc"):
                            ps = list(tc.iter(f"{a}p"))
                            table_paras.update(ps)
                            row.append(
                                " ".join("".join(t.text or "" for t in p.iter(f"{a}t")).strip() for p in ps).strip()
                            )
                        if any(row):
                            rows.append(row)
                    out.extend(_md_table(rows))
                for p in root.iter(f"{a}p"):
                    if p in table_paras:
                        continue
                    txt = "".join(t.text or "" for t in p.iter(f"{a}t")).strip()
                    if txt:
                        out.append(txt)
            return "\n".join(out)
    return "\n".join(out)


UPLOADS = os.environ.get("GATEWAY_UPLOADS", "/mnt/uploads")


def extract_text(data: bytes, content_type: str = "") -> str:
    """Text of an uploaded file for the extractor stand-in: Office Open XML, or a PDF through pypdf when present."""
    if data[:5] == b"%PDF-":
        import io as _io
        import sys as _sys

        _sys.path.append("/pylibs")
        from pypdf import PdfReader

        return "\n".join(page.extract_text() or "" for page in PdfReader(_io.BytesIO(data)).pages)
    return office_text(data)


def start_jupyter_standin(port: int = 8888) -> None:
    """The little of Jupyter's kernel API that Open WebUI's code interpreter (engine jupyter) uses.

    Code runs in a fresh Python process in UPLOADS, with pandas, pypdf and openpyxl on the path when /pylibs
    is mounted. Pyodide in the browser has a different package set; this stands in for it headlessly.
    """
    import asyncio
    import sys

    from aiohttp import web

    async def create(_request):
        return web.json_response({"id": uuid.uuid4().hex})

    async def delete(_request):
        return web.Response(status=204)

    async def channels(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for msg in ws:
            data = json.loads(msg.data)
            if data["header"]["msg_type"] != "execute_request":
                continue
            parent = {"msg_id": data["header"]["msg_id"]}

            async def send(msg_type, content, parent=parent):
                await ws.send_str(json.dumps({"parent_header": parent, "msg_type": msg_type, "content": content}))

            os.makedirs(UPLOADS, exist_ok=True)
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                data["content"]["code"],
                cwd=UPLOADS,
                env={**os.environ, "PYTHONPATH": "/pylibs"},
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                out, err = await asyncio.wait_for(proc.communicate(), 60)
            except TimeoutError:
                proc.kill()
                out, err = b"", b"Execution timed out."
            if out:
                await send("stream", {"name": "stdout", "text": out.decode("utf-8", "replace")})
            if err:
                await send("stream", {"name": "stderr", "text": err.decode("utf-8", "replace")})
            await send("status", {"execution_state": "idle"})
        return ws

    async def serve():
        app = web.Application()
        app.router.add_post("/api/kernels", create)
        app.router.add_delete("/api/kernels/{kid}", delete)
        app.router.add_get("/api/kernels/{kid}/channels", channels)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", port).start()  # noqa: S104
        await asyncio.Event().wait()

    threading.Thread(target=lambda: asyncio.run(serve()), daemon=True).start()


def sse(chunks: list) -> bytes:
    return b"".join(b"data: " + json.dumps(c).encode() + b"\n\n" for c in chunks) + b"data: [DONE]\n\n"


def reply_chunks(model: str, step) -> list:
    """OpenAI streaming chunks for ("text", str) or ("call", name, args)."""
    base = {
        "id": "chatcmpl-" + uuid.uuid4().hex[:12],
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
    }

    def chunk(delta, finish=None):
        return {**base, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}

    usage = {**base, "choices": [], "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}
    if step[0] == "call":
        call = {"index": 0, "id": "call_" + uuid.uuid4().hex[:8], "type": "function"}
        call["function"] = {"name": step[1], "arguments": json.dumps(step[2], ensure_ascii=False)}
        return [chunk({"role": "assistant", "content": None, "tool_calls": [call]}), chunk({}, "tool_calls"), usage]
    return [chunk({"role": "assistant", "content": step[1]}), chunk({}, "stop"), usage]


def reply_json(model: str, step) -> dict:
    """The non-streaming chat completion for ("text", str) or ("call", name, args)."""
    message = {"role": "assistant", "content": step[1] if step[0] == "text" else None}
    if step[0] == "call":
        message["tool_calls"] = [
            {
                "id": "call_" + uuid.uuid4().hex[:8],
                "type": "function",
                "function": {"name": step[1], "arguments": json.dumps(step[2], ensure_ascii=False)},
            }
        ]
    return {
        "id": "chatcmpl-" + uuid.uuid4().hex[:12],
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "message": message, "finish_reason": "stop" if step[0] == "text" else "tool_calls"}],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


class Gateway:
    def __init__(self, model: str, upstream: str = "", key: str = "", mode: str = "proxy", scripts=None):
        self.model, self.upstream, self.key, self.mode = model, upstream.rstrip("/"), key, mode
        self.scripts = scripts or []  # [(prompt, function(Context) -> step)]
        self.log: list = []
        self.drop_tools: set = set()  # tool names removed from every request (A/B arm without a tool)
        self.system_suffix = ""  # appended to the system message of requests that offer execute_code
        self.lock = threading.Lock()
        self.server: ThreadingHTTPServer | None = None

    def step(self, body: dict):
        ctx = context_of(body)
        if self.mode == "lazy":
            return ("text", "Dazu kann ich nichts Genaues sagen.")
        plain = MENTION.sub("", ctx.user)
        for prompt, script in self.scripts:
            if prompt in plain:
                return script(ctx)
        return ("text", "Verstanden.")

    def serve(self, port: int) -> None:
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _json(self, obj, code=200):
                data = json.dumps(obj, ensure_ascii=False).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path.startswith("/__log"):
                    since = int(self.path.partition("since=")[2] or 0)
                    with gateway.lock:
                        return self._json(gateway.log[since:])
                if self.path.rstrip("/").endswith("/models"):
                    if gateway.mode == "proxy":
                        return self._forward(None, "GET", "/models")
                    return self._json({"object": "list", "data": [{"id": gateway.model, "object": "model"}]})
                self._json({"error": "not found"}, 404)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path.startswith("/__reset"):
                    with gateway.lock:
                        gateway.log.clear()
                    return self._json({"ok": True})
                if self.path.startswith("/__drop"):
                    gateway.drop_tools = set(body.get("tools") or [])
                    return self._json({"ok": True, "drop": sorted(gateway.drop_tools)})
                if self.path.startswith("/__system"):
                    gateway.system_suffix = body.get("suffix") or ""
                    return self._json({"ok": True, "chars": len(gateway.system_suffix)})
                if not self.path.endswith("/chat/completions"):
                    return self._json({"error": "not found"}, 404)
                body = with_system_suffix(without_tools(body, gateway.drop_tools), gateway.system_suffix)
                entry = summarize(body)
                with gateway.lock:
                    gateway.log.append(entry)
                if gateway.mode == "proxy":
                    return self._forward(body, "POST", "/chat/completions", entry)
                if has_tool_results(body) and not body.get("tools"):
                    # what vLLM answers (Open WebUI <= 0.13.3 sent tools=[] on the final-answer request)
                    entry["status"] = 400
                    return self._json({"error": "tool messages without a tool list"}, 400)
                step = gateway.step(body)
                entry["reply"] = step[0] if step[0] == "text" else f"call {step[1]}"
                if body.get("stream") is False:  # background tasks (compaction summary) ask for one JSON answer
                    return self._json(reply_json(body.get("model") or gateway.model, step))
                data = sse(reply_chunks(body.get("model") or gateway.model, step))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_PUT(self):
                """Stand-in for the external document extractor: text of a .docx/.pptx/.xlsx without any library."""
                data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.path.startswith("/__upload/"):
                    root = os.path.realpath(UPLOADS)
                    target = os.path.realpath(os.path.join(root, os.path.basename(self.path)))
                    if not target.startswith(root + os.sep):
                        return self._json({"error": "bad file name"}, 400)
                    os.makedirs(root, exist_ok=True)
                    with open(target, "wb") as f:
                        f.write(data)
                    return self._json({"ok": True})
                if not self.path.rstrip("/").endswith("/process"):
                    return self._json({"error": "not found"}, 404)
                self._json({"page_content": extract_text(data, self.headers.get("Content-Type", "")), "metadata": {}})

            def _forward(self, body, method, path, entry=None):
                req = urllib.request.Request(  # noqa: S310  (configured upstream)
                    gateway.upstream + path,
                    data=json.dumps(body).encode() if body is not None else None,
                    method=method,
                    headers={"Authorization": f"Bearer {gateway.key}", "Content-Type": "application/json"},
                )
                try:
                    resp = NO_PROXY_OPENER.open(req, timeout=900)
                except urllib.error.HTTPError as e:
                    if entry is not None:
                        entry["status"] = e.code
                    return self._json({"error": e.read().decode(errors="replace")}, e.code)
                if entry is not None:
                    entry["status"] = resp.status
                self.send_response(resp.status)
                self.send_header("Content-Type", resp.headers.get("Content-Type", "application/json"))
                self.send_header("Connection", "close")
                self.end_headers()
                while chunk := resp.read(4096):
                    self.wfile.write(chunk)
                    self.wfile.flush()

        self.server = ThreadingHTTPServer(("0.0.0.0", port), Handler)  # noqa: S104  (the container must reach it)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        if self.server:
            self.server.shutdown()


def main() -> None:
    import os

    mode = os.environ.get("GATEWAY_MODE", "lazy")
    scripts = []
    if mode in ("ideal", "sloppy"):
        from benchmarks.skills.scenarios import mock_scripts

        scripts = mock_scripts(mode)
    elif mode == "longchat-mock":  # scripted stand-in for benchmarks/skills/longchat.py (smoke run, no model)
        from benchmarks.skills.longchat import mock_scripts as longchat_scripts

        scripts = longchat_scripts()
    gateway = Gateway(
        os.environ.get("GATEWAY_MODEL", "Gemma/Gemma-4-31B"),
        os.environ.get("GATEWAY_UPSTREAM", ""),
        os.environ.get("GATEWAY_KEY", ""),
        mode,
        scripts,
    )
    gateway.serve(18232)
    start_jupyter_standin()
    print(f"gateway {mode} on 18232", flush=True)
    threading.Event().wait()


if __name__ == "__main__":
    main()
