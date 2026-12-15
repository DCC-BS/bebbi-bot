// SPDX-License-Identifier: MIT
// The sandbox's read-only egress proxy: the guest's apt, pip, npm, git and
// downloads from a few public hosts go through it, and nothing else.
//
//   guest ──(TCP to an allowed name, port 80 or 443)──> Wisp (wisp/server.mjs:
//   only the names of HOSTS below, all connected here) ──> this proxy
//     :80   plain HTTP, by Host header
//     :443  TLS, terminated here with a certificate for the name (the SNI),
//           signed by the sandbox CA that the guest trusts (bridge.mjs installs
//           it); the CA may only sign these names (name constraints)
//   ──> GET https://<the real host>/<path>
//   :8080  Caddy: /healthz, /ca.crt, /hosts (for the Wisp server)
//
// Upstream requests use the global fetch(). Behind a corporate proxy, run Node with
// NODE_USE_ENV_PROXY=1 and HTTPS_PROXY / NO_PROXY set, and give it the proxy's CA
// (NODE_EXTRA_CA_CERTS) if that proxy inspects TLS.
//
// Whole web domains can be allowed too (SANDBOX_WEB_DOMAINS, e.g. "bs.ch"): the
// domain and every name under it, any path and query, but GET and HEAD only,
// with no request body and the proxy's own headers. Their URLs reach those
// sites' servers, so data can leave in a URL to them (and only to them).
// SANDBOX_WEB_FULL_DOMAINS go further: every method, the request's body and
// headers (cookies, tokens) pass, and responses come back as they are
// (redirects too, for the client to follow). Data can leave to those sites
// in any form, and the guest can change what they let it change.
//
// What keeps data in the sandbox (every request is decrypted and checked here):
//   * Only reads. GET and HEAD, plus POST to git-upload-pack (the read side of
//     git's protocol: fetch and clone). Pushes (git-receive-pack), uploads,
//     publishing (npm publish is a PUT) are refused.
//   * Only known paths. Each host has the URL shapes of its packages, files
//     or repositories; query strings are refused except git's own.
//   * Fixed upstreams. The upstream URL is the host plus the checked path,
//     and its host is checked after it is built. Redirects are followed here,
//     only to listed hosts, and never passed to the guest.
//   * No credentials or other client headers go upstream: the proxy sends
//     its own fixed headers (for git, the protocol's few headers, checked).
//   * Package files are cached by URL: each file reaches upstream once, so
//     download counts (what a package's publisher can see) carry little.

import { execFile } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { createReadStream, createWriteStream, readFileSync } from "node:fs";
import { mkdir, readFile, rename, rm, stat, writeFile } from "node:fs/promises";
import http from "node:http";
import https from "node:https";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import tls from "node:tls";
import { promisify } from "node:util";

const run = promisify(execFile);
const CACHE_DIR = process.env.PKG_CACHE_DIR ?? "/cache";
const CA_DIR = process.env.PKG_CA_DIR ?? `${CACHE_DIR}/ca`;
// The Debian image's lists are snapshot.debian.org's at this date: a package
// version that deb.debian.org no longer has is taken from there.
const DEBIAN_SNAPSHOT = process.env.DEBIAN_SNAPSHOT ?? "20261116T000000Z";
const MAX_FILE_BYTES = Number(process.env.PKG_MAX_FILE_MB ?? 1024) * 1024 * 1024;
// Where the guest's connections arrive (the guest always uses 80 and 443). In Kubernetes the
// proxy listens on unprivileged ports and its Service maps 80 and 443 to them, so it needs no
// sysctl and no capability (PKG_GUEST_HTTP_PORT=8081, PKG_GUEST_HTTPS_PORT=8443).
const GUEST_HTTP_PORT = Number(process.env.PKG_GUEST_HTTP_PORT ?? 80);
const GUEST_HTTPS_PORT = Number(process.env.PKG_GUEST_HTTPS_PORT ?? 443);
const MAX_GIT_REQUEST_BYTES = 20 * 1024 * 1024;
const UA = "sandbox-pkg-proxy/2";

// Path pieces.
const SEG = "[A-Za-z0-9._+~%-]+";                     // a path segment of a file URL
const NAME = "[A-Za-z0-9_.-]+";                       // an owner or repository name
const REPO = `/(${NAME})/(${NAME})`;                   // /owner/repo
const GIT_REPO = `(?:/${NAME}){2,6}?(?:\\.git)?`;      // /owner/repo[.git], GitLab subgroups too

/** A git hosting site: clone and fetch over smart HTTP, read-only. */
const gitRules = [
	{ re: new RegExp(`^${GIT_REPO}/info/refs$`), query: /^service=git-upload-pack$/, git: true },
	{ re: new RegExp(`^${GIT_REPO}/git-upload-pack$`), git: true, post: true },
];

/**
 * The allowed hosts. `allow`: rules ({ re, query?, git?, post? }) for paths;
 * `immutable`: paths whose content never changes (cached on disk);
 * `redirects`: hosts a redirect may lead to (followed here);
 * `accept` and `rewrite`: for metadata (rewrite [from, to] in the body).
 */
const HOSTS = {
	"deb.debian.org": {
		allow: [{ re: new RegExp(`^/(debian|debian-security)/(dists|pool)(/${SEG})+$`) }],
		immutable: (p) => /\/pool\//.test(p) || /\/by-hash\//.test(p),
		// A pool file gone from the mirror (a superseded version): the
		// snapshot the image's package lists come from still has it.
		fallback: (p, status) => {
			const m = /^\/(debian|debian-security)\/(pool\/.*)$/.exec(p);
			return status === 404 && m ? `https://snapshot.debian.org/archive/${m[1]}/${DEBIAN_SNAPSHOT}/${m[2]}` : null;
		},
		redirects: ["snapshot.debian.org"],
	},
	"registry.npmjs.org": {
		allow: [
			// a package document: /name, /@scope/name, /@scope%2fname
			{ re: /^\/(@[a-z0-9][a-z0-9._~-]*(\/|%2[fF]))?[A-Za-z0-9][A-Za-z0-9._~-]*$/ },
			// a tarball: /name/-/name-1.2.3.tgz, /@scope/name/-/name-1.2.3.tgz
			{ re: /^\/(@[a-z0-9][a-z0-9._~-]*\/)?[A-Za-z0-9][A-Za-z0-9._~-]*\/-\/[A-Za-z0-9][A-Za-z0-9._~+-]*\.tgz$/ },
		],
		immutable: (p) => p.endsWith(".tgz"),
		// The abbreviated documents npm install uses (much smaller).
		accept: "application/vnd.npm.install-v1+json; q=1.0, application/json; q=0.8",
	},
	"pypi.org": {
		allow: [
			// a project's simple index (PEP 503), not the whole index
			{ re: /^\/simple\/[A-Za-z0-9][A-Za-z0-9._-]*\/?$/ },
			// the JSON API of a project or a release
			{ re: /^\/pypi\/[A-Za-z0-9][A-Za-z0-9._-]*(\/[A-Za-z0-9][A-Za-z0-9._+!-]*)?\/json\/?$/ },
		],
		normalize: (p) => (p.startsWith("/simple/") && !p.endsWith("/") ? `${p}/` : p),
		accept: "text/html, application/json;q=0.9",
		// pip.conf uses http://pypi.org (cheaper in the emulated CPU than
		// TLS): keep its file links on plain HTTP too.
		rewrite: ["https://files.pythonhosted.org/", "http://files.pythonhosted.org/"],
		rewriteIf: (req) => !req.socket.encrypted,
	},
	"files.pythonhosted.org": {
		allow: [{ re: new RegExp(`^/packages(/${SEG})+$`) }],
		immutable: () => true,
	},
	"github.com": {
		allow: [
			...gitRules,
			{ re: new RegExp(`^${REPO}/archive/(${SEG}/)*${SEG}\\.(tar\\.gz|zip)$`) },
			{ re: new RegExp(`^${REPO}/releases/(latest/download|download/${SEG})/${SEG}$`) },
		],
		redirects: ["github.com", "codeload.github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"],
	},
	"codeload.github.com": {
		allow: [{ re: new RegExp(`^${REPO}/(tar\\.gz|zip|legacy\\.tar\\.gz|legacy\\.zip)(/${SEG})+$`) }],
	},
	"raw.githubusercontent.com": {
		allow: [{ re: new RegExp(`^${REPO}(/${SEG})+$`) }],
	},
	"gitlab.com": { allow: gitRules },
	"codeberg.org": { allow: gitRules },
};

/**
 * Whole domains (SANDBOX_WEB_DOMAINS, comma-separated): the domain and every name
 * under it, read-only (GET and HEAD), any path and query. Not cached.
 */
const HOSTNAME = /^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/;
const domainList = (name) => {
	const list = (process.env[name] ?? "").split(",").map((d) => d.trim().toLowerCase().replace(/^\*?\./, "")).filter(Boolean);
	for (const d of list) if (!HOSTNAME.test(d)) throw new Error(`${name}: not a domain name: ${d}`);
	return list;
};
/** Read-only domains, and domains with full access (every method, body and headers). */
const WEB_READ_DOMAINS = domainList("SANDBOX_WEB_DOMAINS");
const WEB_FULL_DOMAINS = domainList("SANDBOX_WEB_FULL_DOMAINS");
const WEB_DOMAINS = [...new Set([...WEB_FULL_DOMAINS, ...WEB_READ_DOMAINS])];
const under = (host, list) => list.find((d) => host === d || host.endsWith(`.${d}`));
/** The web domain a name belongs to, if any. */
const webDomainOf = (host) => (HOSTNAME.test(host) ? under(host, WEB_DOMAINS) : undefined);
/** A name with full access (under a full domain; that wins over a read-only one). */
const isFull = (host) => HOSTNAME.test(host) && under(host, WEB_FULL_DOMAINS) !== undefined;
const WEB_FULL = { web: true, full: true, allow: [] };
const WEB = {
	web: true,
	// any path (the dot-segment check in handle() still applies) and any query; no POST
	allow: [{ re: /^\/[\x21-\x7e]*$/, query: /^[\x21-\x7e]*$/ }],
	passAccept: true,
};

// --- the sandbox CA and the hosts' certificates -----------------------------------------

const hostList = Object.keys(HOSTS);
/** What the Wisp server may connect: the hosts, and "*.<domain>" for a domain and the names under it. */
const wispList = [...hostList, ...WEB_DOMAINS.map((d) => `*.${d}`)];
await mkdir(CA_DIR, { recursive: true });
await mkdir(`${CACHE_DIR}/tmp`, { recursive: true });
await makeCA();
const contexts = new Map();
for (const host of hostList) contexts.set(host, await issue(host));
/** Certificates for names under the web domains, made at their first use. */
const webContexts = new Map();
const webContext = (host) => {
	if (!webContexts.has(host)) {
		if (webContexts.size >= 1000) webContexts.clear();
		const p = issue(host);
		p.catch(() => webContexts.delete(host));
		webContexts.set(host, p);
	}
	return webContexts.get(host);
};

async function makeCA() {
	// The CA may sign only the allowed names (nameConstraints; a DNS name there
	// covers the names under it too): a new list makes a new CA (the bridge
	// installs the current one at every boot).
	const names = [...hostList, ...WEB_DOMAINS];
	const listHash = createHash("sha256").update(names.join("\n")).digest("hex").slice(0, 16);
	const stamp = await readFile(`${CA_DIR}/hosts`, "utf8").catch(() => "");
	if (stamp !== listHash) {
		const permitted = names.map((h) => `permitted;DNS:${h}`).join(",");
		await run("openssl", ["req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
			"-keyout", `${CA_DIR}/ca.key`, "-out", `${CA_DIR}/ca.crt`, "-days", "3650", "-sha256",
			"-subj", "/CN=Linux sandbox package proxy CA",
			"-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
			"-addext", "keyUsage=critical,keyCertSign,cRLSign",
			"-addext", `nameConstraints=critical,${permitted}`]);
		await writeFile(`${CA_DIR}/hosts`, listHash);
		console.log(`new sandbox CA for ${names.join(", ")}`);
	}
}

/** A certificate for one name, signed by the sandbox CA: its TLS context. */
async function issue(host) {
	if (!HOSTNAME.test(host)) throw new Error(`not a host name: ${host}`);
	const dir = `${CACHE_DIR}/tmp/cert-${randomUUID()}`;
	await mkdir(dir);
	try {
		const key = `${dir}/k.key`, csr = `${dir}/c.csr`, crt = `${dir}/c.crt`, ext = `${dir}/c.ext`;
		await writeFile(ext, `subjectAltName=DNS:${host}\nextendedKeyUsage=serverAuth\nkeyUsage=critical,digitalSignature\nbasicConstraints=critical,CA:FALSE\n`);
		await run("openssl", ["req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
			"-keyout", key, "-out", csr, "-subj", `/CN=${host}`]);
		await run("openssl", ["x509", "-req", "-in", csr, "-CA", `${CA_DIR}/ca.crt`, "-CAkey", `${CA_DIR}/ca.key`,
			"-CAcreateserial", "-out", crt, "-days", "397", "-sha256", "-extfile", ext]);
		return tls.createSecureContext({ key: readFileSync(key), cert: readFileSync(crt), minVersion: "TLSv1.2" });
	} finally {
		await rm(dir, { recursive: true, force: true });
	}
}

// --- the listeners -----------------------------------------------------------------------

const onError = (req, res) => (e) => {
	log(req, 500, `error: ${e?.message ?? e}`);
	if (!res.headersSent) send(res, 502, `proxy error: ${e?.cause?.code ?? e?.message ?? e}\n`);
	else res.destroy();
};

// Plain HTTP from the guest (port 80): the host is the Host header.
http.createServer((req, res) => {
	const host = (req.headers.host ?? "").replace(/:80$/, "").toLowerCase();
	handle(req, res, host).catch(onError(req, res));
}).listen(GUEST_HTTP_PORT);

// TLS from the guest (port 443): the host is the SNI; the Host header must match.
https.createServer({
	SNICallback: (name, cb) => {
		const host = String(name).toLowerCase();
		const ctx = contexts.get(host);
		if (ctx) return cb(null, ctx);
		if (!webDomainOf(host)) return cb(new Error(`no certificate for ${name}`));
		webContext(host).then((c) => cb(null, c), (e) => cb(e));
	},
	ALPNProtocols: ["http/1.1"],
}, (req, res) => {
	const sni = String(req.socket.servername ?? "").toLowerCase();
	const host = (req.headers.host ?? "").replace(/:443$/, "").toLowerCase();
	if (host !== sni) return deny(req, res, 421, "the Host header does not match the TLS name");
	handle(req, res, host).catch(onError(req, res));
}).listen(GUEST_HTTPS_PORT);

// Caddy and the Wisp server.
http.createServer((req, res) => {
	const p = (req.url ?? "").replace(/^\/sandbox\/pkg(?=\/)/, "");
	if (p === "/healthz") return send(res, 200, "ok\n");
	if (p === "/hosts") return send(res, 200, `${JSON.stringify(wispList)}\n`, "application/json");
	if (p === "/ca.crt") return send(res, 200, readFileSync(`${CA_DIR}/ca.crt`, "utf8"), "application/x-pem-file");
	send(res, 404, "not found\n");
}).listen(Number(process.env.PORT ?? 8080), () =>
	console.log(`pkgproxy: ${hostList.join(", ")}; web domains read-only: ${WEB_READ_DOMAINS.join(", ") || "none"}, full: ${WEB_FULL_DOMAINS.join(", ") || "none"}; cache ${CACHE_DIR}; Debian snapshot ${DEBIAN_SNAPSHOT}`));

// --- requests ---------------------------------------------------------------------------

async function handle(req, res, host) {
	const conf = Object.hasOwn(HOSTS, host) ? HOSTS[host] : isFull(host) ? WEB_FULL : webDomainOf(host) ? WEB : null;
	if (!conf) return deny(req, res, 403, `host ${host || "(none)"} is not allowed`);
	const raw = req.url ?? "";
	const q = raw.indexOf("?");
	let path = q < 0 ? raw : raw.slice(0, q);
	const query = q < 0 ? "" : raw.slice(q + 1);
	if (!path.startsWith("/") || path.split("/").some((s) => s === "." || s === ".." || /%2e%2e|%00/i.test(s))) {
		return deny(req, res, 400, "bad path");
	}
	if (conf.full) return serveFull(req, res, host, path + (q < 0 ? "" : `?${query}`));
	if (path.endsWith("/info/refs") && query === "service=git-receive-pack") return deny(req, res, 403, "git push is not allowed");
	const rule = conf.allow.find((r) => r.re.test(path) && (r.query ? r.query.test(query) : query === "") &&
		(req.method === "POST" ? r.post : !r.post));
	if (!rule) {
		if (req.method !== "GET" && req.method !== "HEAD") return deny(req, res, 405, "read-only: GET and HEAD only");
		return deny(req, res, 403, query && conf.allow.some((r) => r.re.test(path)) ? "query string not allowed" : "not an allowed path");
	}
	if (req.method !== "GET" && req.method !== "HEAD" && !(rule.post && req.method === "POST")) {
		return deny(req, res, 405, "read-only: GET and HEAD only");
	}
	path = conf.normalize?.(path) ?? path;
	const target = upstreamUrl(host, path + (query ? `?${query}` : ""));
	if (rule.git) return serveGit(req, res, conf, host, target);
	if (conf.immutable?.(path)) return serveCached(req, res, conf, host, path, target);
	return serveMetadata(req, res, conf, path, target);
}

/** https://host + path, and make sure it is still on that host. */
function upstreamUrl(host, pathAndQuery) {
	const u = new URL(`https://${host}${pathAndQuery}`);
	if (u.protocol !== "https:" || u.hostname !== host || u.port !== "" || u.username || u.password) {
		throw new Error(`refusing upstream ${u.href}`);
	}
	return u.href;
}

/** fetch() following redirects only to `hosts` (a list, or a test of a name); never to anything else. */
async function fetchUpstream(url, hosts, init) {
	const ok = typeof hosts === "function" ? hosts : (h) => hosts.includes(h);
	for (let i = 0; i < 6; i++) {
		const r = await fetch(url, { ...init, headers: { "User-Agent": UA, ...init.headers }, redirect: "manual" });
		if (r.status < 300 || r.status >= 400 || !r.headers.get("location")) return r;
		await r.body?.cancel();
		const next = new URL(r.headers.get("location"), url);
		if (next.protocol !== "https:" || !ok(next.hostname)) throw new Error(`redirect to ${next.host} refused`);
		if (init.body) throw new Error("redirect of a request with a body refused");
		url = next.href;
	}
	throw new Error("too many redirects");
}

const hostsOf = (conf, host) => (conf.web ? (h) => webDomainOf(h) !== undefined : [host, ...(conf.redirects ?? [])]);

/** Metadata and other mutable files: not cached; conditional requests pass. */
async function serveMetadata(req, res, conf, path, target) {
	const host = new URL(target).hostname;
	const accept = conf.passAccept && typeof req.headers.accept === "string" ? req.headers.accept.slice(0, 512) : null;
	const headers = { Accept: accept ?? conf.accept ?? "*/*" };
	for (const h of ["if-none-match", "if-modified-since"]) if (req.headers[h]) headers[h] = req.headers[h];
	let r = await fetchUpstream(target, hostsOf(conf, host), { method: req.method, headers });
	const fb = conf.fallback?.(path, r.status);
	if (fb) {
		await r.body?.cancel();
		r = await fetchUpstream(fb, conf.redirects, { method: req.method, headers });
	}
	const out = pickHeaders(r);
	const rewrite = conf.rewrite && (conf.rewriteIf?.(req) ?? true) ? conf.rewrite : null;
	if (!rewrite || req.method === "HEAD" || r.status !== 200) {
		res.writeHead(r.status, out);
		log(req, r.status, "pass");
		if (req.method === "HEAD" || !r.body) return void res.end();
		return streamLimited(req, res, r.body);
	}
	const text = (await r.text()).replaceAll(rewrite[0], rewrite[1]);
	const body = Buffer.from(text);
	delete out["content-length"];
	// The rewrite changes the bytes: a validator of the original would lie.
	if (out.etag) out.etag = `W/${out.etag.replace(/^W\//, "")}`;
	res.writeHead(200, { ...out, "content-length": body.length });
	res.end(body);
	log(req, 200, `rewritten ${body.length} B`);
}

/** Package files: from the disk cache, or fetched once and stored. */
async function serveCached(req, res, conf, host, path, target) {
	const key = createHash("sha256").update(`${host}\n${path}`).digest("hex");
	const file = `${CACHE_DIR}/${key.slice(0, 2)}/${key}`;
	const st = await stat(file).catch(() => null);
	if (st) {
		res.writeHead(200, { "content-type": contentType(path), "content-length": st.size, etag: `"${key.slice(0, 32)}"` });
		log(req, 200, `hit ${st.size} B`);
		if (req.method === "HEAD") return void res.end();
		return pipeline(createReadStream(file), res);
	}
	// The file's own bytes: no transfer compression (files.pythonhosted.org
	// gzips .metadata files, and fetch() would decode them, so the upstream
	// length would not be the length of what is sent on).
	const init = { headers: { Accept: "*/*", "Accept-Encoding": "identity" } };
	let r = await fetchUpstream(target, hostsOf(conf, host), init);
	const fb = conf.fallback?.(path, r.status);
	if (fb) {
		await r.body?.cancel();
		r = await fetchUpstream(fb, conf.redirects, init);
	}
	// A length only for an undecoded body.
	const len = r.headers.get("content-encoding") ? NaN : Number(r.headers.get("content-length") ?? NaN);
	if (r.status !== 200 || !r.body) {
		await r.body?.cancel();
		res.writeHead(r.status === 200 ? 502 : r.status, { "content-type": "text/plain" });
		res.end(`upstream ${r.status}\n`);
		return log(req, r.status, "miss, not cached");
	}
	if (len > MAX_FILE_BYTES) {
		await r.body.cancel();
		return deny(req, res, 413, `file larger than ${MAX_FILE_BYTES} bytes`);
	}
	res.writeHead(200, { "content-type": contentType(path), ...(Number.isFinite(len) ? { "content-length": len } : {}), etag: `"${key.slice(0, 32)}"` });
	if (req.method === "HEAD") {
		await r.body.cancel();
		res.end();
		return log(req, 200, "miss (HEAD)");
	}
	// Stream to the client and into a temporary file; keep it only when complete.
	await mkdir(`${CACHE_DIR}/${key.slice(0, 2)}`, { recursive: true });
	const tmp = `${CACHE_DIR}/tmp/${randomUUID()}`;
	const disk = createWriteStream(tmp);
	let bytes = 0, diskOk = true;
	disk.on("error", () => { diskOk = false; });
	try {
		for await (const chunk of Readable.fromWeb(r.body)) {
			bytes += chunk.length;
			if (bytes > MAX_FILE_BYTES) throw new Error("file too large");
			if (diskOk) disk.write(chunk);
			if (!res.write(chunk)) await new Promise((ok) => res.once("drain", ok));
		}
		res.end();
		await new Promise((ok) => disk.end(ok));
		if (diskOk && (!Number.isFinite(len) || bytes === len)) await rename(tmp, file);
		else await rm(tmp, { force: true });
		log(req, 200, `miss ${bytes} B`);
	} catch (e) {
		disk.destroy();
		await rm(tmp, { force: true });
		res.destroy();
		log(req, 502, `miss failed: ${e?.message ?? e}`);
	}
}

/** git smart HTTP, read side only (the rule allows info/refs and git-upload-pack). */
async function serveGit(req, res, conf, host, target) {
	const headers = { "User-Agent": "git/2.47.3" };
	const ct = req.headers["content-type"];
	if (ct && /^application\/x-git-upload-pack-request$/.test(ct)) headers["Content-Type"] = ct;
	const accept = req.headers.accept;
	if (accept && /^application\/x-git-upload-pack-(result|advertisement)(,\s*\*\/\*)?$/.test(accept)) headers.Accept = accept;
	const ce = req.headers["content-encoding"];
	if (ce && /^(gzip|identity)$/.test(ce)) headers["Content-Encoding"] = ce;
	const gp = req.headers["git-protocol"];
	if (gp && /^version=[0-2]$/.test(gp)) headers["Git-Protocol"] = gp;
	let body;
	if (req.method === "POST") {
		if (headers["Content-Type"] === undefined) return deny(req, res, 415, "not a git-upload-pack request");
		const chunks = [];
		let n = 0;
		for await (const c of req) {
			n += c.length;
			if (n > MAX_GIT_REQUEST_BYTES) return deny(req, res, 413, "git request too large");
			chunks.push(c);
		}
		body = Buffer.concat(chunks);
	}
	const r = await fetchUpstream(target, hostsOf(conf, host), { method: req.method, headers, body });
	const out = pickHeaders(r);
	const cc = r.headers.get("cache-control");
	if (cc) out["cache-control"] = cc;
	res.writeHead(r.status, out);
	log(req, r.status, "git");
	if (req.method === "HEAD" || !r.body) return void res.end();
	return streamLimited(req, res, r.body);
}

/** Headers that belong to one connection (or that fetch() sets itself): never passed on. */
const HOP_HEADERS = new Set(["connection", "keep-alive", "proxy-connection", "proxy-authorization", "proxy-authenticate",
	"te", "trailer", "transfer-encoding", "upgrade", "host", "content-length", "accept-encoding", "expect"]);
const MAX_BODY_BYTES = 100 * 1024 * 1024;

/**
 * A full-access domain (SANDBOX_WEB_FULL_DOMAINS): the request as it came (method,
 * headers, body) to https://host, and the response as it is (status, headers, body;
 * a redirect goes back to the client, whose next request comes here again).
 */
async function serveFull(req, res, host, pathAndQuery) {
	const target = upstreamUrl(host, pathAndQuery);
	const headers = {};
	for (const [k, v] of Object.entries(req.headers)) if (!HOP_HEADERS.has(k)) headers[k] = Array.isArray(v) ? v.join(", ") : v;
	headers["user-agent"] ??= UA;
	let body;
	if (req.method !== "GET" && req.method !== "HEAD") {
		const chunks = [];
		let n = 0;
		for await (const c of req) {
			n += c.length;
			if (n > MAX_BODY_BYTES) return deny(req, res, 413, `request body larger than ${MAX_BODY_BYTES} bytes`);
			chunks.push(c);
		}
		if (n) body = Buffer.concat(chunks);
	}
	const r = await fetch(target, { method: req.method, headers, body, redirect: "manual" });
	const out = {};
	r.headers.forEach((v, k) => {
		if (!HOP_HEADERS.has(k) && k !== "set-cookie" && k !== "content-encoding") out[k] = v;
	});
	const cookies = r.headers.getSetCookie();
	if (cookies.length) out["set-cookie"] = cookies;
	// fetch() decoded the body: its length is known only for an undecoded one.
	const len = r.headers.get("content-length");
	if (len !== null && !r.headers.get("content-encoding")) out["content-length"] = len;
	res.writeHead(r.status, out);
	log(req, r.status, `full${body ? ` ${body.length} B sent` : ""}`);
	if (req.method === "HEAD" || !r.body) return void res.end();
	return streamLimited(req, res, r.body);
}

/** Stream a response body, cut off past MAX_FILE_BYTES. */
async function streamLimited(req, res, body) {
	let bytes = 0;
	try {
		for await (const chunk of Readable.fromWeb(body)) {
			bytes += chunk.length;
			if (bytes > MAX_FILE_BYTES) throw new Error("response too large");
			if (!res.write(chunk)) await new Promise((ok) => res.once("drain", ok));
		}
		res.end();
	} catch (e) {
		log(req, 502, `stream failed: ${e?.message ?? e}`);
		res.destroy();
	}
}

function pickHeaders(r) {
	const out = {};
	for (const h of ["content-type", "content-length", "etag", "last-modified", "content-disposition"]) {
		const v = r.headers.get(h);
		if (v !== null) out[h] = v;
	}
	// fetch() already decoded the body.
	if (r.headers.get("content-encoding")) delete out["content-length"];
	return out;
}

function contentType(path) {
	if (path.endsWith(".deb")) return "application/vnd.debian.binary-package";
	if (path.endsWith(".tgz") || path.endsWith(".tar.gz")) return "application/gzip";
	if (path.endsWith(".whl") || path.endsWith(".zip")) return "application/zip";
	return "application/octet-stream";
}

function deny(req, res, status, why) {
	log(req, status, why);
	send(res, status, `${why}\n`);
}

function send(res, status, body, type = "text/plain") {
	res.writeHead(status, { "content-type": type, "content-length": Buffer.byteLength(body) });
	res.end(body);
}

function log(req, status, what) {
	const host = req.socket.encrypted ? `https://${req.socket.servername}` : `http://${req.headers.host ?? ""}`;
	console.log(`${req.method} ${host}${req.url} ${status} ${what}`);
}
