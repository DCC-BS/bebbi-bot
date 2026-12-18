"""
title: Linux-Sandbox
description: Führt Befehle in einer Linux-VM aus, die im Browser der nutzenden Person läuft (unkernel). Die Befehle laufen nie auf dem Server.
author: DCC Data Competence Center
version: 0.9.0
license: MIT
required_open_webui_version: 0.13.5
requires_env: LINUX_SANDBOX_ENABLED
"""

# How it works (docs/linux-sandbox.md): Open WebUI's "execute" event runs a
# script in the user's open chat page and sends its return value back to this
# tool. The script imports the sandbox bridge from Open WebUI's own origin
# (/sandbox/bridge.mjs: the gateway routes /sandbox to the sandbox-web service,
# sandbox/web/ in this repository), which boots one unkernel VM per tab on its
# first command and runs the commands in it.
#
# Seeded only on a stage whose seeder Job sets LINUX_SANDBOX_ENABLED (the
# deployment's linuxSandbox.enabled), so the tool never exists without the
# services behind /sandbox/. User-visible text (status lines, the confirmation
# dialog, the preview embed) is German; what the model reads stays English.

import asyncio
import hashlib
import html
import json
import time
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

EventCall = Callable[[dict], Awaitable[Any]] | None
ChatFiles = list | None
EventEmitter = Callable[[dict], Awaitable[None]] | None

# The script for the chat page: the body of an async function. It never
# throws: when the script throws, Open WebUI's page does not answer at all
# and the tool call would hang. __REQ__ is replaced by the request as JSON
# (json.dumps escapes everything that is not ASCII, so it is a safe JS literal).
_SCRIPT = """
const req = __REQ__;
try {
	const bridge = await import(new URL(req.bridge, location.origin).href);
	return await bridge.handle(req);
} catch (e) {
	return { ok: false, error: "the Linux sandbox could not start: " + String((e && e.message) || e) };
}
"""


class Tools:
    class Valves(BaseModel):
        bridge_path: str = Field(
            default="/sandbox/bridge.mjs",
            description="Where the chat page loads the sandbox bridge from: a path on Open WebUI's own origin.",
        )
        default_timeout_seconds: int = Field(
            default=0,
            description="Time limit of a command when the model gives none. 0: none (the user can stop a "
            "command with ■ on the sandbox badge).",
        )
        max_timeout_seconds: int = Field(
            default=0, description="The longest time a command may run, whatever the model asks. 0: no cap."
        )
        max_output_chars: int = Field(
            default=12000,
            description="Longer output is cut to its beginning and end before the model sees it.",
        )
        boot_allowance_seconds: int = Field(
            default=300,
            description="Extra time a call may take while the tab boots the VM (the first call in a tab).",
        )
        server_start_seconds: int = Field(
            default=240,
            description="How long start_server waits for the server to listen on its port.",
        )
        preview_in_chat: bool = Field(
            default=True,
            description="start_server also shows the preview in the chat, live (served by the chat tab, "
            "like the link). Off: only the link.",
        )

    def __init__(self):
        self.valves = self.Valves()

    async def run_command(
        self,
        command: str,
        timeout_seconds: int = 0,
        __event_call__: EventCall = None,
        __event_emitter__: EventEmitter = None,
        __files__: ChatFiles = None,
    ) -> str:
        """
        Run a bash command in the user's Linux sandbox and return its exit code and output.
        Use it to run code, compute, test and inspect files instead of guessing results.
        The sandbox is a Debian 13 (aarch64) VM that runs in the user's browser. Commands
        start in ~/work, and files persist between commands and chats. sudo works without
        a password. Available: python3 with numpy and pip, node with npm, git, ripgrep (rg),
        fdfind, jq, sqlite3, bc, file, tree, patch, make and the usual coreutils.
        Packages can be installed: `sudo apt-get install -y NAME`, `pip install NAME`,
        `npm install NAME`, and `git clone` works for public repositories on github.com,
        gitlab.com and codeberg.org (read-only: no push). Files can be downloaded from
        raw.githubusercontent.com and codeload.github.com (so `npx nuxi init` and similar
        templates work). Other websites and APIs are not reachable, except any that the
        system prompt names. The CPU is emulated, so heavy work and big installs are slow
        (a command may take as long as it needs). Run servers with start_server, not here:
        a command that never ends blocks the chat until the user stops it. The first call in a browser tab
        boots the VM. Files the user attaches to the chat are copied into ~/work/uploads/;
        give the user a result file with share_file.
        :param command: The bash command line to run, e.g. "python3 main.py" or "ls -la". Multi-line scripts work.
        :param timeout_seconds: An optional time limit in seconds. Default: none, the command runs until it ends.
        :return: The exit code, stdout and stderr.
        """
        secs = timeout_seconds if timeout_seconds and timeout_seconds > 0 else self.valves.default_timeout_seconds
        secs = max(0, int(secs or 0))  # 0: no limit
        cap = max(0, int(self.valves.max_timeout_seconds or 0))
        if cap:
            secs = min(secs, cap) if secs else cap
        first_line = command.strip().splitlines()[0] if command.strip() else ""
        await _status(__event_emitter__, f"Linux-Sandbox: $ {_short(first_line)}", done=False)
        r = await self._call(
            __event_call__,
            {"action": "run", "command": command, "timeout": secs, "maxOutput": self.valves.max_output_chars},
            secs,
            __files__,
        )
        if not r.get("ok"):
            await _status(__event_emitter__, "Linux-Sandbox: fehlgeschlagen", done=True)
            return f"Error: {r.get('error', 'unknown error')}"
        how = "von Ihnen gestoppt" if r.get("stopped") else f"Exit-Code {r.get('exitCode')}"
        await _status(__event_emitter__, f"Linux-Sandbox: {how} ({_seconds(r.get('ms'))})", done=True)
        return _uploads_note(r) + _format_run(r, secs)

    async def write_file(
        self,
        path: str,
        content: str,
        __event_call__: EventCall = None,
        __event_emitter__: EventEmitter = None,
        __files__: ChatFiles = None,
    ) -> str:
        """
        Write a text file in the user's Linux sandbox, creating missing directories, and
        replacing the file if it exists. Use it for scripts, code and data instead of
        shell heredocs, then run them with run_command.
        :param path: The file's path: relative to ~/work (where commands start), or absolute.
        :param content: The complete content of the file.
        :return: What was written.
        """
        await _status(__event_emitter__, f"Linux-Sandbox: schreibe {_short(path)}", done=False)
        r = await self._call(__event_call__, {"action": "write", "path": path, "content": content}, 60, __files__)
        if not r.get("ok"):
            await _status(__event_emitter__, "Linux-Sandbox: fehlgeschlagen", done=True)
            return f"Error: {r.get('error', 'unknown error')}"
        await _status(__event_emitter__, f"Linux-Sandbox: {_short(path)} geschrieben", done=True)
        return _uploads_note(r) + f"Wrote {r.get('bytes')} bytes to {path}."

    async def start_server(
        self,
        port: int,
        command: str = "",
        path: str = "/",
        __event_call__: EventCall = None,
        __event_emitter__: EventEmitter = None,
        __files__: ChatFiles = None,
    ) -> str | tuple:
        """
        Start a web server in the user's Linux sandbox in the background (a web app's dev
        server, say) and show the user the app: a live preview appears in the chat, and a
        link opens it in a browser tab. Starting the same port again stops the previous
        server first. The server must listen on 127.0.0.1 or 0.0.0.0 at `port`, e.g.
        `cd my-app && npx nuxi dev --host 0.0.0.0 --port 3000`, `npx vite --host --port 5173`,
        `python3 -m http.server 8000 -d site`. Leave command empty to show a server that
        already runs again. Dev servers' hot reload works: after you edit files, the open
        preview updates. Servers on other ports keep running; the preview may show only the
        port started last, so for a frontend with a separate backend start the backend first
        and the frontend last: the page's requests to http://localhost:<backend port> reach
        the backend.
        The preview loads only from the app's own server: a Content Security Policy blocks
        every other origin, and the sandbox reaches no CDN. Never link scripts, styles or
        fonts from CDNs (unpkg, jsDelivr, cdnjs, esm.sh, Google Fonts), not even as a first
        try: `npm install` the libraries and serve them yourself, bundled (Vite) or copied
        from node_modules into the served directory and linked with relative paths.
        :param port: The TCP port the server listens on, e.g. 3000.
        :param command: The bash command that starts the server (runs in ~/work), or "" for a server that already runs.
        :param path: The page to open first, e.g. "/" or "/about".
        :return: Whether the server listens, the preview link and the end of its log.
        """
        what = f"starte einen Server auf Port {port}" if command.strip() else f"Vorschau von Port {port}"
        await _status(__event_emitter__, f"Linux-Sandbox: {what}", done=False)
        wait = self.valves.server_start_seconds
        r = await self._call(
            __event_call__,
            {"action": "serve", "command": command, "port": port, "path": path or "/", "wait": wait},
            wait + 60,
            __files__,
        )
        if not r.get("ok"):
            await _status(__event_emitter__, "Linux-Sandbox: fehlgeschlagen", done=True)
            return f"Error: {r.get('error', 'unknown error')}"
        log = (r.get("log") or "").rstrip("\n")
        tail = (
            f"\nThe end of the server's log ({r.get('logFile')}):\n{log}" if log else "\n(The server's log is empty.)"
        )
        tail += ("\n" + _uploads_note(r).rstrip("\n")) if r.get("uploads") else ""
        if r.get("url"):
            await _status(__event_emitter__, f"Linux-Sandbox: Vorschau von Port {port} bereit", done=True)
            if not self.valves.preview_in_chat:
                return (
                    f"The server listens on port {port}. Preview link for the user: {r['url']}\n"
                    "Give the user this link as a markdown link. The preview runs in their browser, served "
                    "by the sandbox in this chat tab, so it works while this chat stays open. The first "
                    "load of a dev server can take a while." + tail
                )
            text = (
                f"The server listens on port {port}. The user now sees the app live in the chat (a "
                f"preview under this tool call). Also give them this link, as a markdown link, to open it "
                f"in a browser tab: {r['url']}\n"
                "The preview runs in their browser, served by the sandbox in this chat tab, so it works "
                "while this chat stays open. The first load of a dev server can take a while." + tail
            )
            embed = _preview_embed(port, r.get("path") or path or "/")
            return HTMLResponse(content=embed, headers={"Content-Disposition": "inline"}), text
        await _status(__event_emitter__, "Linux-Sandbox: der Server ist nicht bereit", done=True)
        if r.get("listening"):
            return (
                f"The server listens on port {port} in the sandbox, but the user cannot see it: the preview "
                f"could not be set up ({r.get('previewError')}). Tell the user that, briefly. Do not give "
                f"them a link: addresses like http://localhost:{port} exist only inside the sandbox and do "
                "not open in their browser." + tail
            )
        if r.get("exited"):
            return f"The server stopped before it listened on port {port}. Fix the problem and start it again." + tail
        if not r.get("started"):
            return f"Nothing listens on port {port}. Start the server with a command." + tail
        return (
            f"Nothing listens on port {port} after {wait} s, but the command still runs. Check its log "
            "(run_command) and call start_server again with an empty command to get the link once it listens." + tail
        )

    async def share_file(
        self,
        path: str,
        __event_call__: EventCall = None,
        __event_emitter__: EventEmitter = None,
        __files__: ChatFiles = None,
    ) -> str:
        """
        Give the user a file from the sandbox as a download: a result, a chart, a report, a
        converted file, or a whole project directory (sent as .tar.gz, without node_modules).
        The file is saved in Open WebUI and attached to your reply (images are shown in it),
        so the user can download it. Use it whenever the user wants a file, instead of
        printing its content. Files the user attached to the chat are in ~/work/uploads/.
        :param path: The file or directory: relative to ~/work, or absolute.
        :return: The shared file's name, size and download link.
        """
        await _status(__event_emitter__, f"Linux-Sandbox: teile {_short(path)}", done=False)
        r = await self._call(__event_call__, {"action": "share", "path": path}, 600, __files__)
        if not r.get("ok"):
            await _status(__event_emitter__, "Linux-Sandbox: fehlgeschlagen", done=True)
            return f"Error: {r.get('error', 'unknown error')}"
        file_id, name, size = r["id"], r.get("name") or "file", r.get("size") or 0
        content_type = r.get("contentType") or "application/octet-stream"
        url = f"/api/v1/files/{file_id}/content"
        is_image = content_type.startswith("image/")
        if __event_emitter__:
            item = (
                {"type": "image", "url": url, "name": name}
                if is_image
                else {
                    "type": "file",
                    "id": file_id,
                    "url": file_id,
                    "name": name,
                    "size": size,
                    "content_type": content_type,
                    "status": "uploaded",
                    "file": r.get("file"),
                }
            )
            await __event_emitter__({"type": "files", "data": {"files": [item]}})
        await _status(__event_emitter__, f"Linux-Sandbox: {_short(name)} geteilt", done=True)
        return _uploads_note(r) + (
            f"Shared {path} with the user as {name} ({_size(size)}). It is attached to your reply"
            + (" and shown there" if is_image else "")
            + f". A download link, if you want to mention it: [{name}]({url}?attachment=true)"
        )

    async def reset_sandbox(
        self,
        delete_files: bool = False,
        __event_call__: EventCall = None,
        __event_emitter__: EventEmitter = None,
        __files__: ChatFiles = None,
    ) -> str:
        """
        Restart the Linux sandbox: stop every process and server in it and boot it again.
        Use it when the sandbox hangs, runs out of memory or is in a bad state, or the user
        asks for a restart or reset. Files and installed packages are kept. With
        delete_files, all of the sandbox's files and installed packages are deleted as well
        (a clean image); the user is asked to confirm that first, so use it only when the
        user wants a clean sandbox.
        :param delete_files: Also delete all files and installed packages (the user is asked first).
        :return: What was reset, and how long the boot took.
        """
        if delete_files:
            if __event_call__ is None:
                return "Error: deleting the sandbox's files needs the user's confirmation, and this call has no browser session."
            try:
                confirmed = await asyncio.wait_for(
                    __event_call__({
                        "type": "confirmation",
                        "data": {
                            "title": "Linux-Sandbox zurücksetzen?",
                            "message": "Das Modell möchte alle Dateien und installierten Pakete in Ihrer "
                            "Linux-Sandbox (in diesem Browser) löschen und sie neu starten. "
                            "Das lässt sich nicht rückgängig machen. Möchten Sie eine Datei behalten, laden Sie "
                            "sie zuerst über 📁 am Sandbox-Symbol herunter.",
                        },
                    }),
                    timeout=600,
                )
            except TimeoutError:
                confirmed = False
            if confirmed is not True and not (isinstance(confirmed, dict) and confirmed.get("confirmed")):
                await _status(__event_emitter__, "Linux-Sandbox: Zurücksetzen abgelehnt", done=True)
                return "The user did not confirm: nothing was deleted, and the sandbox was not reset."
        await _status(
            __event_emitter__,
            "Linux-Sandbox: lösche die Dateien und starte neu" if delete_files else "Linux-Sandbox: starte neu",
            done=False,
        )
        r = await self._call(__event_call__, {"action": "reset", "wipe": bool(delete_files)}, 300, __files__)
        if not r.get("ok"):
            await _status(__event_emitter__, "Linux-Sandbox: Zurücksetzen fehlgeschlagen", done=True)
            return f"Error: {r.get('error', 'unknown error')}"
        await _status(
            __event_emitter__,
            f"Linux-Sandbox: {'zurückgesetzt' if r.get('wiped') else 'neu gestartet'} ({_seconds(r.get('ms'))})",
            done=True,
        )
        what = (
            "All of the sandbox's files and installed packages were deleted, and it booted from a clean image"
            if r.get("wiped")
            else "The sandbox was restarted: every process and server in it stopped (start servers again with "
            "start_server); files and installed packages were kept"
        )
        note = (
            ""
            if r.get("persistent", True)
            else (" Its files are not saved: another browser tab of this user has the sandbox's disk open.")
        )
        return _uploads_note(r) + f"{what} (the boot took {_seconds(r.get('bootMs'))}).{note}"

    async def _call(self, event_call: EventCall, req: dict, secs: int, files: ChatFiles = None) -> dict:
        if event_call is None:
            return {
                "ok": False,
                "error": "the Linux sandbox runs in the user's browser and needs an open chat (this call has no browser session)",
            }
        chat_files = _chat_files(files)
        if chat_files:
            req = {**req, "files": chat_files}
        script = _SCRIPT.replace("__REQ__", json.dumps({**req, "bridge": self.valves.bridge_path}))
        # secs 0: a command without a limit, so no limit on the answer either.
        limit = secs + self.valves.boot_allowance_seconds + 60 if secs else None
        try:
            r = await asyncio.wait_for(event_call({"type": "execute", "data": {"code": script}}), timeout=limit)
        except TimeoutError:
            return {"ok": False, "error": f"the browser did not answer within {limit} s"}
        if isinstance(r, dict) and "ok" in r:
            return r
        if isinstance(r, dict) and r.get("error"):
            return {"ok": False, "error": f"no answer from the browser ({r['error']})"}
        return {"ok": False, "error": f"unexpected answer from the browser: {str(r)[:300]}"}


def _format_run(r: dict, secs: int) -> str:
    lines = []
    if r.get("stopped"):
        lines.append(
            f"The user stopped the command after {_seconds(r.get('ms'))} (■ on the sandbox badge). "
            "Ask them before running it again."
        )
    elif r.get("timedOut"):
        lines.append(
            f"The command hit its time limit of {secs} s and was stopped. Run it again without "
            "timeout_seconds to let it finish."
        )
    code = r.get("exitCode")
    lines.append(f"exit code: {code}" if code is not None else f"killed by signal {r.get('signal')}")
    out, err = r.get("stdout") or "", r.get("stderr") or ""
    if out:
        lines.append("stdout:\n" + out.rstrip("\n"))
    if err:
        lines.append("stderr:\n" + err.rstrip("\n"))
    if not out and not err:
        lines.append("(no output)")
    if r.get("truncated"):
        lines.append("(output was cut; write it to a file and look at parts of it, e.g. with head, tail or rg)")
    if r.get("persistent") is False:
        lines.append("(note: the sandbox's files are not saved in this tab, because another tab is using them)")
    return "\n".join(lines)


def _chat_files(files: ChatFiles) -> list:
    """The chat's attached files as the bridge wants them: {id, name} for files in
    Open WebUI's store (the page fetches them), {id, name, text} or {id, name, dataUrl}
    for a temporary chat's."""
    out, seen = [], set()
    for f in files or []:
        if not isinstance(f, dict):
            continue
        inner = f.get("file") if isinstance(f.get("file"), dict) else {}
        kind = f.get("type") or "file"
        name = f.get("name") or inner.get("filename") or (inner.get("meta") or {}).get("name")
        url = str(f.get("url") or "")
        fid = str(f.get("id") or inner.get("id") or "")
        if not fid and kind in ("file", "image") and url and not any(c in url for c in "/:?#"):
            fid = url  # an uploaded file's url is its id
        item = None
        if kind == "text" and isinstance(f.get("content"), str):
            item = {
                "id": fid or hashlib.sha256(f["content"].encode()).hexdigest(),
                "name": name or "file.txt",
                "text": f["content"],
            }
        elif url.startswith("data:") and len(url) <= 8_000_000:
            ext = url[5:].split(";", 1)[0].split("/")[-1] or "bin"
            item = {
                "id": fid or hashlib.sha256(url.encode()).hexdigest(),
                "name": name or f"image.{ext}",
                "dataUrl": url,
            }
        elif fid and kind in ("file", "image") and not fid.startswith(("http://", "https://", "data:")):
            item = {"id": fid, "name": name or fid}
        if item and item["id"] not in seen:
            seen.add(item["id"])
            out.append(item)
    return out


def _uploads_note(r: dict) -> str:
    u = r.get("uploads") or {}
    lines = []
    if u.get("copied"):
        lines.append(
            "The user's attached files were copied into the sandbox: "
            + ", ".join(f"{c['path']} ({_size(c.get('size'))})" for c in u["copied"])
        )
    for f in u.get("failed") or []:
        lines.append(f"Could not copy {f.get('name')} into the sandbox: {f.get('error')}")
    return "\n".join(lines) + "\n" if lines else ""


def _size(n: Any) -> str:
    if not isinstance(n, (int, float)):
        return "?"
    if n < 1024:
        return f"{int(n)} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


# start_server's embed: what Open WebUI shows in the chat, in a sandboxed
# iframe of an opaque origin. It only asks the chat page for the preview of
# its port; the page (sandbox/www/preview-host.mjs), if its tab serves that
# port, loads the preview page (/sandbox/preview.html) into this iframe in
# its place. Otherwise (an old chat, a reloaded tab) it says why there is
# nothing to see. Kept as Open WebUI stores it, with the chat.
_PREVIEW_EMBED = """<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="linux-sandbox-preview" content="__DATA__">
<title>Sandbox-Vorschau</title>
<style>
html { color-scheme: dark; background: #0d1117 }
body { margin: 0; padding: 12px 14px; display: flex; gap: 12px; align-items: center;
  font: 13px/1.45 system-ui, sans-serif; color: #e6edf3 }
.i { flex: none; padding: 3px 7px; border-radius: 6px; background: #21262d; color: #7ee787;
  font: 600 12px ui-monospace, SFMono-Regular, Menlo, monospace }
.t { flex: 1; min-width: 0 }
.s { color: #8b949e }
button { flex: none; padding: 4px 10px; border: 1px solid #30363d; border-radius: 6px;
  color: inherit; background: #21262d; font: inherit; cursor: pointer }
button:hover { background: #30363d }
</style>
</head>
<body>
<span class="i">&gt;_</span>
<div class="t"><b>Vorschau von __WHERE__</b>
<div class="s" id="s">Bereitgestellt von der Linux-Sandbox in diesem Chat-Tab. Wird geladen…</div></div>
<button id="b" type="button" hidden>Hier anzeigen</button>
<script>
(() => {
  const T = "linux-sandbox-preview";
  const OFF = "Läuft hier nicht: Die Vorschau kommt von der Linux-Sandbox im Browser-Tab, der den Server "
    + "gestartet hat, solange dieser Tab offen bleibt. Bitten Sie das Modell, den Server erneut zu starten.";
  const s = document.getElementById("s"), b = document.getElementById("b");
  let answered = false, tries = 0;
  const size = () => parent.postMessage({ type: "iframe:height", height: Math.ceil(document.body.getBoundingClientRect().height) }, "*");
  const ask = (force) => parent.postMessage({ type: T, force }, "*");
  const show = (text, button) => { s.textContent = text; b.hidden = !button; size(); };
  addEventListener("message", (e) => {
    if (e.source !== parent || !e.data) return;
    if (e.data.type === T + ":hello") ask(false);
    else if (e.data.type === T + ":state") {
      answered = true;
      if (e.data.state === "newer") show("Die Vorschau dieses Servers läuft in einer anderen Antwort dieses Chats.", true);
      else if (e.data.state === "other") show("Jetzt wird ein anderer Server der Sandbox gezeigt: Diese Adresse zeigt jeweils "
        + "nur einen. Bitten Sie das Modell, diesen wieder anzuzeigen.", false);
      else show(OFF, false);
    }
  });
  b.addEventListener("click", () => ask(true));
  size();
  (function retry() {
    if (answered) return;
    if (tries++ < 5) { ask(false); setTimeout(retry, 500 * tries); } else show(OFF, false);
  })();
})();
</script>
</body>
</html>
"""


def _preview_embed(port: int, path: str) -> str:
    path = str(path or "/").split("#", 1)[0].strip() or "/"
    if not path.startswith("/"):
        path = "/" + path
    data = json.dumps({"port": int(port), "path": path, "ts": int(time.time() * 1000)})
    return _PREVIEW_EMBED.replace("__DATA__", html.escape(data)).replace(
        "__WHERE__", html.escape(f":{port}{path if path != '/' else ''}")
    )


async def _status(emitter: EventEmitter, description: str, done: bool) -> None:
    if emitter:
        await emitter({"type": "status", "data": {"description": description, "done": done}})


def _short(text: str, n: int = 60) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def _seconds(ms: Any) -> str:
    return f"{ms / 1000:.1f} s" if isinstance(ms, (int, float)) else "?"
