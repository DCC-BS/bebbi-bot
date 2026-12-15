// SPDX-License-Identifier: MIT
// The relay: a hidden iframe of a preview origin (p<port>.<host>) in the chat
// tab, put there by the bridge (sandbox/www/preview-host.mjs) into its holder
// frame (/sandbox/relays.html, the chat origin). It registers
// this origin's service worker (sw.js) and links it and the preview
// documents' WebSockets (ws.js) to the chat page, which runs the sandbox:
//
//   service worker --(MessagePort)--> relay --(postMessage + the port)--> chat page
//   ws.js in a preview --(BroadcastChannel)--> relay --(postMessage)--> chat page, and back
//
// Several chat tabs may hold a relay of the same origin; the one whose page
// last claimed it (the last that started the port's server) is the owner and
// the only one that passes things on. The chat origin is one of
// SANDBOX_CHAT_ORIGIN, named by the page in this relay's #fragment: only that
// page gets messages and is listened to (it posts from the chat page itself,
// the holder's parent).
"use strict";
(() => {
	const CHATS = String(self.SANDBOX_CHAT_ORIGIN ?? "").split(/\s+/).filter(Boolean);
	let CHAT = "";
	try { CHAT = decodeURIComponent(location.hash.slice(1)); } catch { /* a bad fragment */ }
	if (!CHAT && CHATS.length === 1) CHAT = CHATS[0];
	if (window.parent === window || !CHATS.includes(CHAT)) {
		document.title = "Not a preview";
		return;
	}
	// To the chat page itself (the holder's parent), so that what it gets (a request's
	// ArrayBuffer) belongs to its own realm. In a holder-less page, parent.parent is parent.
	const up = (m, transfer = []) => parent.parent.postMessage(m, CHAT, transfer);
	const id = crypto.randomUUID();
	let owner = false;
	let releaseOwner = null;

	// The relays of this origin in other tabs: a new owner tells the others.
	const relays = new BroadcastChannel("kw-preview-relays");
	relays.onmessage = (e) => { if (e.data?.t === "claimed" && e.data.id !== id && owner) disown(); };

	function claim() {
		if (owner) return;
		owner = true;
		relays.postMessage({ t: "claimed", id });
		// Held while this relay serves the port: ws.js ends its sockets when it is gone.
		navigator.locks?.request("kw-preview-owner", { steal: true }, () => new Promise((r) => { releaseOwner = r; })).catch(() => {});
	}
	function disown() {
		owner = false;
		releaseOwner?.();
		releaseOwner = null;
		up({ t: "disowned" });
	}

	// Requests from the service worker.
	navigator.serviceWorker.addEventListener("message", (e) => {
		const d = e.data, port = e.ports[0];
		if (owner && port && d?.t === "kw-fetch") up(d, [port]);
	});
	navigator.serviceWorker.startMessages();

	// WebSockets of the preview documents.
	const ws = new BroadcastChannel("kw-preview-ws");
	ws.onmessage = (e) => {
		const m = e.data;
		if (!owner || !m || typeof m.id !== "string") return;
		// The document holds this lock while its socket lives: granted here once it is gone.
		if (m.t === "ws-open") navigator.locks?.request(`kw-ws-${m.id}`, () => up({ t: "ws-gone", id: m.id })).catch(() => {});
		up({ t: "ws", m });
	};

	addEventListener("message", (e) => {
		if (e.origin !== CHAT || (e.source !== parent && e.source !== parent.parent)) return;
		const d = e.data;
		if (d?.t === "ws" && d.m) ws.postMessage(d.m);
		else if (d?.t === "claim") claim();
	});

	navigator.serviceWorker.register("/__sandbox/sw.js", { scope: "/", updateViaCache: "none" })
		.then(() => navigator.serviceWorker.ready)
		.then(() => up({ t: "ready" }), (err) => up({ t: "failed", message: String(err?.message ?? err) }));
})();
