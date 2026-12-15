// SPDX-License-Identifier: MIT
// Parts adapted from unkernel's web/src/preview.ts, web/src/preview-ws.ts and
// js/core/ws.ts (Copyright (C) 2026 Pooya Parsa <pooya@pi0.io>, MIT).
//
// Previews, the chat page's side: a web server in the guest (a dev server on
// port 3000, say) shown in the user's browser. Each guest port has its own
// origin, p<port>.<SANDBOX_PREVIEW_HOST>, whose only content is a relay
// (sandbox/preview/__sandbox/): openPreview(port) puts that origin's
// relay.html in this page as a hidden iframe, which registers the origin's
// service worker and passes on its requests and the preview documents'
// WebSockets. This module answers them: requests with vm.fetch() on the
// guest's 127.0.0.1:<port>, WebSockets with a WebSocket client over
// vm.connect(). Nothing goes through the server.
//
// Where no wildcard names are possible (Tailscale Funnel: one host name,
// ports 443, 8443 and 10000), a chat origin can have one preview origin
// instead, SANDBOX_PREVIEW_ORIGINS, with the chat's host name and another
// port (https://dev-2.example.ts.net:8443 for https://dev-2.example.ts.net).
// It shows one guest port at a time: the last one started from this tab.
// Without SANDBOX_PREVIEW_HOST, the first entry is used whatever its host
// name (in Kubernetes a host name of its own, e.g. chat-preview.example.ch:
// the gateway has one port, 443).
//
// The preview itself opens at /sandbox/preview.html#<port><path> on this
// origin, which shows the app in a sandboxed iframe (see preview.js and
// sw.js for how the app's code is kept from reaching anything but the guest):
// in a tab of its own, or in the chat (start_server's embed, see "Previews in
// the chat" below).
//
// The relays share their origin with the app, so an app shown in the chat
// page could reach them (top.frames) and act in their documents. They are
// therefore not in this page itself but in a holder frame, relays.html, whose
// frame-src keeps them on the preview origins, and they are sandboxed (no
// popups, no top navigation): a relay can do no more than the app can.

/** Relayed requests running at once; the rest wait. Each guest connection forks a process in the guest. */
const MAX_ACTIVE = 8;
/** Chunks sent ahead of the service worker's asking. */
const CREDITS = 4;
/** Not passed on to the guest: hop-by-hop, and what vm.fetch() sets itself. */
const SKIP = new Set(["host", "connection", "keep-alive", "transfer-encoding", "upgrade", "content-length", "accept-encoding"]);
/** WebSockets open at once over all previews. */
const MAX_SOCKETS = 32;
/** WebSocket messages sent ahead of the document's acks. */
const WS_CREDITS = 16;
const HANDSHAKE_MS = 30_000;
const READY_MS = 20_000;

let getVm = () => null;
/** port -> { port, origin, frame, ready, socks } */
const relays = new Map();
/** The holder frame of the relays (relays.html), once it has loaded. */
let shelf = null;
let active = 0;
const waiting = [];

/** The preview settings from the server (Caddy's /sandbox/preview-config.js). */
async function config() {
	await import(new URL("./preview-config.js", import.meta.url).href);
	return {
		chatOrigins: words(globalThis.SANDBOX_CHAT_ORIGIN),
		scheme: globalThis.SANDBOX_PREVIEW_SCHEME || "https",
		host: globalThis.SANDBOX_PREVIEW_HOST ?? "",
		singles: words(globalThis.SANDBOX_PREVIEW_ORIGINS),
	};
}

const words = (v) => String(v ?? "").split(/\s+/).filter(Boolean);
const hostnameOf = (o) => { try { return new URL(o).hostname; } catch { return ""; } };

/**
 * How this page's previews are addressed: `single`, the one preview origin
 * for this chat's host name (all ports, one at a time), or else
 * p<port>.<host>.
 */
async function previewMode() {
	const cfg = await config();
	if (cfg.chatOrigins.length && !cfg.chatOrigins.includes(location.origin)) {
		throw new Error(`previews are set up for the chat at ${cfg.chatOrigins.join(" or ")}, but this page is ${location.origin} (SANDBOX_CHAT_ORIGIN)`);
	}
	const single = cfg.singles.find((o) => hostnameOf(o) === location.hostname) ?? (cfg.host ? undefined : cfg.singles[0]);
	if (!single && !cfg.host) throw new Error("previews are not set up on this server (SANDBOX_PREVIEW_HOST and SANDBOX_PREVIEW_ORIGINS are empty)");
	return { single: single ? new URL(single).origin : "", scheme: cfg.scheme, host: cfg.host };
}

/** The last previewMode(), once a preview was opened. */
let mode = null;
const originOf = (port) => mode.single || `${mode.scheme}://p${port}.${mode.host}`;

/** The relay that serves `port` now, if any. */
function relayOf(port) {
	if (!mode) return null;
	const r = relays.get(originOf(port));
	return r?.ok && r.port === port ? r : null;
}

/** The kernel handle to serve from (a getter: the VM may be rebooted). */
export function attachPreviews(vmGetter) {
	getVm = vmGetter;
}

/** The VM stopped: end every WebSocket into it. */
export function closePreviewSockets() {
	for (const r of relays.values()) closeSockets(r);
}

/** The preview origins this page serves: [{ port, url }]. */
export function previewLinks() {
	return [...relays.values()].filter((r) => r.ok).map((r) => ({ port: r.port, url: r.url }));
}

/**
 * Make this page the server of the guest's `port` for previews, and return
 * the preview's address on this origin. Throws if previews are not set up.
 */
export async function openPreview(port, path = "/") {
	if (typeof document === "undefined") throw new Error("previews need the chat page");
	mode = await previewMode();
	if (!/^\//.test(path)) path = `/${path}`;
	const box = await relayShelf();
	listenEmbeds();
	const origin = originOf(port);
	let r = relays.get(origin);
	if (!r) {
		let resolve, reject;
		const ready = new Promise((a, b) => { resolve = a; reject = b; });
		const frame = box.contentDocument.createElement("iframe");
		frame.setAttribute("sandbox", "allow-scripts allow-same-origin");
		frame.title = `Linux sandbox preview relay for ${origin}`;
		// The relay answers this chat origin (one of SANDBOX_CHAT_ORIGIN).
		frame.src = `${origin}/__sandbox/relay.html#${encodeURIComponent(location.origin)}`;
		r = { port, origin, single: Boolean(mode.single), frame, ready, resolve, reject, socks: new Map(), ok: false, url: "" };
		relays.set(origin, r);
		// A second load: the relay left relay.html (an app that reached it tried
		// to navigate it away, and the holder's frame-src showed an error page
		// instead). Drop it; the next start_server makes a new one.
		let loads = 0;
		const relay = r;
		frame.addEventListener("load", () => { if (++loads > 1) dropRelay(relay); });
		box.contentDocument.body.append(frame);
		const timer = setTimeout(() => reject(new Error(`the preview origin ${origin} did not answer within ${READY_MS / 1000} s ` +
			"(does this browser resolve it, and does the server serve it? See SANDBOX_PREVIEW_HOST)")), READY_MS);
		ready.finally(() => clearTimeout(timer)).catch(() => {});
	}
	try {
		await r.ready;
	} catch (e) {
		relays.delete(origin);
		r.frame.remove();
		throw e;
	}
	if (r.port !== port) {
		// One preview origin for all ports: it shows this one from now on.
		closeSockets(r);
		r.port = port;
		for (const [p, e] of embeds) if (p !== port && swapped.has(e.frame)) unswap(e.frame);
	}
	r.frame.contentWindow.postMessage({ t: "claim" }, r.origin);
	r.ok = true;
	r.url = `${location.origin}/sandbox/preview.html#${port}${path}`;
	announceEmbeds();
	return { url: r.url, origin: r.origin };
}

function dropRelay(r) {
	if (relays.get(r.origin) === r) relays.delete(r.origin);
	r.ok = false;
	closeSockets(r);
	r.frame.remove();
}

/** The holder frame of the relays (relays.html, this origin), listened to for their messages. */
function relayShelf() {
	shelf ??= new Promise((resolve, reject) => {
		const box = document.createElement("iframe");
		box.hidden = true;
		box.setAttribute("aria-hidden", "true");
		box.title = "Linux sandbox preview relays";
		const fail = () => { box.remove(); reject(new Error("the preview relays' page (/sandbox/relays.html) did not load")); };
		const timer = setTimeout(fail, READY_MS);
		box.addEventListener("load", () => {
			clearTimeout(timer);
			let doc = null;
			try { doc = box.contentDocument; } catch { /* an error page */ }
			if (!doc?.body) return fail();
			// The relays post to this page (their parent's parent), not to the holder: a
			// message's ArrayBuffers then belong to this realm (vm.fetch() tests
			// instanceof). The holder's own document runs no script.
			addEventListener("message", onRelayMessage);
			resolve(box);
		}, { once: true });
		box.src = new URL("relays.html", import.meta.url).href;
		document.body.append(box);
	});
	return shelf.catch((e) => { shelf = null; throw e; });
}

function onRelayMessage(e) {
	let r = null;
	for (const x of relays.values()) if (x.frame.contentWindow === e.source) { r = x; break; }
	if (!r || e.origin !== r.origin) return;
	const d = e.data;
	switch (d?.t) {
		case "ready": r.resolve(); break;
		case "failed": r.reject(new Error(`the preview origin ${r.origin} could not start its service worker: ${d.message}`)); break;
		case "kw-fetch": {
			// A single preview origin's worker does not know the port: the one this relay serves now.
			if (!e.ports[0] || !(r.single || d.port === r.port)) break;
			// Another guest port (/__port/<to>/...: a frontend calling its backend).
			const to = Number(d.to);
			d.port = Number.isInteger(to) && to >= 1 && to <= 65535 ? to : r.port;
			e.ports[0].postMessage({ t: "accept" });
			void serve(d, e.ports[0]);
			break;
		}
		case "ws": onDoc(r, d.m); break;
		case "ws-gone": { const s = r.socks.get(d.id); if (s) drop(s); break; }
		case "disowned": closeSockets(r); break;
	}
}

// --- Previews in the chat -----------------------------------------------------------
//
// start_server's answer carries an embed (linux_sandbox.py): a small page that
// Open WebUI shows in a sandboxed iframe of an opaque origin, with its port
// and path in <meta name="linux-sandbox-preview">. It asks this page for the
// preview. If this tab serves that port, this page loads preview.html into
// that iframe instead, without Open WebUI's sandbox: preview.html is this
// origin's own page, and the app stays in its sandboxed frame there, as in a
// tab of its own. One embed per port is live, the newest; an older one says
// so and can take over ("Show here"). The page of an embed that this tab does
// not serve (an old chat, after a reload) says the server is not running here.

const EMBED = "linux-sandbox-preview";
/** Per port: the live embed's iframe and time. */
const embeds = new Map();
/** Live embeds: what Open WebUI gave the iframe, to put back. */
const swapped = new WeakMap();
/** Embeds that gave way to another: they stay back until clicked. */
const demoted = new WeakSet();
const EMBED_HEIGHT = "min(640px, 75vh)";
let embedsListening = false;

function listenEmbeds() {
	if (embedsListening) return;
	embedsListening = true;
	addEventListener("message", (e) => {
		if (e.data?.type !== EMBED) return;
		// Only an iframe of this document whose own page is an embed.
		const frame = [...document.getElementsByTagName("iframe")].find((f) => f.contentWindow === e.source);
		const info = frame && embedInfo(frame);
		if (info) onEmbed(frame, info, e.data.force === true);
	});
}

/** An embed's port, path and time, from its page (the srcdoc Open WebUI gave the iframe). */
function embedInfo(frame) {
	const html = frame.getAttribute("srcdoc");
	if (!html?.includes(EMBED)) return null;
	try {
		const meta = new DOMParser().parseFromString(html, "text/html").querySelector(`meta[name="${EMBED}"]`);
		const d = JSON.parse(meta?.content ?? "");
		const port = Number(d.port), ts = Number(d.ts);
		if (!Number.isInteger(port) || port < 1 || port > 65535 || !Number.isFinite(ts)) return null;
		const path = typeof d.path === "string" && /^\/[^#\s]{0,2000}$/.test(d.path) ? d.path : "/";
		return { port, path, ts };
	} catch {
		return null;
	}
}

function onEmbed(frame, info, force) {
	const reply = (state) => frame.contentWindow?.postMessage({ type: `${EMBED}:state`, state }, "*");
	if (!getVm()) return reply("off");
	if (!relayOf(info.port)) return reply(mode?.single && relays.get(mode.single)?.ok ? "other" : "off");
	const cur = embeds.get(info.port);
	const live = cur && cur.frame !== frame && cur.frame.isConnected && swapped.has(cur.frame);
	if (live && !force && (demoted.has(frame) || !(info.ts > cur.ts))) return reply("newer");
	if (live) unswap(cur.frame);
	demoted.delete(frame);
	embeds.set(info.port, { frame, ts: info.ts });
	swap(frame, info);
}

function swap(frame, { port, path }) {
	swapped.set(frame, { sandbox: frame.getAttribute("sandbox"), srcdoc: frame.getAttribute("srcdoc") });
	frame.style.height = EMBED_HEIGHT;
	// Open WebUI sizes its embeds after they load: keep this height.
	frame.addEventListener("load", () => requestAnimationFrame(() => requestAnimationFrame(() => {
		if (swapped.has(frame)) frame.style.height = EMBED_HEIGHT;
	})), { once: true });
	frame.removeAttribute("sandbox"); // takes effect with the next document: preview.html
	frame.src = new URL(`preview.html#${port}${path}`, import.meta.url).href;
	frame.removeAttribute("srcdoc"); // loads src
}

/** Back to the embed's own page (it then says that a newer one is live). */
function unswap(frame) {
	const o = swapped.get(frame);
	if (!o) return;
	swapped.delete(frame);
	demoted.add(frame);
	if (o.sandbox !== null) frame.setAttribute("sandbox", o.sandbox);
	frame.style.height = "";
	frame.setAttribute("srcdoc", o.srcdoc);
	frame.removeAttribute("src");
}

/** A port is served now: embeds that asked before (or gave up) ask again. */
function announceEmbeds() {
	for (const f of document.getElementsByTagName("iframe")) {
		if (f.getAttribute("srcdoc")?.includes(EMBED)) f.contentWindow?.postMessage({ type: `${EMBED}:hello` }, "*");
	}
}

// --- HTTP ---------------------------------------------------------------------------

const slot = () => {
	if (active < MAX_ACTIVE) { active++; return Promise.resolve(); }
	return new Promise((r) => waiting.push(() => { active++; r(); }));
};
const release = () => { active--; waiting.shift()?.(); };

async function serve(r, port) {
	const abort = new AbortController();
	let cancelled = false, credits = CREDITS;
	let wake = null;
	port.onmessage = (e) => {
		if (e.data?.t === "more") credits++;
		else if (e.data?.t === "cancel") { cancelled = true; abort.abort(); }
		const w = wake;
		wake = null;
		w?.();
	};
	await slot();
	try {
		if (cancelled) return;
		const vm = getVm();
		if (!vm) { port.postMessage({ t: "error", status: 503, message: "The Linux sandbox is not running in the chat tab: ask the model to start the server again." }); return; }
		if (typeof r.path !== "string" || !r.path.startsWith("/")) { port.postMessage({ t: "error", status: 400, message: "bad request" }); return; }
		const headers = new Headers();
		for (const [k, v] of r.headers ?? []) {
			if (SKIP.has(k.toLowerCase())) continue;
			try { headers.append(k, v); } catch { /* a value Headers refuses */ }
		}
		headers.set("accept-encoding", "identity"); // a synthesized response is not decoded by the browser
		const guest = `http://localhost:${r.port}`;
		if (headers.has("origin")) headers.set("origin", guest); // as the guest's server sees itself (CSRF checks)
		if (headers.has("referer")) {
			try { const u = new URL(headers.get("referer")); headers.set("referer", guest + u.pathname + u.search); } catch { headers.delete("referer"); }
		}
		let res;
		try {
			res = await vm.fetch(guest + r.path, { method: r.method, headers, body: r.body, redirect: "manual", signal: abort.signal });
		} catch (e) {
			if (!cancelled) port.postMessage({ t: "error", status: 502, message: `Nothing answered on the sandbox's port ${r.port} (${e?.message ?? e}). Is the server still running?` });
			return;
		}
		port.postMessage({ t: "head", status: res.status, statusText: res.statusText, headers: [...res.headers], guest: r.port });
		const reader = res.body?.getReader();
		if (reader) {
			for (;;) {
				while (credits <= 0 && !cancelled) await new Promise((w) => { wake = w; });
				if (cancelled) { void reader.cancel().catch(() => {}); return; }
				const { done, value } = await reader.read();
				if (done) break;
				if (!value?.byteLength) continue;
				const copy = value.slice(); // its own ArrayBuffer to transfer
				credits--;
				port.postMessage({ t: "chunk", data: copy.buffer }, [copy.buffer]);
			}
		}
		if (!cancelled) port.postMessage({ t: "end" });
	} catch (e) {
		if (!cancelled) port.postMessage({ t: "error", status: 502, message: `The sandbox's response failed: ${e?.message ?? e}` });
	} finally {
		release();
		port.close();
	}
}

// --- WebSockets ---------------------------------------------------------------------

const post = (r, m) => { try { r.frame.contentWindow?.postMessage({ t: "ws", m }, r.origin); } catch { /* gone */ } };
const wakeSock = (s) => { const w = s.wake; s.wake = null; w?.(); };

function closeSockets(r) {
	for (const [id, s] of r.socks) {
		post(r, { t: "ws-closed", id, code: 1006, reason: "", wasClean: false });
		drop(s);
	}
	r.socks.clear();
}

/** The document no longer listens: end the guest side. */
function drop(s) {
	if (s.dropped) return;
	s.dropped = true;
	wakeSock(s);
	if (s.ws) s.ws.close();
	else s.abort.abort();
}

function onDoc(r, d) {
	if (!d || typeof d.id !== "string") return;
	const s = r.socks.get(d.id);
	switch (d.t) {
		case "ws-open":
			if (!s) void openSocket(r, d);
			break;
		case "ws-send":
			if (!s?.ws) break;
			if (typeof d.data === "string") { const b = new TextEncoder().encode(d.data); void s.ws.send(b, true).then(() => post(r, { t: "ws-sent", id: d.id, n: b.length })); }
			else if (d.data instanceof ArrayBuffer) { const n = d.data.byteLength; void s.ws.send(new Uint8Array(d.data), false).then(() => post(r, { t: "ws-sent", id: d.id, n })); }
			break;
		case "ws-ack":
			if (s) { s.credits++; wakeSock(s); }
			break;
		case "ws-close":
			if (!s) break;
			if (s.ws && !s.dropped) s.ws.close(d.code, d.reason ?? "");
			else drop(s);
			break;
	}
}

async function openSocket(r, d) {
	const { id } = d;
	const fail = (message) => post(r, { t: "ws-error", id, message });
	const vm = getVm();
	if (!Number.isInteger(d.port) || d.port < 1 || d.port > 65535 || typeof d.path !== "string" || !/^\/[^\s]*$/.test(d.path)) return fail("a bad WebSocket request");
	if (!vm) return fail("the Linux sandbox is not running in the chat tab");
	let total = 0;
	for (const x of relays.values()) total += x.socks.size;
	if (total >= MAX_SOCKETS) return fail(`too many WebSockets into the sandbox (at most ${MAX_SOCKETS})`);
	const s = { abort: new AbortController(), ws: null, credits: WS_CREDITS, wake: null, dropped: false };
	r.socks.set(id, s);
	post(r, { t: "ws-accept", id });
	let ws;
	try {
		const protocols = Array.isArray(d.protocols) ? d.protocols.map(String) : [];
		ws = await guestWebSocket(vm, d.port, d.path, protocols, AbortSignal.any([s.abort.signal, AbortSignal.timeout(HANDSHAKE_MS)]));
	} catch (e) {
		r.socks.delete(id);
		if (!s.dropped) fail(`${e?.message ?? e} (the sandbox's port ${d.port})`);
		return;
	}
	if (s.dropped) { ws.close(); r.socks.delete(id); return; }
	s.ws = ws;
	post(r, { t: "ws-opened", id, protocol: ws.protocol });
	for (;;) {
		while (s.credits <= 0 && !s.dropped) await new Promise((w) => { s.wake = w; });
		if (s.dropped) break;
		const m = await ws.next();
		if (m === null) break;
		s.credits--;
		post(r, { t: "ws-msg", id, data: m });
	}
	const c = await ws.closed;
	if (r.socks.get(id) === s) r.socks.delete(id);
	if (!s.dropped) post(r, { t: "ws-closed", id, ...c });
}

// A WebSocket client (RFC 6455) over vm.connect(): no extensions, no TLS.
// Messages are read only when asked for (next()), so the guest is held back
// by vsock credit when the document is slow.

const GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
const OP_CONT = 0, OP_TEXT = 1, OP_BINARY = 2, OP_CLOSE = 8, OP_PING = 9, OP_PONG = 10;
const MAX_MESSAGE = 64 * 1024 * 1024;
const enc = new TextEncoder();
const b64 = (b) => btoa(String.fromCharCode(...b));
const latin1 = (s) => Uint8Array.from(s, (c) => c.charCodeAt(0) & 0xff);
class Fail extends Error { constructor(code, msg) { super(msg); this.code = code; } }

/** Bytes from a stream, read as needed. */
class Input {
	constructor(reader) { this.reader = reader; this.buf = new Uint8Array(0); this.off = 0; }
	get buffered() { return this.buf.length - this.off; }
	async more() {
		const { done, value } = await this.reader.read();
		if (done) return false;
		const rest = this.buf.subarray(this.off);
		const b = new Uint8Array(rest.length + value.length);
		b.set(rest);
		b.set(value, rest.length);
		this.buf = b;
		this.off = 0;
		return true;
	}
	async exact(n) {
		while (this.buffered < n) if (!(await this.more())) throw new Fail(1006, "eof");
		const out = this.buf.slice(this.off, this.off + n);
		this.off += n;
		return out;
	}
	/** The response head (status line and headers), up to the empty line. */
	async head() {
		for (;;) {
			const s = this.buf.subarray(this.off);
			for (let i = 0; i + 3 < s.length; i++) {
				if (s[i] === 13 && s[i + 1] === 10 && s[i + 2] === 13 && s[i + 3] === 10) {
					const text = String.fromCharCode(...s.subarray(0, i));
					this.off += i + 4;
					return text;
				}
			}
			if (s.length > 65536) throw new Error("the response head is too large");
			if (!(await this.more())) throw new Error("the server closed the connection during the handshake");
		}
	}
}

function frame(op, payload) {
	const n = payload.length;
	const ext = n < 126 ? 0 : n < 65536 ? 2 : 8;
	const out = new Uint8Array(2 + ext + 4 + n);
	out[0] = 0x80 | op;
	if (ext === 0) out[1] = 0x80 | n;
	else if (ext === 2) { out[1] = 0x80 | 126; out[2] = n >> 8; out[3] = n & 0xff; }
	else { out[1] = 0x80 | 127; const v = new DataView(out.buffer); v.setUint32(2, Math.floor(n / 2 ** 32)); v.setUint32(6, n >>> 0); }
	const mask = crypto.getRandomValues(new Uint8Array(4));
	out.set(mask, 2 + ext);
	for (let i = 0; i < n; i++) out[2 + ext + 4 + i] = payload[i] ^ mask[i & 3];
	return out;
}

function closePayload(code, reason) {
	if (code === undefined) return new Uint8Array(0);
	const r = enc.encode(reason ?? "");
	const p = new Uint8Array(2 + r.length);
	p[0] = code >> 8;
	p[1] = code & 0xff;
	p.set(r, 2);
	return p;
}

/** Open a WebSocket to the guest's 127.0.0.1:<port><path>. */
async function guestWebSocket(vm, port, path, protocols, signal) {
	const key = b64(crypto.getRandomValues(new Uint8Array(16)));
	const expected = b64(new Uint8Array(await crypto.subtle.digest("SHA-1", enc.encode(key + GUID))));
	const conn = await vm.connect(port, { signal });
	const writer = conn.writable.getWriter();
	const reader = conn.readable.getReader();
	const input = new Input(reader);
	const dropConn = () => { writer.abort().catch(() => {}); reader.cancel().catch(() => {}); try { conn.close?.(); } catch { /* closed */ } };
	const onAbort = () => dropConn();
	signal.addEventListener("abort", onAbort, { once: true });
	let protocol = "";
	try {
		let head = `GET ${path} HTTP/1.1\r\nHost: localhost:${port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n` +
			`Sec-WebSocket-Key: ${key}\r\nSec-WebSocket-Version: 13\r\nOrigin: http://localhost:${port}\r\n`;
		if (protocols.length) head += `Sec-WebSocket-Protocol: ${protocols.join(", ")}\r\n`;
		await writer.write(latin1(`${head}\r\n`));
		const lines = (await input.head()).split("\r\n");
		const status = Number(/^HTTP\/1\.[01] (\d{3})/.exec(lines[0])?.[1]);
		const hdr = (name) => lines.slice(1).filter((l) => l.toLowerCase().startsWith(`${name}:`)).map((l) => l.slice(name.length + 1).trim());
		if (status !== 101) throw new Error(`the server answered ${lines[0]} instead of switching to WebSocket`);
		if (hdr("sec-websocket-accept").join(",") !== expected) throw new Error("wrong Sec-WebSocket-Accept");
		if (hdr("sec-websocket-extensions").length) throw new Error("the server picked an extension that was not offered");
		protocol = hdr("sec-websocket-protocol")[0] ?? "";
		if (protocol && !protocols.includes(protocol)) throw new Error(`the server picked a subprotocol that was not offered (${protocol})`);
	} catch (e) {
		dropConn();
		throw signal.aborted ? new Error("the WebSocket handshake timed out") : e;
	} finally {
		signal.removeEventListener("abort", onAbort);
	}

	let state = "open";
	let resolveClosed;
	const closed = new Promise((r) => { resolveClosed = r; });
	let closeTimer = 0;
	let reading = null;
	const decoder = new TextDecoder("utf-8", { fatal: true });
	const write = (op, payload) => writer.write(frame(op, payload));
	const finish = (c, clean) => {
		if (state === "closed") return;
		state = "closed";
		clearTimeout(closeTimer);
		if (clean) writer.close().catch(() => {});
		else writer.abort().catch(() => {});
		reader.cancel().catch(() => {});
		resolveClosed(c);
	};
	const abnormal = () => finish({ code: 1006, reason: "", wasClean: false }, false);
	const failConn = (code, reason) => {
		if (state === "open") write(OP_CLOSE, closePayload(code, reason.slice(0, 120))).catch(() => {});
		abnormal();
	};

	async function readMessage() {
		let op = -1, parts = [], size = 0;
		try {
			for (;;) {
				if (state === "closed") return null;
				const h = await input.exact(2);
				const fin = (h[0] & 0x80) !== 0, opcode = h[0] & 0x0f;
				if (h[0] & 0x70) throw new Fail(1002, "reserved bits set");
				if (h[1] & 0x80) throw new Fail(1002, "a masked frame from the server");
				let len = h[1] & 0x7f;
				if (len === 126) { const e = await input.exact(2); len = (e[0] << 8) | e[1]; }
				else if (len === 127) {
					const v = new DataView((await input.exact(8)).buffer);
					if (v.getUint32(0) > 0x1fffff) throw new Fail(1009, "frame too large");
					len = v.getUint32(0) * 2 ** 32 + v.getUint32(4);
				}
				if (opcode >= 8) {
					if (!fin || len > 125) throw new Fail(1002, "a fragmented or long control frame");
					const p = await input.exact(len);
					if (opcode === OP_PING) { if (state === "open") await write(OP_PONG, p).catch(() => {}); }
					else if (opcode === OP_CLOSE) {
						const code = len >= 2 ? (p[0] << 8) | p[1] : 1005;
						let reason = "";
						try { reason = decoder.decode(p.subarray(2)); } catch { /* not UTF-8 */ }
						if (state === "open") await write(OP_CLOSE, len >= 2 ? p.subarray(0, 2) : p).catch(() => {});
						finish({ code, reason, wasClean: true }, true);
						return null;
					} else if (opcode !== OP_PONG) throw new Fail(1002, `unknown opcode ${opcode}`);
					continue;
				}
				if (opcode === OP_CONT) { if (op < 0) throw new Fail(1002, "a continuation frame with no message"); }
				else if (opcode === OP_TEXT || opcode === OP_BINARY) { if (op >= 0) throw new Fail(1002, "a new message inside a fragmented one"); op = opcode; }
				else throw new Fail(1002, `unknown opcode ${opcode}`);
				size += len;
				if (size > MAX_MESSAGE) throw new Fail(1009, "message too large");
				if (len) parts.push(await input.exact(len));
				if (!fin) continue;
				const data = new Uint8Array(size);
				let off = 0;
				for (const p of parts) { data.set(p, off); off += p.length; }
				const kind = op;
				op = -1; parts = []; size = 0;
				if (state !== "open") continue; // closing: data is dropped
				if (kind === OP_BINARY) return data.buffer;
				try { return decoder.decode(data); } catch { throw new Fail(1007, "a text message that is not UTF-8"); }
			}
		} catch (e) {
			if (e instanceof Fail && e.code !== 1006) failConn(e.code, e.message);
			else abnormal();
			return null;
		}
	}
	const next = () => { reading ??= readMessage().finally(() => { reading = null; }); return reading; };

	return {
		protocol,
		closed,
		/** The next message (a string, or an ArrayBuffer), or null once closed. */
		next,
		send(bytes, text) {
			if (state !== "open") return Promise.resolve();
			return write(text ? OP_TEXT : OP_BINARY, bytes).catch(abnormal);
		},
		close(code, reason = "") {
			if (state !== "open") return;
			state = "closing";
			const ok = code === 1000 || (code >= 3000 && code <= 4999);
			write(OP_CLOSE, closePayload(ok ? code : undefined, ok ? reason : "")).catch(() => {});
			closeTimer = setTimeout(abnormal, 5000);
			void (async () => { while ((await next()) !== null) { /* dropped */ } })();
		},
	};
}
