// The guest's only network: a Wisp proxy that accepts TCP to the package
// proxy's allowed names (ports 80 and 443; "*.d" in its list is the domain d
// and every name under it) and connects every one of them to
// the package proxy (pkgproxy/server.mjs), never to the real host. The proxy
// terminates TLS, allows only reads, and fetches from the real host itself.
// Everything else is refused: other names, raw addresses, other ports, UDP.
// Names are resolved here (dns_method), so the guest's lookups never reach a
// DNS server.
import http from "node:http";
import dns from "node:dns/promises";
import { server as wisp, logging } from "@mercuryworkshop/wisp-js/server";

const PROXY_HOST = process.env.PKG_PROXY_HOST ?? "pkgproxy";
const PROXY_CONTROL = process.env.PKG_PROXY_CONTROL ?? `http://${PROXY_HOST}:8080`;
const PORT = Number(process.env.PORT ?? 8080);

// The allowed names: the package proxy's list (one source of truth).
let hosts;
for (let i = 0; ; i++) {
	try {
		hosts = await (await fetch(`${PROXY_CONTROL}/hosts`)).json();
		if (Array.isArray(hosts) && hosts.length) break;
	} catch (e) {
		if (i % 10 === 0) console.log(`waiting for ${PROXY_CONTROL}/hosts: ${e.message}`);
	}
	await new Promise((r) => setTimeout(r, 1000));
}
const escape = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const exact = new Set(hosts.filter((h) => !h.startsWith("*.")).map((h) => h.toLowerCase()));
const domains = hosts.filter((h) => h.startsWith("*.")).map((h) => h.slice(2).toLowerCase());
const patterns = [
	...[...exact].map((h) => new RegExp(`^${escape(h)}$`, "i")),
	...domains.map((d) => new RegExp(`^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\\.)*${escape(d)}$`, "i")),
];
const isAllowed = (name) => patterns.some((re) => re.test(name));

const o = wisp.options;
o.hostname_whitelist = patterns;
o.port_whitelist = [80, 443];
o.allow_direct_ip = false;          // names only, never a raw address
o.allow_private_ips = true;         // the package proxy's container address is private
o.allow_loopback_ips = false;
o.allow_udp_streams = false;
o.allow_tcp_streams = true;
o.stream_limit_total = Number(process.env.WISP_STREAM_LIMIT ?? 64);
o.stream_limit_per_host = Number(process.env.WISP_STREAM_LIMIT ?? 64);
o.dns_ttl = 30;
o.dns_method = async (hostname) => {
	if (!isAllowed(hostname)) throw new Error(`refused: ${hostname}`);
	const { address } = await dns.lookup(PROXY_HOST, { family: 4 });
	return address;
};
o.parse_real_ip_from = [];          // behind Caddy
logging.set_level(logging.INFO);

const srv = http.createServer((req, res) => {
	res.writeHead(req.url === "/healthz" ? 200 : 426, { "content-type": "text/plain" });
	res.end(req.url === "/healthz" ? "ok\n" : "websocket only\n");
});
srv.on("upgrade", (req, socket, head) => {
	// Only the Wisp endpoint; wsproxy paths (/.../host:port) are refused.
	if (!/^\/sandbox\/wisp\/?$/.test(req.url ?? "")) return socket.destroy();
	req.url = "/";
	wisp.routeRequest(req, socket, head);
});
srv.listen(PORT, () => console.log(`wisp: ${exact.size} names${domains.length ? ` and ${domains.map((d) => `*.${d}`).join(", ")}` : ""} (ports 80, 443) -> ${PROXY_HOST}; listening on ${PORT}`));
