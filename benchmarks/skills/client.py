"""Open WebUI client for the skills benchmark: the office_edit client plus what skills need
(skill ids in the request, several users, admin setup calls)."""

import datetime
import json
import time
import urllib.error
import urllib.request
import uuid

from benchmarks.office_edit.client import OpenWebUI, attached, calls

__all__ = ["Client", "attached", "calls", "normalized_calls"]


def browser_variables(name: str, email: str) -> dict:
    """The prompt variables the browser sends with every message (src/lib/utils getPromptVariables)."""
    from zoneinfo import ZoneInfo

    now = datetime.datetime.now(ZoneInfo("Europe/Zurich"))
    return {
        "{{USER_NAME}}": name,
        "{{USER_EMAIL}}": email or "Unknown",
        "{{USER_LOCATION}}": "Unknown",
        "{{CURRENT_DATETIME}}": now.strftime("%Y-%m-%d %H:%M:%S"),
        "{{CURRENT_DATE}}": now.strftime("%Y-%m-%d"),
        "{{CURRENT_TIME}}": now.strftime("%H:%M:%S"),
        "{{CURRENT_WEEKDAY}}": now.strftime("%A"),
        "{{CURRENT_TIMEZONE}}": "Europe/Zurich",
        "{{USER_LANGUAGE}}": "de-CH",
    }


class Client(OpenWebUI):
    def api(self, method: str, path: str, body=None, ok_codes=()):
        """JSON call; HTTP errors in ok_codes return None instead of raising."""
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        try:
            return self._request(method, path, data, headers)
        except urllib.error.HTTPError as e:
            if e.code in ok_codes:
                return None
            raise RuntimeError(f"{method} {path} -> {e.code}: {e.read().decode(errors='replace')[:400]}") from e

    def _whoami(self) -> tuple:
        if not hasattr(self, "_me"):
            me = self.api("GET", "/api/v1/auths/")
            self._me = (me.get("name", ""), me.get("email", ""))
        return self._me

    def model_item(self, model: str) -> dict:
        return next(m for m in self.api("GET", "/api/models?refresh=true")["data"] if m["id"] == model)

    def send_chat(
        self,
        text: str,
        files=(),
        model: str | None = None,
        skill_ids=None,
        tool_ids=None,
        features=None,
        timeout=300,
        params=None,
    ) -> dict:
        """One new chat with one user message, the way the browser sends it.

        The browser preselects the model's tools and skills and sends them with the request;
        skill_ids/tool_ids = None does the same, a list overrides (picked skills). Features start from the
        model's defaultFeatureIds, as in the browser.
        """
        model = model or self.model
        item = self.model_item(model)
        meta = (item.get("info") or {}).get("meta") or {}
        tool_ids = meta.get("toolIds", []) if tool_ids is None else tool_ids
        skill_ids = meta.get("skillIds", []) if skill_ids is None else skill_ids
        features = {
            **dict.fromkeys(meta.get("defaultFeatureIds", []), True),
            **(features or {}),
        }  # switched on by default
        files = list(files)
        user_id, assistant_id = str(uuid.uuid4()), str(uuid.uuid4())
        body = {
            "stream": True,
            "model": model,
            "messages": [{"role": "user", "content": text}],
            "files": files,
            "tool_ids": tool_ids,
            "skill_ids": skill_ids,
            "features": features,
            **({"params": params} if params else {}),
            "variables": browser_variables(*self._whoami()),
            "model_item": item,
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
                "models": [model],
            },
            "background_tasks": {"title_generation": False, "tags_generation": False, "follow_up_generation": False},
        }
        started = time.time()
        resp = self.api("POST", "/api/chat/completions", body)
        chat_id, message = resp.get("chat_id"), {}
        while time.time() - started < timeout:
            time.sleep(1)
            message = self.api("GET", f"/api/v1/chats/{chat_id}")["chat"]["history"]["messages"].get(assistant_id, {})
            if message.get("done") or asked_user(message):
                break
        message["seconds"] = round(time.time() - started, 1)
        message["chat_id"] = chat_id
        message["timed_out"] = not (message.get("done") or asked_user(message))
        return message


def asked_user(message: dict) -> bool:
    """The model has a pending ask_user call. It waits for an answer from the browser that a headless run never
    gives (timeout_ms, 2 minutes); the question is what the run measures, so it stops waiting there.
    A call that failed validation is `completed` with an error: the model retries, so that one does not count."""
    return any(
        item.get("type") == "function_call" and item.get("name") == "ask_user" and item.get("status") == "pending"
        for item in message.get("output") or []
    )


def normalized_calls(trace: list) -> list:
    """The trace with `call_tool(tool_name, params)` unwrapped into a call of the named tool.

    Tool search makes the model call deferred tools through call_tool; the checks care which tool ran.
    """
    out = []
    for name, args, result in trace:
        if name == "tool:call_tool":  # Open WebUI also records the dispatcher call; the unwrapped call follows it
            continue
        if name == "call_tool":
            try:
                parsed = json.loads(args) if isinstance(args, str) else (args or {})
                inner = parsed.get("tool_name")
                params = parsed.get("params")
                params = json.loads(params) if isinstance(params, str) else (params or {})
                out.append((inner, json.dumps(params, ensure_ascii=False), result))
                continue
            except (ValueError, AttributeError):
                pass
        out.append((name, args, result))
    return out
