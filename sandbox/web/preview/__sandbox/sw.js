// SPDX-License-Identifier: MIT
// Copyright (C) 2026 Pooya Parsa <pooya@pi0.io> (unkernel's web/public/vm-sw.js,
// which this is adapted from)
//
// The preview origin's service worker. Each guest port has its own origin,
// p<port>.<SANDBOX_PREVIEW_HOST> (e.g. http://p3000.localhost:3081), and
// this worker answers every request of that origin by relaying it to the
// chat tab that runs the sandbox: there, the bridge (preview-host.mjs) calls
// vm.fetch() on the guest's 127.0.0.1:<port> and streams the response back.
// So an app sees its own paths (/, /about, /_nuxt/...): routers work.
//
// Who answers: the chat tab embeds this origin's /__sandbox/relay.html
// (hidden); every relay gets each request with a MessagePort of its own, and
// the one that owns the port (the last chat tab that started its server)
// passes it on to its chat page, which answers "accept" on the port.
// Over the accepted port (no transferable streams: Safari lacks them):
//   page -> here: {t:"accept"}, then {t:"head", status, statusText, headers},
//                 {t:"chunk", data: ArrayBuffer}..., {t:"end"} or {t:"error", message}
//   here -> page: {t:"more"} (the body stream wants a chunk), {t:"cancel"}
//
// Confinement. The app's code runs in the user's browser, which can reach
// the internet; the sandbox's guarantee (nothing leaves) must hold for it
// too. So every response gets a Content-Security-Policy that allows loads
// and connections to this origin only (which is the guest), and the guest's
// own security headers are dropped (their report-uri would be a way out).
// A top-level visit is sent to the chat origin's preview page
// (/sandbox/preview.html), which shows the app in a sandboxed iframe: no
// popups, no top navigation, and that page's frame-src keeps the iframe on
// the preview origins. WebSockets go through the chat tab too (ws.js).
//
// One preview origin for all ports (SANDBOX_PREVIEW_ORIGINS, for a chat
// with the same host name, e.g. behind Tailscale Funnel): this worker does
// not know the port; the chat tab serves the one it started last, and says
// which in each response ("head").
//
// /__port/<port>/<path>: the guest's other ports (a frontend's backend), which
// ws.js rewrites http://localhost:<port>/<path> to.
//
// Stateless on purpose: browsers stop idle service workers.
"use strict";

importScripts("/__sandbox/config.js");

const words = (v) => String(v ?? "").split(/\s+/).filter(Boolean);
const hostnameOf = (o) => { try { return new URL(o).hostname; } catch { return ""; } };
const CHATS = words(self.SANDBOX_CHAT_ORIGIN);
const SINGLES = words(self.SANDBOX_PREVIEW_ORIGINS);
const SCHEME = self.SANDBOX_PREVIEW_SCHEME;
const PREVIEW_HOST = self.SANDBOX_PREVIEW_HOST;
/** One preview origin for all ports (the chat tab picks the port)? */
const SINGLE = SINGLES.some((o) => { try { return new URL(o).origin === location.origin; } catch { return false; } });
/** This origin's guest port: p<port>.<host>; 0 for a single preview origin. */
const PORT = SINGLE ? 0 : Number(/^p(\d{1,5})\./.exec(location.hostname)?.[1]);
/** The chat whose preview page shows this origin: the one with its host name, or one without a single preview origin. */
const CHAT_ORIGIN = (SINGLE
	? CHATS.find((o) => hostnameOf(o) === location.hostname)
	: CHATS.find((o) => !SINGLES.some((s) => hostnameOf(s) === hostnameOf(o)))) ?? CHATS[0];
/** This site's own files (relay, this worker, the WebSocket shim): from the network, never relayed. */
const OWN = "/__sandbox/";
const RELAY = "/__sandbox/relay.html";
const SHIM = "/__sandbox/ws.js";
/** A relay must accept within this, else 502 (no chat tab runs the server). */
const ACCEPT_MS = 5000;
/** The guest must send the status line and headers within this (a dev server's first page can be slow). */
const HEAD_MS = 300_000;
/** Not passed on from the guest: hop-by-hop, what the browser computes, and the guest's security policy and reporting. */
const DROP = new Set(["connection", "keep-alive", "transfer-encoding", "upgrade", "proxy-connection", "set-cookie", "set-cookie2",
	"content-security-policy", "content-security-policy-report-only", "report-to", "reporting-endpoints", "nel", "link",
	"x-frame-options", "x-dns-prefetch-control", "cross-origin-embedder-policy", "cross-origin-opener-policy", "cross-origin-resource-policy"]);
const NULL_BODY = new Set([101, 103, 204, 205, 304]);
const SNIFF_BYTES = 1024;
/**
 * The guest may load and connect to this origin only ('self': the guest,
 * through this worker), inline and eval'd code included (dev servers need
 * them). No report-uri: reports would go out.
 */
const CSP = [
	"default-src 'self' data: blob:",
	"script-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob:",
	"style-src 'self' 'unsafe-inline' data: blob:",
	"connect-src 'self' data: blob:",
	"frame-src 'self' blob:",
	"worker-src 'self' blob:",
	"object-src 'none'",
	"form-action 'self'",
	"base-uri 'self'",
	`frame-ancestors 'self' ${CHATS.join(" ")}`,
].join("; ");

self.addEventListener("install", () => { self.skipWaiting(); });
self.addEventListener("activate", (event) => { event.waitUntil(self.clients.claim()); });

self.addEventListener("fetch", (event) => {
	const req = event.request;
	const url = new URL(req.url);
	if (url.origin !== location.origin) return; // elsewhere: the network (and the CSP refuses it)
	if (url.pathname.startsWith(OWN)) return;
	if (req.mode === "navigate" && req.destination === "document") {
		// A top-level visit: show it in the chat origin's sandboxed frame instead.
		event.respondWith(Response.redirect(`${CHAT_ORIGIN}/sandbox/preview.html#${PORT}${url.pathname}${url.search}`, 302));
		return;
	}
	const other = /^\/__port\/(\d{1,5})(\/.*)?$/.exec(url.pathname);
	if (other && Number(other[1]) >= 1 && Number(other[1]) <= 65535) {
		event.respondWith(relay(event, (other[2] || "/") + url.search, Number(other[1])));
		return;
	}
	event.respondWith(relay(event, url.pathname + url.search));
});

function text(status, msg) {
	return new Response(`${msg}\n`, {
		status,
		headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store", "content-security-policy": CSP },
	});
}

/**
 * A redirect to the guest itself (http://localhost:<port>/x) becomes /x (or
 * /__port/<port>/x if it came that way); to another guest port, that port's
 * preview origin, or /__port/<port>/x on a single preview origin.
 */
function relocate(v, guest, via) {
	if (!/^https?:\/\//i.test(v)) return v; // relative: already on this origin
	try {
		const u = new URL(v);
		const local = u.hostname === "localhost" || u.hostname === "127.0.0.1" || u.hostname === "[::1]";
		if (!local || u.protocol !== "http:") return v;
		const port = Number(u.port || 80);
		const rest = u.pathname + u.search + u.hash;
		if (port === guest) return via ? `/__port/${port}${rest}` : rest;
		return SINGLE ? `/__port/${port}${rest}` : `${SCHEME}://p${port}.${PREVIEW_HOST}${rest}`;
	} catch {
		return v;
	}
}

/** `to`: another guest port than this origin's (/__port/<to>/...). */
async function relay(event, path, to = 0) {
	const req = event.request;
	if (!SINGLE && !(PORT >= 1 && PORT <= 65535)) return text(400, `Not a preview origin: ${location.host} (expected p<port>.${PREVIEW_HOST}).`);
	const body = req.method === "GET" || req.method === "HEAD" ? null : await req.arrayBuffer();
	const all = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
	const relays = all.filter((c) => new URL(c.url).pathname === RELAY);
	const gone = `No open chat runs the sandbox server ${PORT ? `on port ${PORT}` : "for this preview"}. The preview works while the chat tab that ` +
		"started the server stays open: open that chat, or ask the model there to start the server again.";
	if (!relays.length) return text(502, gone);

	let finish;
	const done = new Promise((r) => { finish = r; });
	event.waitUntil(done); // keep this worker alive while the body streams
	return new Promise((resolve) => {
		let owner = null, timer = 0, ctrl = null, wake = null;
		const ports = [];
		const settle = (res) => { clearTimeout(timer); resolve(res); };
		const end = () => { clearTimeout(timer); for (const p of ports) p.close(); finish(); };
		const msg = { t: "kw-fetch", port: PORT, to, method: req.method, path, headers: [...req.headers], body };
		for (const c of relays) {
			const ch = new MessageChannel();
			ports.push(ch.port1);
			ch.port1.onmessage = (e) => onMessage(ch.port1, e.data);
			c.postMessage(msg, [ch.port2]);
		}
		timer = setTimeout(() => { settle(text(502, gone)); end(); }, ACCEPT_MS);

		function onMessage(p, d) {
			if (!d || typeof d.t !== "string") return;
			if (!owner) {
				if (d.t !== "accept") return;
				owner = p;
				for (const q of ports) if (q !== p) q.close();
				ports.length = 0;
				ports.push(p);
				clearTimeout(timer);
				timer = setTimeout(() => { p.postMessage({ t: "cancel" }); settle(text(504, `The sandbox's server${PORT ? ` on port ${PORT}` : ""} did not answer within ${HEAD_MS / 1000} s.`)); end(); }, HEAD_MS);
				return;
			}
			if (p !== owner) return;
			if (d.t === "head") head(d);
			else if (d.t === "chunk" && ctrl) ctrl.enqueue(new Uint8Array(d.data));
			else if (d.t === "end") { ctrl?.close(); ctrl = null; end(); }
			else if (d.t === "error") {
				if (ctrl) { ctrl.error(new Error(d.message)); ctrl = null; }
				else settle(text(d.status || 502, d.message || "The relay failed."));
				end();
			}
			if (wake) { const w = wake; wake = null; w(); }
		}

		function head(d) {
			if (d.status < 200 || d.status > 599) { settle(text(502, `The sandbox's server sent status ${d.status}.`)); end(); return; }
			const guest = to || PORT || Number(d.guest) || 0;
			const headers = new Headers();
			for (const [k, v] of d.headers) {
				const n = k.toLowerCase();
				if (DROP.has(n)) continue;
				try { headers.append(k, n === "location" ? relocate(v, guest, Boolean(to)) : v); } catch { /* a value the browser refuses */ }
			}
			headers.set("content-security-policy", CSP);
			headers.set("x-dns-prefetch-control", "off");
			let stream = null;
			if (!NULL_BODY.has(d.status) && req.method !== "HEAD") {
				stream = new ReadableStream({
					start(c) { ctrl = c; },
					// Resolves when the next message comes, so the stream does not pull again at once.
					pull() { owner.postMessage({ t: "more" }); return new Promise((r) => { wake = r; }); },
					cancel() { owner.postMessage({ t: "cancel" }); ctrl = null; end(); },
				});
				if (wantsShim(req, d.status, headers)) {
					stream = stream.pipeThrough(shimInjector(`<script src="${SHIM}" data-port="${guest}"></script>`));
					headers.delete("content-length");
				}
			}
			let res;
			try { res = new Response(stream, { status: d.status, statusText: d.statusText, headers }); }
			catch { res = new Response(stream, { status: d.status, headers }); } // a reason phrase the browser refuses
			settle(res);
			if (!stream) { owner.postMessage({ t: "cancel" }); end(); }
		}
	});
}

/** The WebSocket shim goes into documents only: HTML that is neither partial nor encoded. */
function wantsShim(req, status, headers) {
	if (req.mode !== "navigate" || status < 200 || status > 299 || status === 206) return false;
	if (headers.has("content-encoding")) return false;
	return /^\s*text\/html\b/i.test(headers.get("content-type") ?? "");
}

/**
 * Where the tag goes in a document's first bytes: right after the doctype
 * (it then parses into <head>, and a doctype after it would mean quirks
 * mode), else at the start, after a UTF-8 BOM. -1: wait for more bytes.
 */
// Whitespace and HTML comments before the doctype. A comment's body cannot
// contain "-->", so each character matches one way only: no backtracking
// blow-up on input like "<!----><!----><!--..." (CodeQL js/redos).
const LEAD = String.raw`(?:\s|<!--(?:[^-]|-(?!->))*-->)*`;
const DOCTYPE_AT_START = new RegExp(`^${LEAD}<!doctype[^>]*>`, "i");
const LEADING = new RegExp(`^${LEAD}`);

function shimOffset(b, end) {
	const s = String.fromCharCode(...b.subarray(0, Math.min(b.length, SNIFF_BYTES)));
	const bom = s.startsWith("\xEF\xBB\xBF") ? 3 : 0;
	const m = DOCTYPE_AT_START.exec(s.slice(bom));
	if (m) return bom + m[0].length;
	if (end || b.length >= SNIFF_BYTES) return bom;
	const rest = s.slice(bom).replace(LEADING, "");
	const open = rest.startsWith("<!--") || (rest.length < 9 ? "<!doctype".startsWith(rest.toLowerCase()) : /^<!doctype/i.test(rest));
	return open ? -1 : bom;
}

/** A body transform that inserts `tag` once, at shimOffset(). */
function shimInjector(tag) {
	const bytes = new TextEncoder().encode(tag);
	let head = new Uint8Array(0), done = false;
	const emit = (c, at) => {
		done = true;
		const out = new Uint8Array(head.length + bytes.length);
		out.set(head.subarray(0, at));
		out.set(bytes, at);
		out.set(head.subarray(at), at + bytes.length);
		head = null;
		c.enqueue(out);
	};
	return new TransformStream({
		transform(chunk, c) {
			if (done) { c.enqueue(chunk); return; }
			const all = new Uint8Array(head.length + chunk.length);
			all.set(head);
			all.set(chunk, head.length);
			head = all;
			const at = shimOffset(head, false);
			if (at >= 0) emit(c, at);
		},
		flush(c) { if (!done) emit(c, shimOffset(head, true)); },
	});
}
