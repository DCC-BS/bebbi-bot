// SPDX-License-Identifier: MIT
// The preview page (preview.html#<port><path>): the app in the sandboxed iframe.
"use strict";
(() => {
	const frame = document.getElementById("app");
	const portEl = document.getElementById("port");
	const pathEl = document.getElementById("path");
	const tabEl = document.getElementById("tab");
	// In the chat (an embed): a link to the same preview in a tab of its own.
	const embedded = window.parent !== window;
	const scheme = self.SANDBOX_PREVIEW_SCHEME || "https";
	const host = self.SANDBOX_PREVIEW_HOST;
	// One preview origin for this chat's host name (SANDBOX_PREVIEW_ORIGINS):
	// it shows the port the chat tab started last. Without SANDBOX_PREVIEW_HOST,
	// the first entry, whatever its host name (as preview-host.mjs).
	const singles = String(self.SANDBOX_PREVIEW_ORIGINS ?? "").split(/\s+/).filter(Boolean)
		.map((o) => { try { return new URL(o); } catch { return null; } })
		.filter(Boolean);
	const single = (singles.find((u) => u.hostname === location.hostname) ?? (host ? null : singles[0]))?.origin ?? "";

	function fail(msg) {
		frame.remove();
		const p = document.createElement("p");
		p.className = "error";
		p.textContent = msg;
		document.body.append(p);
	}

	function target() {
		const m = /^#(\d{1,5})(\/[^#]*)?$/.exec(location.hash);
		// Port 0: whatever the single preview origin shows (a top-level visit sent here by sw.js).
		if (!m || Number(m[1]) > 65535 || (Number(m[1]) < 1 && !single)) return null;
		return { port: Number(m[1]), path: m[2] || "/" };
	}

	function load() {
		const t = target();
		if (!host && !single) return fail("Previews are not set up on this server (SANDBOX_PREVIEW_HOST).");
		if (!t) return fail("No preview here: the address should end in #<port>/<path>, e.g. #3000/.");
		const port = t.port ? `:${t.port}` : "";
		document.title = `Sandbox preview ${port}${t.path === "/" ? "" : t.path}`.trim();
		portEl.textContent = port;
		pathEl.value = t.path;
		frame.src = single ? `${single}${t.path}` : `${scheme}://p${t.port}.${host}${t.path}`;
		if (embedded) {
			tabEl.href = `${location.pathname}#${t.port}${t.path}`;
			tabEl.hidden = false;
		}
	}

	document.getElementById("nav").addEventListener("submit", (e) => {
		e.preventDefault();
		const t = target();
		if (!t) return;
		let path = pathEl.value.trim() || "/";
		if (!path.startsWith("/")) path = `/${path}`;
		location.hash = `#${t.port}${path}`; // hashchange loads it
	});
	document.getElementById("reload").addEventListener("click", () => {
		frame.src = "about:blank";
		setTimeout(load, 0);
	});
	addEventListener("hashchange", load);
	load();
})();
