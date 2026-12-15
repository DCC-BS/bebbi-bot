"""Unit tests for linux_sandbox: the requests the tool sends to the chat page and how it reads the answers.
The browser side (sandbox/web/www/bridge.mjs) is faked: no browser, no VM, no Open WebUI.

Run: uv run pytest tests/seeder/content/test_linux_sandbox_tool.py
"""

import asyncio
import html
import json
import re

from tests.tool_loader import load_tool

tool_module = load_tool("linux_sandbox")
Tools = tool_module.Tools


class _Page:
    """A chat page: records the execute events and answers them with `answers` in turn."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.events: list[dict] = []

    async def __call__(self, event):
        self.events.append(event)
        return self.answers.pop(0)

    def request(self, i: int = -1) -> dict:
        code = self.events[i]["data"]["code"]
        match = re.search(r"const req = (\{.*?\});\n", code)
        assert match, code
        return json.loads(match.group(1))


class _Emitter:
    def __init__(self):
        self.events: list[dict] = []

    async def __call__(self, event):
        self.events.append(event)

    def statuses(self) -> list[str]:
        return [e["data"]["description"] for e in self.events if e["type"] == "status"]


def _run(coro):
    return asyncio.run(coro)


def test_without_a_chat_page_the_model_is_told_why():
    out = _run(Tools().run_command("ls"))
    assert out.startswith("Error:")
    assert "needs an open chat" in out


def test_run_command_sends_the_command_and_formats_the_result():
    page = _Page({"ok": True, "exitCode": 0, "stdout": "hi\n", "stderr": "", "ms": 1200})
    emitter = _Emitter()
    out = _run(Tools().run_command("echo hi", __event_call__=page, __event_emitter__=emitter))

    req = page.request()
    assert page.events[0]["type"] == "execute"
    assert req == {
        "action": "run",
        "command": "echo hi",
        "timeout": 0,
        "maxOutput": 12000,
        "bridge": "/sandbox/bridge.mjs",
    }
    assert out == "exit code: 0\nstdout:\nhi"
    # User-visible status lines are German.
    assert emitter.statuses() == ["Linux-Sandbox: $ echo hi", "Linux-Sandbox: Exit-Code 0 (1.2 s)"]


def test_the_valves_cap_the_time_limit():
    tools = Tools()
    tools.valves.max_timeout_seconds = 30
    page = _Page({"ok": True, "exitCode": 0}, {"ok": True, "exitCode": 0})
    _run(tools.run_command("sleep 1", __event_call__=page))
    assert page.request(0)["timeout"] == 30  # no limit asked: the cap
    _run(tools.run_command("sleep 1", timeout_seconds=600, __event_call__=page))
    assert page.request(1)["timeout"] == 30


def test_a_stopped_command_asks_the_model_to_check_with_the_user():
    page = _Page({"ok": True, "exitCode": None, "signal": "SIGTERM", "stopped": True, "ms": 5000})
    out = _run(Tools().run_command("yes", __event_call__=page))
    assert "The user stopped the command" in out
    assert "killed by signal SIGTERM" in out


def test_an_unexpected_answer_from_the_page_is_an_error():
    page = _Page("nonsense", {"error": "socket closed"})
    assert "unexpected answer from the browser" in _run(Tools().run_command("ls", __event_call__=page))
    assert "no answer from the browser (socket closed)" in _run(Tools().run_command("ls", __event_call__=page))


def test_attached_files_go_to_the_page_once_each():
    files = [
        {"type": "file", "id": "f1", "name": "data.csv"},
        {"type": "file", "url": "f2", "name": "report.pdf"},  # an upload's url is its id
        {"type": "file", "id": "f1", "name": "data.csv"},  # the same file twice
        {"type": "text", "content": "hello", "name": "note.txt"},
        {"type": "image", "url": "data:image/png;base64,AAAA"},
        {"type": "file", "url": "https://example.com/x.pdf"},  # a link, not a file in Open WebUI
    ]
    page = _Page({"ok": True, "exitCode": 0, "uploads": {"copied": [{"path": "uploads/data.csv", "size": 2048}]}})
    out = _run(Tools().run_command("ls uploads", __event_call__=page, __files__=files))

    sent = page.request()["files"]
    assert [f["name"] for f in sent] == ["data.csv", "report.pdf", "note.txt", "image.png"]
    assert sent[1]["id"] == "f2"
    assert sent[2]["text"] == "hello"
    assert sent[3]["dataUrl"].startswith("data:image/png")
    assert out.startswith("The user's attached files were copied into the sandbox: uploads/data.csv (2.0 KB)\n")


def test_start_server_returns_an_escaped_embed_and_the_link():
    page = _Page({
        "ok": True,
        "url": "https://chat.example.ch/sandbox/preview.html#3000/",
        "path": '/"><script>',
        "log": "",
    })
    result = _run(Tools().start_server(3000, "npx vite", __event_call__=page))

    assert page.request()["action"] == "serve"
    embed, text = result
    body = embed.body.decode()
    assert "https://chat.example.ch/sandbox/preview.html#3000/" in text
    assert '"><script>' not in body.split("<script>", 1)[0]  # the path is escaped in the meta tag and the title
    meta = re.search(r'<meta name="linux-sandbox-preview" content="([^"]*)">', body)
    assert meta and json.loads(html.unescape(meta.group(1)))["port"] == 3000
    assert "Vorschau von" in body


def test_start_server_without_a_preview_link_says_why():
    page = _Page({"ok": True, "listening": True, "previewError": "previews are not set up", "log": "ready\n"})
    out = _run(Tools().start_server(8000, "python3 -m http.server", __event_call__=page))
    assert isinstance(out, str)
    assert "the user cannot see it" in out
    assert "previews are not set up" in out


def test_share_file_attaches_the_file_to_the_reply():
    page = _Page({"ok": True, "id": "abc", "name": "result.csv", "size": 10, "contentType": "text/csv"})
    emitter = _Emitter()
    out = _run(Tools().share_file("result.csv", __event_call__=page, __event_emitter__=emitter))

    files = [e for e in emitter.events if e["type"] == "files"]
    assert files[0]["data"]["files"][0]["id"] == "abc"
    assert "[result.csv](/api/v1/files/abc/content?attachment=true)" in out


def test_deleting_the_files_needs_the_users_confirmation():
    # The page answers the confirmation dialog with False: no execute event follows.
    page = _Page(False)
    out = _run(Tools().reset_sandbox(delete_files=True, __event_call__=page))
    assert [e["type"] for e in page.events] == ["confirmation"]
    assert page.events[0]["data"]["title"] == "Linux-Sandbox zurücksetzen?"
    assert "nothing was deleted" in out

    page = _Page(True, {"ok": True, "wiped": True, "ms": 100, "bootMs": 3000})
    out = _run(Tools().reset_sandbox(delete_files=True, __event_call__=page))
    assert page.request()["wipe"] is True
    assert out.startswith("All of the sandbox's files and installed packages were deleted")
