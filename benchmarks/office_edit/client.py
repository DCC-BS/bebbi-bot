"""Talk to Open WebUI the way the browser does: upload a file, send a chat message,
wait for the finished assistant message, download what it attached.

With chat_id and session_id set, Open WebUI runs the native tool loop in the
background and writes every step into the chat; no socket has to be connected.
"""

import json
import mimetypes
import re
import time
import urllib.request
import uuid
from pathlib import Path


class OpenWebUI:
    def __init__(self, base_url: str, token: str, model: str):
        self.base = base_url.rstrip("/")
        self.token = token
        self.model = model

    def _request(self, method, path, body=None, headers=None, raw=False, timeout=900):
        req = urllib.request.Request(self.base + path, data=body, method=method)  # noqa: S310  (configured base URL)
        req.add_header("Authorization", f"Bearer {self.token}")
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        resp = urllib.request.urlopen(req, timeout=timeout)  # noqa: S310
        return resp if raw else json.loads(resp.read())

    def upload(self, path: Path, whole_document: bool = True) -> dict:
        """Upload and wait for processing; whole_document marks it «Gesamtes Dokument verwenden»."""
        boundary = uuid.uuid4().hex
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        body = (
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
                f"Content-Type: {ctype}\r\n\r\n"
            ).encode()
            + path.read_bytes()
            + f"\r\n--{boundary}--\r\n".encode()
        )
        f = self._request("POST", "/api/v1/files/", body, {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        status = None
        for _ in range(180):
            f = self._request("GET", f"/api/v1/files/{f['id']}")
            status = (f.get("data") or {}).get("status")
            if status in ("completed", "failed"):
                break
            time.sleep(1)
        if status != "completed":
            raise RuntimeError(f"processing {path.name} ended with {status}: {(f.get('data') or {}).get('error')}")
        item = {"type": "file", "id": f["id"], "name": f["filename"], "file": f}
        if whole_document:
            item["context"] = "full"
        return item

    def download(self, file_id: str, dest: Path) -> Path:
        dest.write_bytes(self._request("GET", f"/api/v1/files/{file_id}/content", raw=True).read())
        return dest

    def _model_item(self) -> dict:
        return next(m for m in self._request("GET", "/api/models?refresh=true")["data"] if m["id"] == self.model)

    def send(self, text: str, files: list, timeout: int = 900) -> dict:
        """Start a new chat with one user message; return the finished assistant message."""
        model_item = self._model_item()
        user_id, assistant_id = str(uuid.uuid4()), str(uuid.uuid4())
        body = {
            "stream": True,
            "model": self.model,
            "messages": [{"role": "user", "content": text}],
            "files": files,
            # The browser preselects the model's tools and skills.
            "tool_ids": (model_item.get("info", {}).get("meta") or {}).get("toolIds", []),
            # Since Open WebUI 0.12.3 the browser sends the model's skills with each request, and only skills in
            # the request are loaded into the prompt; the server lists the others for view_skill.
            "skill_ids": (model_item.get("info", {}).get("meta") or {}).get("skillIds", []),
            "features": {},
            "variables": {},
            "model_item": model_item,
            "session_id": "benchmark",
            "id": assistant_id,
            "parent_id": None,
            "user_message": {
                "id": user_id,
                "parentId": None,
                "childrenIds": [],
                "role": "user",
                "content": text,
                "files": files,
                "timestamp": int(time.time()),
                "models": [self.model],
            },
            "background_tasks": {"title_generation": False, "tags_generation": False, "follow_up_generation": False},
        }
        started = time.time()
        resp = self._request(
            "POST", "/api/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        chat_id, message = resp.get("chat_id"), {}
        while time.time() - started < timeout:
            time.sleep(3)
            message = self._request("GET", f"/api/v1/chats/{chat_id}")["chat"]["history"]["messages"].get(
                assistant_id, {}
            )
            if message.get("done"):
                break
        message["seconds"] = round(time.time() - started, 1)
        message["chat_id"] = chat_id
        return message


# Context Open WebUI 0.13.4 adds to the tool history itself (utils/middleware.py hidden_tool_result, preload_skills):
# these four tools with an `output_id("fc")` call id. Other hidden tools (search_tools, call_tool) are the model's own.
CONTEXT_TOOLS = ("list_available_skills", "list_attached_knowledge", "recall_memories", "view_skill")
CONTEXT_CALL_ID = re.compile(r"^fc_[0-9a-f]{24}$")


def is_context_call(item: dict) -> bool:
    return item.get("name") in CONTEXT_TOOLS and bool(CONTEXT_CALL_ID.match(str(item.get("call_id"))))


def calls(message: dict) -> list:
    """[(tool name, arguments, result text)] in call order."""
    results = {}
    for item in message.get("output") or []:
        if item.get("type") == "function_call_output":
            out = item.get("output")
            if isinstance(out, list):
                out = "\n".join(part.get("text", "") for part in out if isinstance(part, dict))
            results[item.get("call_id")] = str(out)
    return [
        (item.get("name"), item.get("arguments"), results.get(item.get("call_id"), ""))
        for item in message.get("output") or []
        if item.get("type") == "function_call" and not is_context_call(item)
    ]


def attached(message: dict) -> list:
    return [(f["id"], f.get("name")) for f in message.get("files") or [] if f.get("type") == "file"]
