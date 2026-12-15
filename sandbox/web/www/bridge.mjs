// SPDX-License-Identifier: MIT
// The Linux sandbox bridge: one unkernel VM per browser tab, booted on the
// first command, and commands run in it for the Open WebUI tool
// (openwebui/linux_sandbox.py).
//
// The tool sends a small script to the chat page (Open WebUI's "execute"
// event). That script imports this module from the page's own origin
// (/sandbox/bridge.mjs, served by Caddy) and calls handle(). Everything here
// runs in the user's browser: the kernel (unkernel.wasm), the distro image
// (sandbox.erofs, read lazily with range requests) and the commands. The
// server only serves the files.
//
// - The kernel runs in a Web Worker (worker: true), so a busy guest does not
//   freeze the chat. Without cross-origin isolation it gets one CPU.
// - The guest's changes are kept in this origin's IndexedDB (the persistent
//   data disk), so ~/work survives reloads. A second tab that finds the disk
//   in use runs without it (changes are lost when that tab closes).
// - The guest's network reaches a few package and code hosts, read-only,
//   and nothing else (NETWORK below): apt, pip, npm and git clone work.
// - A web server in the guest can be previewed in the user's browser
//   (serve(), preview-host.mjs): served from this tab, confined to the guest.
// - Files: the chat's attachments are copied into ~/work/uploads/ on each
//   call (from Open WebUI, with the user's login); share() puts a guest file
//   into Open WebUI's file store for the chat; the badge's file browser
//   uploads from and downloads to the user's computer.
import { DiskInUseError, autoMemoryMiB, checkSupport, createKernel, resetDataDisk } from "./unkernel/web.mjs";

const DISTRO_URL = new URL("./sandbox.erofs", import.meta.url).href;

// The guest's network: unkernel's Wisp client to the site's Wisp server
// (/sandbox/wisp/, wisp/server.mjs; logged-in users only). That server
// accepts TCP only to the package proxy's allowed names (Debian, PyPI, npm,
// GitHub, GitLab, Codeberg; ports 80 and 443) and connects them all to the
// package proxy (pkgproxy/server.mjs), which terminates TLS with the sandbox
// CA (installed in the guest at boot, guestSetup()) and allows only reads of
// known paths. Names resolve in the browser and the Wisp server, so no DNS
// query leaves either. Set NETWORK to false for a guest without network.
const NETWORK = true;
const WISP_URL = new URL("./wisp/", import.meta.url).href.replace(/^http/, "ws");
const CA_URL = new URL("./pkg/ca.crt", import.meta.url).href;
// Guest memory: the most a 32-bit kernel can have (4 GiB), and smaller sizes
// if the browser cannot reserve that much. The host gives the tab a page only
// when the guest first touches it, but keeps it until the VM stops (there is
// no balloon). On a device that reports less than 8 GB of RAM, unkernel's own
// choice for it (autoMemoryMiB(): 2 GiB, or less on small devices).
const MEMORY_MIB = 4096;
const MEMORY_FALLBACK_MIB = [3072, 2048, 1024, 512];
function memoryMiB() {
	const reported = globalThis.navigator?.deviceMemory;
	return reported && reported < 8 ? autoMemoryMiB().mib : MEMORY_MIB;
}
const WORK = "/home/user/work";
const BOOT_TIMEOUT_MS = 300_000;
/** A command's time limit when the tool gives none: 0, none (the badge's ■ stops it). */
const DEFAULT_TIMEOUT_S = 0;
/** Where a running command's process id is kept (for the badge's ■). */
const RUNS = "/tmp/sandbox-runs";
/** The commands running now: id -> { pidFile, abort, stopped }. */
const runs = new Map();
let runSeq = 0;
const DEFAULT_MAX_OUTPUT = 12_000;
// Servers started for previews (serve()): their process group, log and
// command per port, in the guest.
const SERVERS = "/tmp/sandbox-servers";
const DEFAULT_SERVE_WAIT_S = 180;

let vm = null;          // the running WorkerKernel
let booting = null;     // the boot in progress (a Promise of the VM)
let persistent = false; // whether the data disk is attached
let busy = 0;           // commands running

// --- the tool's entry point ------------------------------------------------------

/**
 * Called by the tool's script. Never rejects: Open WebUI does not answer the
 * server when the script throws, so the tool call would hang. Errors come
 * back as { ok: false, error }.
 */
export async function handle(req) {
	try {
		switch (req?.action) {
			case "run": return await withChatFiles(req, () => run(req));
			case "write": return await withChatFiles(req, () => writeFile(req));
			case "serve": return await withChatFiles(req, () => serve(req));
			case "share": return await withChatFiles(req, () => shareFile(req));
			case "reset": return await resetSandbox(req);
			case "status": return status();
			default: return { ok: false, error: `unknown action ${JSON.stringify(req?.action)}` };
		}
	} catch (e) {
		ui.set("error", messageOf(e));
		return { ok: false, error: messageOf(e) };
	}
}

/** Run `command` with bash in ~/work, limited to `timeout` seconds. */
async function run({ command, timeout, maxOutput }) {
	if (typeof command !== "string" || !command.trim()) return { ok: false, error: "empty command" };
	// 0: no limit. timeout(1) with 0 still runs it in its own process group (so ■ can stop all of it).
	const secs = clampInt(timeout, 0, 7 * 86400, DEFAULT_TIMEOUT_S);
	const limit = clampInt(maxOutput, 1000, 1_000_000, DEFAULT_MAX_OUTPUT);
	const t0 = performance.now();
	const { machine, bootMs } = await ensureVm();
	busy++;
	const id = `${Date.now()}-${++runSeq}`;
	const me = { pidFile: `${RUNS}/${id}.pid`, abort: new AbortController(), stopped: false };
	runs.set(id, me);
	ui.set("running", command);
	try {
		// The guest's timeout(1) ends the command and its children (its own
		// process group, whose id is timeout's pid, kept for ■) and keeps what
		// it printed so far; exit status 124. With a limit, the host's abort is
		// a backstop for a guest that stops answering.
		const abort = me.abort;
		const backstop = secs > 0 ? setTimeout(() => abort.abort(), (secs + 30) * 1000) : null;
		const started = performance.now();
		const wrapper = 'mkdir -p "${1%/*}" && echo $$ > "$1" && exec timeout -k 5 "$2" bash -lc "$3"';
		let r;
		try {
			r = await machine.exec("sh", ["-c", wrapper, "run", me.pidFile, String(secs), command], {
				cwd: WORK, signal: abort.signal, timeout: 60_000,
			});
		} catch (e) {
			if (me.stopped) {
				return { ok: true, exitCode: null, signal: "SIGKILL", stopped: true, stdout: "", stderr: "", ms: Math.round(performance.now() - t0), bootMs, persistent };
			}
			if (abort.signal.aborted) throw new Error(`the sandbox did not answer within ${secs + 30} s`);
			throw e;
		} finally {
			if (backstop) clearTimeout(backstop);
		}
		const ranMs = performance.now() - started;
		await flush(machine);
		const out = clip(r.stdout, limit);
		const err = clip(r.stderr, Math.max(1000, Math.floor(limit / 3)));
		return {
			ok: true,
			exitCode: r.exitCode,
			signal: r.signal,
			// 124: timeout(1) stopped it; 137: it needed the KILL after -k.
			timedOut: secs > 0 && !me.stopped && (r.exitCode === 124 || r.exitCode === 137) && ranMs >= secs * 1000 - 250,
			stopped: me.stopped,
			stdout: out.text,
			stderr: err.text,
			truncated: out.cut || err.cut,
			ms: Math.round(performance.now() - t0),
			bootMs,
			persistent,
		};
	} finally {
		runs.delete(id);
		if (vm) vm.exec("rm", ["-f", me.pidFile], { timeout: 10_000 }).catch(() => {});
		if (--busy === 0) ui.set("ready");
	}
}

/**
 * The badge's ■: stop the running commands. TERM to each command's process group,
 * KILL 3 s later; if the guest does not answer, the page stops waiting after 8 s.
 */
export async function stopCommands() {
	const all = [...runs.values()];
	if (!all.length || !vm) return;
	for (const r of all) r.stopped = true;
	// The ids are read once: a command's pid file goes when it ends, but what it
	// started in the background may still be in its process group, and gets the KILL.
	const script = 'pids=; for f in "$@"; do p=$(cat "$f" 2>/dev/null) && pids="$pids $p"; done; ' +
		'for p in $pids; do kill -TERM -- "-$p" "$p" 2>/dev/null; done; ' +
		'sleep 3; for p in $pids; do kill -KILL -- "-$p" 2>/dev/null; done; true';
	const give = setTimeout(() => all.forEach((r) => r.abort.abort()), 8000);
	try {
		await vm.exec("bash", ["-c", script, "stop", ...all.map((r) => r.pidFile)], { timeout: 15_000 });
	} catch { /* the page stops waiting anyway */ } finally {
		clearTimeout(give);
	}
}

/** Write `content` (text) to `path`, relative to ~/work, creating its directories. */
async function writeFile({ path, content }) {
	if (typeof path !== "string" || !path) return { ok: false, error: "empty path" };
	if (typeof content !== "string") return { ok: false, error: "content must be text" };
	const { machine, bootMs } = await ensureVm();
	busy++;
	ui.set("running", `write ${path}`);
	try {
		const r = await machine.exec("sh", ["-c", 'mkdir -p -- "$(dirname -- "$1")" && cat > "$1" && wc -c < "$1"', "sh", path], {
			cwd: WORK, input: content, timeout: 60_000,
		});
		await flush(machine);
		if (r.exitCode !== 0) return { ok: false, error: r.stderr.trim() || `exit status ${r.exitCode}` };
		return { ok: true, path, bytes: Number(r.stdout.trim()), bootMs, persistent };
	} finally {
		if (--busy === 0) ui.set("ready");
	}
}

/**
 * Start `command` (bash, in ~/work) in the background as the server of
 * `port`, stopping the one started before for that port; wait until the port
 * listens; and make it previewable from this tab. Without a command, only
 * the preview, for a server that already runs.
 */
async function serve({ command, port, path, wait }) {
	port = Number(port);
	if (!Number.isInteger(port) || port < 1 || port > 65535) return { ok: false, error: `bad port ${JSON.stringify(port)}` };
	const secs = clampInt(wait, 5, 900, DEFAULT_SERVE_WAIT_S);
	path = typeof path === "string" && path ? (path.startsWith("/") ? path : `/${path}`) : "/";
	const { machine, bootMs } = await ensureVm();
	const preview = await import("./preview-host.mjs");
	preview.attachPreviews(() => vm);
	busy++;
	ui.set("running", command ? `serve :${port}: ${command}` : `preview :${port}`);
	const t0 = performance.now();
	try {
		let started = false;
		if (typeof command === "string" && command.trim()) {
			// setsid: its own session and process group, so it outlives this exec
			// and the next start can stop all of it (kill -- -PGID).
			const script = `set -u
port=$1 cmd=$2 dir=${SERVERS}
mkdir -p "$dir"
if [ -s "$dir/$port.pid" ]; then
	old=$(cat "$dir/$port.pid")
	kill -TERM -- "-$old" 2>/dev/null
	for i in $(seq 1 20); do kill -0 -- "-$old" 2>/dev/null || break; sleep 0.25; done
	kill -KILL -- "-$old" 2>/dev/null
fi
printf '%s\n' "$cmd" > "$dir/$port.cmd"
setsid bash -lc "$cmd" > "$dir/$port.log" 2>&1 < /dev/null &
echo $! > "$dir/$port.pid"
`;
			const r = await machine.exec("bash", ["-c", script, "serve", String(port), command], { cwd: WORK, timeout: 60_000 });
			if (r.exitCode !== 0) return { ok: false, error: `could not start the server: ${r.stderr.trim() || `exit status ${r.exitCode}`}` };
			started = true;
		}
		// Wait for the port, as long as the server's processes live.
		let listening = false, exited = false;
		const deadline = performance.now() + secs * 1000;
		for (let i = 0; ; i++) {
			listening = await listens(machine, port);
			if (listening || performance.now() > deadline) break;
			if (started && i % 3 === 2) {
				// bash: dash's kill does not take "--" before a process group.
				const r = await machine.exec("bash", ["-c", `kill -0 -- "-$(cat ${SERVERS}/${port}.pid)" 2>/dev/null`], { timeout: 30_000 });
				if (r.exitCode !== 0) { exited = true; break; }
			}
			await new Promise((r) => setTimeout(r, 1000));
		}
		const log = await machine.exec("sh", ["-c", `tail -c 3000 ${SERVERS}/${port}.log 2>/dev/null`], { timeout: 30_000 });
		const result = { ok: true, port, started, listening, exited, log: log.stdout, logFile: `${SERVERS}/${port}.log`, ms: Math.round(performance.now() - t0), bootMs };
		if (!listening) return result;
		try {
			const { url } = await preview.openPreview(port, path);
			ui.addLink(port, url);
			ui.keepLinks(preview.previewLinks().map((l) => l.port)); // one preview origin: one port at a time
			return { ...result, url };
		} catch (e) {
			return { ...result, previewError: messageOf(e) };
		}
	} finally {
		if (--busy === 0) ui.set("ready");
	}
}

/** Whether something accepts TCP connections on the guest's 127.0.0.1:<port>. */
async function listens(machine, port) {
	try {
		const sock = await machine.connect(port, { signal: AbortSignal.timeout(10_000) });
		sock.close();
		return true;
	} catch {
		return false;
	}
}

function status() {
	return { ok: true, running: !!vm, booting: !!booting, persistent, busy, memoryMiB: vm?.memoryMiB };
}

// --- the VM ------------------------------------------------------------------------

/** The running VM, booting it first if needed; bootMs is set when this call booted it. */
async function ensureVm() {
	if (vm) return { machine: vm, bootMs: undefined };
	const t0 = performance.now();
	booting ??= boot().finally(() => { booting = null; });
	const machine = await booting;
	return { machine, bootMs: Math.round(performance.now() - t0) };
}

async function boot() {
	const support = await checkSupport();
	if (!support.ok) {
		throw new Error(`this browser cannot run the Linux sandbox (${support.problems.join("; ")}). ` +
			(jitOffHint() ?? "It needs WebAssembly JSPI: Chrome or Edge 137+, Firefox 153+ or Safari 27+."));
	}
	ui.set("booting");
	const opts = {
		worker: true,
		distro: DISTRO_URL,
		memoryMiB: memoryMiB(),
		memoryFallbackMiB: MEMORY_FALLBACK_MIB,
		log: (msg) => console.debug("[linux sandbox]", msg),
		...(NETWORK && { net: { kind: "net", backend: { kind: "wisp", servers: WISP_URL } } }),
	};
	let machine;
	try {
		machine = await createKernel({ ...opts, disks: [{ kind: "data", template: "bundled" }] });
		persistent = true;
	} catch (e) {
		if (!(e instanceof DiskInUseError || e?.name === "DiskInUseError")) throw e;
		console.warn("[linux sandbox] the data disk is in use by another tab: running without it");
		machine = await createKernel(opts);
		persistent = false;
	}
	machine.exited.then((res) => {
		if (vm === machine) vm = null;
		import("./preview-host.mjs").then((p) => p.closePreviewSockets(), () => {});
		console.info("[linux sandbox] stopped", res);
		ui.clearLinks(); // their servers stopped with the VM
		ui.set("off");
	});
	// The first exec waits for the guest's terminal server, i.e. for the boot.
	const r = await machine.exec("sh", ["-c", `mkdir -p ${WORK}`], { timeout: BOOT_TIMEOUT_MS });
	if (r.exitCode !== 0) throw new Error(`the sandbox booted, but ${WORK} could not be made: ${r.stderr}`);
	if (NETWORK) await guestSetup(machine);
	vm = machine;
	ui.set("ready");
	return machine;
}

/**
 * Trust the package proxy's CA in the guest (it terminates the guest's TLS
 * to the allowed hosts): the system bundle (curl, git, apt, pip, Python),
 * Node (NODE_EXTRA_CA_CERTS) and Python's certifi users (REQUESTS_CA_BUNDLE).
 * The CA is the site's, made by the proxy at its first start, so it is
 * installed here rather than in the image: every boot checks it, and only a
 * new one costs an update-ca-certificates. Also: git URLs over SSH use HTTPS.
 */
async function guestSetup(machine) {
	let ca;
	try {
		const res = await fetch(CA_URL, { credentials: "same-origin" });
		if (!res.ok) throw new Error(`HTTP ${res.status}`);
		ca = await res.text();
	} catch (e) {
		console.warn(`[linux sandbox] no CA from ${CA_URL} (${e.message}): HTTPS in the guest will fail. Logged in to Open WebUI?`);
		return;
	}
	const script = `set -e
crt=/usr/local/share/ca-certificates/sandbox-proxy.crt
new=$(cat)
if [ "$(cat "$crt" 2>/dev/null)" != "$new" ]; then
	mkdir -p /usr/local/share/ca-certificates
	printf '%s\n' "$new" > "$crt"
	update-ca-certificates >/dev/null 2>&1 || cat "$crt" >> /etc/ssl/certs/ca-certificates.crt
fi
env='NODE_EXTRA_CA_CERTS=/usr/local/share/ca-certificates/sandbox-proxy.crt
REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt'
printf '%s\n' "$env" | sed 's/^/export /' > /etc/profile.d/sandbox-proxy.sh
grep -q NODE_EXTRA_CA_CERTS /etc/environment 2>/dev/null || printf '%s\n' "$env" >> /etc/environment
for h in github.com gitlab.com codeberg.org; do
	git config --system --unset-all "url.https://$h/.insteadOf" || true
	git config --system --add "url.https://$h/.insteadOf" "git@$h:"
	git config --system --add "url.https://$h/.insteadOf" "ssh://git@$h/"
done
`;
	const r = await machine.exec("sh", ["-c", script], { user: "root", input: ca, timeout: 120_000 });
	if (r.exitCode !== 0) console.warn("[linux sandbox] guest network setup failed:", r.stderr);
}

/**
 * A Chromium browser new enough for JSPI that still lacks it has its JIT turned off for
 * this site: then WebAssembly is missing, or (Edge on Windows) runs in an interpreter
 * without JSPI. Edge does that in its "enhanced security" mode (for unfamiliar sites in
 * its balanced level, or as a company policy); Chrome when the site may not use the
 * V8 optimizer. How to fix it, or null.
 */
function jitOffHint() {
	const brands = navigator.userAgentData?.brands ?? [];
	const version = (name, re) =>
		Number(brands.find((b) => b.brand === name)?.version ?? re.exec(navigator.userAgent)?.[1] ?? 0);
	const site = location.origin;
	const edge = version("Microsoft Edge", /Edg\/(\d+)/);
	if (edge >= 137) {
		return `This is Microsoft Edge ${edge}, which has JSPI, so Edge's "enhanced security" mode is most likely on ` +
			`for this site: it turns off the JavaScript/WebAssembly JIT. Turn it off for ${site}: click the lock icon ` +
			`left of the address, switch off "Enhance security for this site" and reload; or in ` +
			`edge://settings/privacy, under "Enhance your security on the web", add ${site} to the exceptions. ` +
			`If your organization manages that setting, ask IT to add the site to the EnhanceSecurityModeBypassListDomains policy.`;
	}
	const chrome = version("Google Chrome", /Chrome\/(\d+)/) || version("Chromium", /Chromium\/(\d+)/);
	if (chrome >= 137) {
		return `This is a Chromium browser (${chrome}), which has JSPI, so its JavaScript optimizer (JIT) is most likely ` +
			`turned off for this site: allow ${site} in chrome://settings/content/v8 ("V8 optimizer") and reload. ` +
			`If your organization manages it, ask IT about the JavaScriptOptimizerAllowedForSites policy.`;
	}
	return null;
}

/** Write the guest's dirty pages to the data disk, so a closed tab loses nothing. */
async function flush(machine) {
	if (!persistent) return;
	try { await machine.exec("sync", [], { timeout: 30_000 }); } catch { /* best effort */ }
}

/** Stop the VM (after a sync). The next command boots it again. */
export async function shutdown() {
	const machine = vm ?? (booting ? await booting.catch(() => null) : null);
	if (!machine) return;
	await flush(machine);
	vm = null;
	await machine.stop({ reason: "shut down from the page" });
	ui.set("off");
}

/** Stop the VM and delete the saved files (the data disk). */
export async function resetFiles() {
	await shutdown();
	await resetDataDisk();
	ui.set("off", "files reset");
}

// --- files ---------------------------------------------------------------------------

const UPLOADS = `${WORK}/uploads`;
/** One entry per chat file copied into the guest (named by its id), holding its guest path: each is copied once. */
const UPLOAD_INDEX = "/home/user/.cache/sandbox-uploads";
/** The largest file moved into or out of the guest at once. */
const MAX_TRANSFER = 256 << 20;
const TYPES = {
	txt: "text/plain", md: "text/markdown", csv: "text/csv", tsv: "text/tab-separated-values", json: "application/json",
	html: "text/html", htm: "text/html", css: "text/css", js: "text/javascript", mjs: "text/javascript", ts: "text/plain",
	py: "text/x-python", sh: "text/x-shellscript", xml: "application/xml", yaml: "text/yaml", yml: "text/yaml", log: "text/plain",
	png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", gif: "image/gif", webp: "image/webp", svg: "image/svg+xml",
	pdf: "application/pdf", zip: "application/zip", gz: "application/gzip", tgz: "application/gzip", tar: "application/x-tar",
	xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
	docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
	mp3: "audio/mpeg", wav: "audio/wav", mp4: "video/mp4", sqlite: "application/vnd.sqlite3", db: "application/vnd.sqlite3",
};
const extOf = (name) => /\.([A-Za-z0-9]+)$/.exec(name)?.[1]?.toLowerCase() ?? "";
const contentType = (name) => TYPES[extOf(name)] ?? "application/octet-stream";
/**
 * Extensions Open WebUI may keep in a shared file's stored name: ones a browser never
 * runs as a page. Others (.html, .svg, .xml, anything unknown) are stored as "<name>.txt"
 * and renamed back: Open WebUI's /content/html route (open to admins' files, and used
 * for <file type="html"> in replies) serves a file with the type its stored name implies,
 * inline on Open WebUI's own origin, where a page from the guest must never run.
 */
const PASSIVE = new Set(Object.keys(TYPES).filter((e) => !["html", "htm", "svg", "xml"].includes(e)));
const baseName = (p) => p.replace(/\/+$/, "").split("/").pop() || p;
/** A file name the guest can take: no slashes or NULs, not "." or "..". */
const safeName = (n) => {
	const s = String(n ?? "").replace(/[\/\0]/g, "_").trim().slice(0, 200);
	return s === "." || s === ".." ? `_${s}` : s;
};
/** The page's Open WebUI login for API calls (the cookie goes along too). */
const authHeaders = () => {
	const t = globalThis.localStorage?.getItem("token");
	return t ? { Authorization: `Bearer ${t}` } : {};
};

/** Boot if needed and copy the chat's new attachments into the guest: what was copied, or null. */
async function copyChatFiles(files) {
	if (!Array.isArray(files) || !files.length) return null;
	try {
		const { machine } = await ensureVm();
		return await syncChatFiles(machine, files);
	} catch (e) {
		return { copied: [], failed: [{ name: "the chat's files", error: messageOf(e) }] };
	}
}

const withUploads = (r, u) => (u && (u.copied.length || u.failed.length) ? { ...r, uploads: u } : r);

/** Copy the chat's new attachments into the guest, then run the action; reports the copies. */
async function withChatFiles(req, action) {
	const uploads = await copyChatFiles(req.files);
	return withUploads(await action(), uploads);
}

/**
 * The tool's reset_sandbox: stop the VM (every process and server) and boot it again,
 * keeping its files; with `wipe`, delete its saved disk in between (the tool asked the
 * user first). The chat's attachments are copied into the new VM.
 */
async function resetSandbox({ wipe, files }) {
	const t0 = performance.now();
	if (wipe) await resetFiles();
	else await shutdown();
	const { bootMs } = await ensureVm();
	const r = { ok: true, wiped: !!wipe, persistent, bootMs, ms: Math.round(performance.now() - t0) };
	return withUploads(r, await copyChatFiles(files));
}

/**
 * Copy the chat's attached files that the guest does not have yet into
 * ~/work/uploads/ (a new name if one is taken). Files come from Open WebUI's
 * file store, fetched by this page with the user's login; a temporary chat's
 * files come as text or data URLs.
 */
async function syncChatFiles(machine, files) {
	const have = await machine.exec("sh", ["-c", 'mkdir -p -- "$1" && ls -1 -- "$1"', "sh", UPLOAD_INDEX], { timeout: 30_000 });
	const known = new Set(have.stdout.split("\n").filter(Boolean));
	const copied = [], failed = [];
	for (const f of files) {
		if (!f || typeof f !== "object" || !f.id) continue;
		const key = /^[A-Za-z0-9_.-]{1,120}$/.test(f.id) ? f.id : await sha1Hex(String(f.id));
		if (known.has(key)) continue;
		known.add(key);
		const name = safeName(f.name) || key;
		try {
			const bytes = await chatFileBytes(f);
			const path = await putNewFile(machine, UPLOADS, name, bytes, key);
			copied.push({ name, path, size: bytes.length });
		} catch (e) {
			failed.push({ name, error: messageOf(e) });
		}
	}
	if (copied.length) await flush(machine);
	return { copied, failed };
}

async function chatFileBytes(f) {
	if (typeof f.text === "string") return new TextEncoder().encode(f.text);
	const url = typeof f.dataUrl === "string" && f.dataUrl.startsWith("data:") ? f.dataUrl : `/api/v1/files/${encodeURIComponent(f.id)}/content`;
	const res = await fetch(url, { credentials: "same-origin", headers: url.startsWith("data:") ? {} : authHeaders() });
	if (!res.ok) throw new Error(`Open WebUI answered HTTP ${res.status}`);
	const n = Number(res.headers.get("content-length"));
	if (n > MAX_TRANSFER) throw new Error(`larger than ${MAX_TRANSFER >> 20} MiB`);
	const bytes = new Uint8Array(await res.arrayBuffer());
	if (bytes.length > MAX_TRANSFER) throw new Error(`larger than ${MAX_TRANSFER >> 20} MiB`);
	return bytes;
}

async function sha1Hex(s) {
	const d = new Uint8Array(await crypto.subtle.digest("SHA-1", new TextEncoder().encode(s)));
	return Array.from(d, (b) => b.toString(16).padStart(2, "0")).join("");
}

/** Write `bytes` to dir/name, or to "base (2).ext" and so on if that exists; returns the path. `key` records it in UPLOAD_INDEX. */
async function putNewFile(machine, dir, name, bytes, key = "") {
	const script = [
		"set -e",
		'dir=$1 name=$2 idx=$3 key=$4',
		'mkdir -p -- "$dir"',
		'base=${name%.*} ext=',
		'if [ -n "$base" ] && [ "$base" != "$name" ]; then ext=.${name##*.}; else base=$name; fi',
		'p=$dir/$name n=2',
		'while [ -e "$p" ]; do p="$dir/$base ($n)$ext"; n=$((n+1)); done',
		'cat > "$p"',
		'if [ -n "$key" ]; then mkdir -p -- "$idx"; printf "%s\\n" "$p" > "$idx/$key"; fi',
		'printf "%s" "$p"',
	].join("\n");
	const r = await machine.exec("sh", ["-c", script, "put", dir, name, UPLOAD_INDEX, key], { cwd: WORK, input: bytes, timeout: 600_000 });
	if (r.exitCode !== 0) throw new Error(r.stderr.trim() || `exit status ${r.exitCode}`);
	return r.stdout;
}

/** A guest file's bytes, or a directory as a .tar.gz (without node_modules): { bytes, name }. */
async function readOut(machine, path) {
	const kind = await machine.exec("sh", ["-c", 'if [ -d "$1" ]; then echo d; elif [ -e "$1" ]; then echo f; else echo none; fi', "kind", path], { cwd: WORK, timeout: 30_000 });
	const k = kind.stdout.trim();
	if (k === "none") throw new Error(`no such file or directory: ${path}`);
	const opts = { cwd: WORK, encoding: "buffer", maxBuffer: MAX_TRANSFER, timeout: 600_000 };
	let r;
	try {
		r = k === "d"
			? await machine.exec("sh", ["-c", 'cd -- "$(dirname -- "$1")" && tar -czf - --exclude=node_modules -- "$(basename -- "$1")"', "tar", path], opts)
			: await machine.exec("cat", ["--", path], opts);
	} catch (e) {
		if (/ENOBUFS/.test(messageOf(e))) throw new Error(`${path} is larger than ${MAX_TRANSFER >> 20} MiB`);
		throw e;
	}
	if (r.exitCode !== 0) throw new Error(new TextDecoder().decode(r.stderr).trim() || `exit status ${r.exitCode}`);
	return { bytes: r.stdout, name: k === "d" ? `${safeName(baseName(path))}.tar.gz` : safeName(baseName(path)) };
}

/** Put bytes into Open WebUI's file store as the user (no text extraction): the file object. */
async function uploadToOpenWebUI(bytes, name) {
	const stored = PASSIVE.has(extOf(name)) ? name : `${name}.txt`;
	const form = new FormData();
	form.append("file", new File([bytes], stored, { type: contentType(name) }));
	const res = await fetch("/api/v1/files/?process=false", {
		method: "POST", body: form, credentials: "same-origin", headers: { Accept: "application/json", ...authHeaders() },
	});
	const body = await res.json().catch(() => null);
	if (!res.ok || !body?.id) throw new Error(`Open WebUI did not take the file (HTTP ${res.status}${body?.detail ? `: ${body.detail}` : ""})`);
	if (stored === name) return { file: body, name };
	// Back to its real name (the name it downloads as); the stored path keeps the .txt.
	const ren = await fetch(`/api/v1/files/${encodeURIComponent(body.id)}/rename`, {
		method: "POST", credentials: "same-origin",
		headers: { Accept: "application/json", "Content-Type": "application/json", ...authHeaders() },
		body: JSON.stringify({ filename: name }),
	});
	const renamed = ren.ok ? await ren.json().catch(() => null) : null;
	return renamed?.id ? { file: { ...body, ...renamed }, name } : { file: body, name: stored };
}

/** The tool's share_file: a guest file (or a directory, as .tar.gz) into Open WebUI's file store. */
async function shareFile({ path }) {
	if (typeof path !== "string" || !path.trim()) return { ok: false, error: "empty path" };
	const { machine } = await ensureVm();
	busy++;
	ui.set("running", `share ${path}`);
	try {
		const out = await readOut(machine, path);
		const { file, name } = await uploadToOpenWebUI(out.bytes, out.name);
		return { ok: true, id: file.id, name, size: out.bytes.length, contentType: contentType(out.name), file };
	} finally {
		if (--busy === 0) ui.set("ready");
	}
}

/** For the badge's file browser: a directory's entries ({ dir, entries: [{ name, type, size }] }), directories first. */
async function listDir(machine, dir) {
	const r = await machine.exec("sh", ["-c", 'cd -- "$1" && pwd && find . -mindepth 1 -maxdepth 1 -printf "%y\\t%s\\t%f\\0"', "ls", dir], { cwd: WORK, timeout: 30_000 });
	if (r.exitCode !== 0) throw new Error(r.stderr.trim() || `cannot open ${dir}`);
	const nl = r.stdout.indexOf("\n");
	const cwd = r.stdout.slice(0, nl);
	const entries = r.stdout.slice(nl + 1).split("\0").filter(Boolean).map((line) => {
		const [type, size, ...rest] = line.split("\t");
		return { name: rest.join("\t"), type: type === "d" ? "dir" : "file", size: Number(size) };
	});
	entries.sort((a, b) => (a.type === b.type ? a.name.localeCompare(b.name) : a.type === "dir" ? -1 : 1));
	return { dir: cwd, entries };
}

/** The most results a search in the badge's file browser shows. */
const SEARCH_LIMIT = 200;

/**
 * For the badge's file browser: what under `dir` matches `term`, case-insensitively, by
 * name (find) or, with `contents`, by what is in the file (ripgrep, plain text); not
 * inside node_modules or .git. { results: [{ path (relative to dir), type, size }], more }.
 */
async function searchFiles(machine, dir, term, contents) {
	const script = contents
		? 'cd -- "$1" && rg -0 -l -i -F --hidden --no-messages -g "!node_modules" -g "!.git" --max-filesize 20M -- "$2" . ' +
			'| head -z -n "$3" | xargs -0 -r stat --printf "f\\t%s\\t%n\\0"'
		: 'cd -- "$1" && find . -mindepth 1 \\( -name node_modules -o -name .git \\) -prune -o -iname "*$2*" ' +
			'-printf "%y\\t%s\\t%P\\0" 2>/dev/null | head -z -n "$3"';
	// A name is matched as a glob: its own * ? [ ] \ count as themselves.
	const pattern = contents ? term : term.replace(/[[\]*?\\]/g, "\\$&");
	const r = await machine.exec("sh", ["-c", script, "search", dir, pattern, String(SEARCH_LIMIT + 1)], { cwd: WORK, timeout: 120_000 });
	if (r.exitCode !== 0) throw new Error(r.stderr.trim() || `cannot search ${dir}`);
	const results = r.stdout.split("\0").filter(Boolean).map((line) => {
		const [type, size, ...rest] = line.split("\t");
		return { path: rest.join("\t").replace(/^\.\//, ""), type: type === "d" ? "dir" : "file", size: Number(size) };
	});
	const more = results.length > SEARCH_LIMIT;
	results.length = Math.min(results.length, SEARCH_LIMIT);
	results.sort((a, b) => a.path.localeCompare(b.path));
	return { results, more };
}

/** Save bytes on the user's computer (the browser's download; never shown as a page here). */
function saveToComputer(bytes, name) {
	const url = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
	const a = document.createElement("a");
	a.href = url;
	a.download = name;
	document.body.append(a);
	a.click();
	a.remove();
	setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

// --- helpers -------------------------------------------------------------------------

function clampInt(v, lo, hi, dflt) {
	const n = Number.parseInt(v, 10);
	return Number.isFinite(n) && n > 0 ? Math.min(hi, Math.max(lo, n)) : dflt;
}

/** At most `limit` characters: the head and the tail, with a marker between. */
function clip(text, limit) {
	if (text.length <= limit) return { text, cut: false };
	const head = Math.floor(limit * 0.6);
	const tail = limit - head;
	const gone = text.length - head - tail;
	return { text: `${text.slice(0, head)}\n[... ${gone} characters cut ...]\n${text.slice(-tail)}`, cut: true };
}

function messageOf(e) {
	return String(e?.message ?? e);
}

// --- the status badge in the chat page -------------------------------------------------

const ui = (() => {
	let root = null;
	let label = null;
	let dot = null;
	let links = null;
	let miniDot = null;
	let mini = null;
	let halt = null;
	const MIN_KEY = "linux-sandbox-badge-minimized";
	const colors = { booting: "#d29922", ready: "#2ea043", running: "#1f6feb", off: "#8b949e", error: "#da3633" };

	function mount() {
		if (root || typeof document === "undefined") return;
		const host = document.createElement("div");
		host.id = "linux-sandbox-badge";
		host.setAttribute("data-file-drop-target", ""); // Open WebUI's chat drop zone leaves drops here to us
		host.style.cssText = "position:fixed;right:12px;bottom:12px;z-index:9999";
		const shadow = host.attachShadow({ mode: "open" });
		shadow.innerHTML = `
			<style>
				.b { display:flex; align-items:center; gap:8px; max-width:420px; padding:6px 10px; border-radius:999px;
					font:12px/1.3 system-ui,sans-serif; color:#e6edf3; background:rgba(22,27,34,.92);
					box-shadow:0 2px 8px rgba(0,0,0,.3) }
				.d { width:8px; height:8px; border-radius:50%; flex:none }
				.l { overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
				button { all:unset; cursor:pointer; opacity:.7; padding:0 2px }
				button:hover { opacity:1 }
				.p { display:flex; gap:6px }
				.p:empty { display:none }
				a { color:#58a6ff; text-decoration:none; white-space:nowrap }
				a:hover { text-decoration:underline }
				.m { display:flex; align-items:center; gap:5px; padding:4px 8px; border-radius:999px; opacity:1;
					font:600 11px/1 ui-monospace,monospace; color:#e6edf3; background:rgba(22,27,34,.92);
					box-shadow:0 2px 8px rgba(0,0,0,.3) }
				.m:hover { background:rgba(48,54,61,.95) }
				.m .d { width:7px; height:7px }
				.m[hidden], .b[hidden], button[hidden] { display:none }
				[data-a="halt"] { color:#ff7b72; opacity:.9 }
				.f { position:absolute; right:0; bottom:calc(100% + 8px); width:380px; max-width:calc(100vw - 24px);
					display:flex; flex-direction:column; max-height:min(60vh, 520px); border-radius:10px;
					font:12px/1.4 system-ui,sans-serif; color:#e6edf3; background:rgba(22,27,34,.97);
					box-shadow:0 4px 16px rgba(0,0,0,.4); border:1px solid #30363d }
				.f[hidden] { display:none }
				.f.drop { outline:2px dashed #58a6ff; outline-offset:-4px }
				.fh { display:flex; align-items:center; gap:6px; padding:8px 10px; border-bottom:1px solid #30363d }
				.fh .cwd { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; direction:rtl; text-align:left; color:#8b949e }
				.fl { overflow:auto; padding:4px 0 }
				.row { display:flex; align-items:center; gap:8px; padding:3px 10px }
				.row:hover { background:#21262d }
				.row .n { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
				.row.dir .n { cursor:pointer; color:#58a6ff }
				.row .s { color:#8b949e; white-space:nowrap }
				.fs { display:flex; align-items:center; gap:8px; padding:6px 10px; border-bottom:1px solid #30363d }
				.fs input[type="search"] { flex:1; min-width:0; box-sizing:border-box; padding:4px 8px; border-radius:6px;
					font:inherit; color:#e6edf3; background:#0d1117; border:1px solid #30363d; outline:none }
				.fs input[type="search"]:focus { border-color:#58a6ff }
				.fs label { display:flex; align-items:center; gap:4px; color:#8b949e; white-space:nowrap; cursor:pointer }
				.row.r .n { cursor:pointer }
				.row .n .in { color:#8b949e; margin-left:6px }
				.row.hit { background:#1f6feb33 }
				.fm { padding:6px 10px; border-top:1px solid #30363d; color:#8b949e }
				.fm:empty { display:none }
			</style>
			<div class="f" hidden>
				<div class="fh">
					<button data-a="up" title="Up one directory">↑</button>
					<span class="cwd"></span>
					<button data-a="refresh" title="Refresh">⟳</button>
					<button data-a="upload" title="Upload files from your computer into this directory (or drop them here)">Upload</button>
					<button data-a="close" title="Close">✕</button>
					<input type="file" multiple hidden>
				</div>
				<div class="fs">
					<input type="search" placeholder="Search names in this folder and below…" spellcheck="false" autocomplete="off">
					<label title="Search inside the files (plain text) instead of their names"><input type="checkbox"> contents</label>
				</div>
				<div class="fl"></div>
				<div class="fm"></div>
			</div>
			<div class="b" title="A Linux VM running in this browser tab (unkernel)">
				<span class="d"></span><span class="l"></span>
				<span class="p"></span>
				<button data-a="halt" title="Stop the running command" hidden>■</button>
				<button data-a="files" title="Files in the sandbox: download, upload">📁</button>
				<button data-a="stop" title="Shut the sandbox down (the next command boots it again)">⏻</button>
				<button data-a="reset" title="Shut down and delete the sandbox's saved files">⟲</button>
				<button data-a="min" title="Minimize this badge">−</button>
			</div>
			<button class="m" data-a="restore" hidden><span class="d"></span>&gt;_</button>`;
		dot = shadow.querySelector(".b .d");
		miniDot = shadow.querySelector(".m .d");
		mini = shadow.querySelector(".m");
		label = shadow.querySelector(".l");
		links = shadow.querySelector(".p");
		shadow.querySelector('[data-a="stop"]').onclick = () => shutdown().catch((e) => set("error", messageOf(e)));
		halt = shadow.querySelector('[data-a="halt"]');
		halt.onclick = () => {
			halt.disabled = true;
			stopCommands().catch(() => {}).finally(() => { halt.disabled = false; });
		};
		shadow.querySelector('[data-a="reset"]').onclick = () => {
			if (confirm("Delete all files of the Linux sandbox in this browser?")) resetFiles().catch((e) => set("error", messageOf(e)));
		};
		const badge = shadow.querySelector(".b");
		const panel = shadow.querySelector(".f");
		/** Minimized: only a small button (with the status dot) that brings the badge back. Kept across reloads. */
		const minimize = (on) => {
			badge.hidden = on;
			mini.hidden = !on;
			if (on) panel.hidden = true;
			try { on ? localStorage.setItem(MIN_KEY, "1") : localStorage.removeItem(MIN_KEY); } catch { /* no storage */ }
		};
		shadow.querySelector('[data-a="min"]').onclick = () => minimize(true);
		mini.onclick = () => minimize(false);
		let stored = null;
		try { stored = localStorage.getItem(MIN_KEY); } catch { /* no storage */ }
		minimize(stored === "1");
		files.init(shadow, () => minimize(false));
		document.body.append(host);
		root = host;
	}

	function set(state, detail) {
		mount();
		if (!root) return;
		const text = {
			booting: "Linux sandbox: booting…",
			ready: `Linux sandbox: ready${persistent ? "" : " (files not saved)"}`,
			running: `Linux sandbox: $ ${detail ?? "…"}`,
			off: `Linux sandbox: off${detail ? ` (${detail})` : ""}`,
			error: `Linux sandbox: ${detail ?? "error"}`,
		}[state];
		dot.style.background = colors[state];
		miniDot.style.background = colors[state];
		halt.hidden = !(state === "running" && runs.size > 0);
		label.textContent = text.length > 80 ? `${text.slice(0, 79)}…` : text;
		root.title = text;
		mini.title = `${text} (click to show)`;
	}

	/** The file browser above the badge. */
	const files = (() => {
		let panel, list, msg, cwdEl, picker, searchBox, inContents;
		let cwd = WORK;
		let searchSeq = 0;
		let searchTimer = null;
		const say = (t) => { msg.textContent = t ?? ""; };
		const size = (n) => n < 1024 ? `${n} B` : n < 1 << 20 ? `${(n / 1024).toFixed(1)} KB` : `${(n / (1 << 20)).toFixed(1)} MB`;
		const parentOf = (d) => d.replace(/\/[^/]*$/, "") || "/";
		const join = (d, n) => `${d === "/" ? "" : d}/${n}`;
		/** Run fn with a progress note; afterwards the note is what fn returned (a string), or nothing. */
		const busyDo = async (label, fn) => {
			say(label);
			try {
				const note = await fn();
				say(typeof note === "string" ? note : "");
			} catch (e) {
				say(`Error: ${messageOf(e)}`);
			}
		};
		const searching = () => searchBox.value.trim() !== "";
		/** Leave the search (navigation does), dropping a search still running. */
		const clearSearch = () => {
			clearTimeout(searchTimer);
			searchSeq++;
			searchBox.value = "";
		};

		function downloadButton(e, path) {
			const dl = document.createElement("button");
			dl.textContent = "⬇";
			dl.title = e.type === "dir" ? "Download as .tar.gz (without node_modules)" : "Download";
			dl.onclick = () => busyDo(`Downloading ${baseName(path)}…`, async () => {
				const { machine } = await ensureVm();
				const out = await readOut(machine, path);
				saveToComputer(out.bytes, out.name);
			});
			return dl;
		}

		/** The search results for the box's text, under the open directory. */
		async function search() {
			const term = searchBox.value.trim();
			const seq = ++searchSeq;
			if (!term) return show(cwd);
			const { machine } = await ensureVm();
			const r = await searchFiles(machine, cwd, term, inContents.checked);
			if (seq !== searchSeq) return; // a newer search, or the user left it
			list.replaceChildren();
			for (const e of r.results) {
				const row = document.createElement("div");
				row.className = `row ${e.type}`;
				row.classList.add("r");
				// The name first, then its folder (dimmed; a long one is cut, not the name).
				const n = document.createElement("span");
				n.className = "n";
				n.textContent = `${e.type === "dir" ? "📁" : "📄"} ${baseName(e.path)}`;
				const folder = e.path.includes("/") ? e.path.slice(0, e.path.lastIndexOf("/")) : "";
				if (folder) {
					const where = document.createElement("span");
					where.className = "in";
					where.textContent = `${folder}/`;
					n.append(where);
				}
				n.title = `${e.path}\n${e.type === "dir" ? "Open this folder" : "Show it in its folder"}`;
				const full = join(cwd, e.path);
				n.onclick = () => {
					clearSearch();
					if (e.type === "dir") return busyDo("Loading…", () => show(full));
					return busyDo("Loading…", () => show(parentOf(full), baseName(full)));
				};
				const s = document.createElement("span");
				s.className = "s";
				s.textContent = e.type === "dir" ? "" : size(e.size);
				row.append(n, s, downloadButton(e, full));
				list.append(row);
			}
			const what = (n) => (inContents.checked ? `${n === 1 ? "file" : "files"} containing` : `${n === 1 ? "name" : "names"} with`) + ` "${term}"`;
			const n = r.results.length;
			if (!n) return `No ${what(0)} here or below.`;
			return r.more ? `More than ${SEARCH_LIMIT} ${what(2)}: the first ${SEARCH_LIMIT} shown.` : `${n} ${what(n)}.`;
		}

		async function show(dir, highlight) {
			const { machine } = await ensureVm();
			const r = await listDir(machine, dir);
			cwd = r.dir;
			cwdEl.textContent = `\u200e${cwd}\u200e`; // left-to-right marks: the leading / stays in front
			cwdEl.title = cwd;
			list.replaceChildren();
			if (!r.entries.length) {
				const empty = document.createElement("div");
				empty.className = "row";
				empty.textContent = "(empty: drop files here to upload)";
				list.append(empty);
			}
			for (const e of r.entries) {
				const row = document.createElement("div");
				row.className = `row ${e.type}`;
				const n = document.createElement("span");
				n.className = "n";
				n.textContent = `${e.type === "dir" ? "📁" : "📄"} ${e.name}`;
				n.title = e.name;
				const s = document.createElement("span");
				s.className = "s";
				s.textContent = e.type === "dir" ? "" : size(e.size);
				if (e.type === "dir") n.onclick = () => { clearSearch(); return busyDo("Loading…", () => show(join(cwd, e.name))); };
				row.append(n, s, downloadButton(e, join(cwd, e.name)));
				list.append(row);
				if (highlight && e.name === highlight) {
					row.classList.add("hit");
					requestAnimationFrame(() => row.scrollIntoView({ block: "nearest" }));
				}
			}
		}

		async function upload(fileList) {
			const chosen = [...fileList];
			if (!chosen.length) return;
			await busyDo(`Uploading ${chosen.length} file(s)…`, async () => {
				const { machine } = await ensureVm();
				const names = new Set((await listDir(machine, cwd)).entries.map((e) => e.name));
				for (const f of chosen) {
					const name = safeName(f.name);
					if (f.size > MAX_TRANSFER) throw new Error(`${name} is larger than ${MAX_TRANSFER >> 20} MiB`);
					if (names.has(name) && !confirm(`Replace ${name} in ${cwd}?`)) continue;
					const r = await machine.exec("sh", ["-c", 'cat > "$1"', "sh", join(cwd, name)], { input: new Uint8Array(await f.arrayBuffer()), timeout: 600_000 });
					if (r.exitCode !== 0) throw new Error(r.stderr.trim() || `could not write ${name}`);
				}
				await flush(machine);
				await (searching() ? search() : show(cwd));
			});
		}

		function init(shadow, restore) {
			panel = shadow.querySelector(".f");
			list = shadow.querySelector(".fl");
			msg = shadow.querySelector(".fm");
			cwdEl = shadow.querySelector(".cwd");
			picker = shadow.querySelector('input[type="file"]');
			searchBox = shadow.querySelector('.fs input[type="search"]');
			inContents = shadow.querySelector('.fs input[type="checkbox"]');
			const toggle = () => {
				panel.hidden = !panel.hidden;
				if (!panel.hidden) busyDo(vm ? "Loading…" : "Starting the sandbox…", () => (searching() ? search() : show(cwd)));
			};
			shadow.querySelector('[data-a="files"]').onclick = toggle;
			shadow.querySelector('[data-a="close"]').onclick = () => { panel.hidden = true; };
			shadow.querySelector('[data-a="up"]').onclick = () => { clearSearch(); return busyDo("Loading…", () => show(parentOf(cwd))); };
			shadow.querySelector('[data-a="refresh"]').onclick = () => busyDo("Loading…", () => (searching() ? search() : show(cwd)));
			// Search as one types (after a pause), at once on Enter; Escape leaves it.
			const runSearch = () => busyDo(searching() ? "Searching…" : "Loading…", search);
			searchBox.addEventListener("input", () => {
				clearTimeout(searchTimer);
				searchTimer = setTimeout(runSearch, 350);
			});
			searchBox.addEventListener("keydown", (e) => {
				e.stopPropagation(); // the chat page's shortcuts stay out of the box
				if (e.key === "Enter") { clearTimeout(searchTimer); void runSearch(); }
				if (e.key === "Escape") { clearSearch(); void busyDo("Loading…", () => show(cwd)); }
			});
			searchBox.addEventListener("keyup", (e) => e.stopPropagation());
			inContents.onchange = () => { if (searching()) void runSearch(); };
			shadow.querySelector('[data-a="upload"]').onclick = () => picker.click();
			picker.onchange = () => { void upload(picker.files ?? []); picker.value = ""; };
			// Dropped files: into the open directory (the chat's own drop zone does not reach here).
			const badge = shadow.querySelector(".b");
			for (const el of [panel, badge, shadow.querySelector(".m")]) {
				el.addEventListener("dragover", (e) => {
					if (!e.dataTransfer?.types.includes("Files")) return;
					e.preventDefault();
					e.stopPropagation();
					e.dataTransfer.dropEffect = "copy";
					panel.classList.add("drop");
				});
				el.addEventListener("dragleave", () => panel.classList.remove("drop"));
				el.addEventListener("drop", (e) => {
					if (!e.dataTransfer?.files?.length) return;
					e.preventDefault();
					e.stopPropagation();
					panel.classList.remove("drop");
					const dropped = [...e.dataTransfer.files]; // the event's list empties once it returns
					restore();
					if (panel.hidden) { panel.hidden = false; cwd = UPLOADS; }
					void (async () => {
						try {
							const { machine } = await ensureVm();
							await machine.exec("mkdir", ["-p", cwd], { timeout: 30_000 });
						} catch { /* upload() reports it */ }
						await upload(dropped);
					})();
				});
			}
		}

		return { init };
	})();

	/** A link to the preview of a guest port (opens a new tab). */
	function addLink(port, url) {
		mount();
		if (!links) return;
		let a = links.querySelector(`a[data-port="${port}"]`);
		if (!a) {
			a = document.createElement("a");
			a.dataset.port = String(port);
			a.target = "_blank";
			a.rel = "noopener";
			a.textContent = `:${port} ↗`;
			a.title = `Open the preview of the sandbox's port ${port}`;
			links.append(a);
		}
		a.href = url;
	}

	/** Drop the preview links (when the VM stops). */
	function clearLinks() {
		links?.replaceChildren();
	}

	/** Keep only the links of these ports. */
	function keepLinks(ports) {
		for (const a of links?.querySelectorAll("a[data-port]") ?? []) if (!ports.includes(Number(a.dataset.port))) a.remove();
	}

	return { set, addLink, clearLinks, keepLinks };
})();
