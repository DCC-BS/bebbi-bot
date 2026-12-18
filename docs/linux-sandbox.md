# Linux sandbox

The model **Bebbi Bot Linux-Sandbox (Beta)** runs shell commands in a Linux VM that boots **in the user's browser
tab** ([unkernel](https://github.com/pithings/unkernel): a Linux kernel compiled to WebAssembly, with a Debian 13
image). The commands use the user's CPU and memory and never run on our servers. The VM has python3, node, git and the
usual tools, installs packages through a read-only proxy (apt, pip, npm, `git clone`), can preview a web app it serves,
and moves files between the chat and the VM.

It is a plain Open WebUI tool (`seeder/content/tools/linux_sandbox.py`) plus three small services. No import hook and no
change to Open WebUI.

Origin: the standalone project `unkernel-openwebui` (Docker Compose with Caddy). This page covers what is different
here; the architecture change is summarised in [linux-sandbox-architecture.md](linux-sandbox-architecture.md).

## How a command runs

1. The model calls `run_command` (or `write_file`, `start_server`, `share_file`, `reset_sandbox`).
2. The tool sends Open WebUI's `execute` event to the user's open chat page (the same mechanism `kdkp_office` uses for
   Pyodide). The page runs a small script that imports `/sandbox/bridge.mjs` from Open WebUI's own origin.
3. On the first command in a tab the bridge boots the VM in a Web Worker: the kernel (`/sandbox/unkernel/`, 13 MB) and
   the Debian image (`/sandbox/sandbox.erofs`, 176 MB, read in parts with range requests).
4. The bridge runs `timeout N bash -lc "<command>"` in `~/work` and returns exit code, stdout and stderr to the tool.
5. A badge in the bottom-right corner shows the VM's state (■ stops a command, 📁 opens a file panel, ⏻ shuts it down,
   ⟲ resets its files).

The VM's files live in the browser's IndexedDB for Open WebUI's origin: they survive reloads and are shared by the
user's chats in that browser. The server never sees them, except files the model hands over with `share_file`, which
are uploaded as the user's own files (like uploads; removed in Settings → Data Controls, by the janitor's rules, or in
Admin → Files).

## Components

| Where | What |
| --- | --- |
| `seeder/content/tools/linux_sandbox.py` | The tool: `run_command`, `write_file`, `start_server`, `share_file`, `reset_sandbox`. `requires_env: LINUX_SANDBOX_ENABLED` |
| `seeder/content/models/linux_sandbox.json` | Model `linux-sandbox` on Gemma 4 31B: the tool, `files_tool`, `fetch_url_tool`, native function calling, German system prompt. Pyodide's code interpreter is off on it (the sandbox replaces it). Same `requires_env` |
| `sandbox/web/` | Image `open-webui-sandbox-web`: Caddy with the bridge, the unkernel SDK and kernel, the Debian image (built in the Dockerfile by booting it in unkernel), the preview page and the preview relay |
| `sandbox/wisp/` | Image `open-webui-sandbox-wisp`: the guest's only network. A [Wisp](https://github.com/MercuryWorkshop/wisp-js) server that accepts TCP to the allowed names on ports 80 and 443 and connects every one of them to the package proxy |
| `sandbox/pkgproxy/` | Image `open-webui-sandbox-pkgproxy`: the read-only package proxy. Terminates the guest's TLS with its own CA, allows only reads of known package and git paths, caches files |
| `.github/workflows/build-sandbox.yml` | Builds the three images (manual or on a merge to `main` that touches `sandbox/`) |
| Deployment repository, `apps/ki-app-openweb-ui` | `templates/linux-sandbox.yaml`, `templates/httproute-sandbox.yaml`, `linuxSandbox:` in `values.yaml`, `LINUX_SANDBOX_ENABLED` in `templates/seeder.yaml` |

```
browser ──> Airlock ──> Envoy Gateway ──> chat host /            open-webui            (unchanged)
                                    ├──> chat host /sandbox/*     sandbox-web :80        files: bridge, kernel, image
                                    ├──> chat host /sandbox/wisp  sandbox-web ──> sandbox-wisp ──> sandbox-pkgproxy ──> proxy.bs.ch ──> Debian, PyPI, npm, GitHub, ...
                                    └──> preview host /*          sandbox-web :81        only a relay to the chat tab
sandbox-web ──> open-webui   login check (forward_auth on /api/v1/auths/) for /sandbox/wisp and /sandbox/pkg
```

## Changes against the standalone project

- **Seeder instead of `setup.py`.** Tool and model are seeded like every other resource, public read grant included,
  and only where `LINUX_SANDBOX_ENABLED` is set. The tool's user-visible text (status lines, the reset confirmation, the
  preview embed) is German; text the model reads stays English. The badge and file panel of `bridge.mjs` are still
  English (see "Open points").
- **Caddy (`sandbox/web/`)** reads its upstreams from the environment (`OPEN_WEBUI_UPSTREAM`, `SANDBOX_WISP_UPSTREAM`,
  `SANDBOX_PKG_UPSTREAM`), answers `/healthz` (and `/__sandbox/healthz` on the preview site) for probes, and runs as
  UID 1001 on ports 8080 and 8081. In the cluster only `/sandbox` reaches it; its catch-all to Open WebUI is unused.
- **Package proxy** listens for the guest on `PKG_GUEST_HTTP_PORT` and `PKG_GUEST_HTTPS_PORT` (8081 and 8443 here; the
  Service maps 80 and 443 to them), so it needs neither root nor the `net.ipv4.ip_unprivileged_port_start` sysctl. It
  reaches the internet through `proxy.bs.ch` (`NODE_USE_ENV_PROXY=1`) and trusts the tenant CA bundle.
- **Previews on a host name of their own.** The standalone project gives each guest port its own origin
  (`p<port>.<host>`, wildcard DNS and certificate) or one origin on another port of the chat's host name. Neither fits
  the gateway (one listener per name, port 443 only) behind Airlock. `preview-host.mjs` and `preview.js` therefore use
  the first entry of `SANDBOX_PREVIEW_ORIGINS` when `SANDBOX_PREVIEW_HOST` is empty, whatever its host name: one preview
  origin such as `https://chat-preview.kdkp.intranet.bs.ch`, which shows one guest port at a time (the last one a tab
  started). On a host name of its own the previewed app shares no cookies with the chat at all.

## Deployment

All in `apps/ki-app-openweb-ui` of the deployment repository; `linuxSandbox.enabled` is false on every stage.

Before switching it on:

1. **Images.** Run *Actions → Build & Push Linux sandbox images* and put the three `tag@sha256` lines of the run summary
   into `linuxSandbox.{web,wisp,pkgproxy}.image.tag`. The template fails while one is empty.
2. **Egress.** `proxy.bs.ch` must allow, on 443: `deb.debian.org`, `snapshot.debian.org`, `pypi.org`,
   `files.pythonhosted.org`, `registry.npmjs.org`, `github.com`, `codeload.github.com`, `raw.githubusercontent.com`,
   `objects.githubusercontent.com`, `release-assets.githubusercontent.com`, `gitlab.com`, `codeberg.org`.
3. **The chat origin.** `linuxSandbox.chatOrigin` is the stage's `WEBUI_URL` (the WAF name users open). The preview relay
   answers only that origin.
4. **Previews (optional).** Add `chat-preview` to `dns-management.prefixes` (a listener and a cluster DNS name), have its
   name added to the listener certificate (`<release>-tls`, issued by the platform), map a public name to it in Airlock,
   and set `linuxSandbox.previewOrigin` to that public name. Without these leave `previewOrigin` empty: `start_server`
   then tells the model that previews are not set up, and everything else works.

Then set `linuxSandbox.enabled: true` in the stage file. The next sync starts the services, adds the routes, and the
seeder (PostSync) seeds the tool and the model.

Check it, logged in to the chat in the same browser:

- `https://<chat>/sandbox/bridge.mjs` returns 200; `https://<chat>/sandbox/pkg/ca.crt` returns the certificate (401 when
  logged out).
- `https://<chat>/sandbox/` is a small test page that runs commands in the same VM without a model. Run `uname -a`,
  then `pip install -q six && python3 -c 'import six'`, then `curl -sS -m 10 https://example.com/` (must fail).

### What the gateway must pass

- **WebSockets** on `/sandbox/wisp`, open as long as a VM runs. Its rule has no request timeout. Envoy's stream idle
  timeout (the tenant gateway's ClientTrafficPolicy) and Airlock's idle timeout still apply; the guest's network has no
  keepalive of its own, so a VM that stays quiet longer than those loses its connections and a command must be run
  again.
- **Range requests** unchanged on `/sandbox/` (the image is read in parts), no compression by a proxy in between.
- **No request buffering** on `/sandbox` (a BackendTrafficPolicy with `requestBuffer` breaks the WebSocket, as on the
  main route).

## Network and data protection

The guest's only way out is Wisp, and Wisp's only way out is the package proxy:

- Wisp accepts only the proxy's allowed names on ports 80 and 443, resolves them itself (no DNS query from the guest
  leaves), and connects all of them to the proxy. NetworkPolicy `sandbox-wisp` enforces the same in the cluster: ingress
  only from `sandbox-web`, egress only to `sandbox-pkgproxy` and DNS. NetworkPolicy `sandbox-pkgproxy` accepts only
  Wisp and the web pod.
- The proxy decrypts every request with the sandbox CA (an X.509 name constraint limits it to the allowed names; it is
  made at the first start and kept on the `sandbox-pkgcache` volume). It allows only `GET`/`HEAD` (and git's
  `git-upload-pack`) of known paths per host, sends its own fixed headers (no tokens planted in the guest reach a
  registry), follows redirects itself, only to listed hosts, and caches package files.
- `/sandbox/wisp` and `/sandbox/pkg/` need a valid Open WebUI login (Caddy's `forward_auth`); the cookie stops at Caddy.
- **Web domains** (`linuxSandbox.pkgproxy.webDomains` read-only, `webFullDomains` every method) open whole sites to the
  guest. Both are empty here: inside the canton's network a name under `bs.ch` can resolve to an internal service, which
  model-written code in a user's browser would then reach through the proxy. Decide that per domain. When you allow one,
  also name it in the model's system prompt (`models/linux_sandbox.json`), which says now that no other sites are
  reachable.
- What remains: npm, PyPI and GitHub publishers see download counts, so a prompt injection could signal data through
  the order of fetched packages. The cache keeps that slow; it cannot close it. Removing those hosts from `HOSTS` in
  `sandbox/pkgproxy/server.mjs` closes it at the cost of the features.

Previews: the app's JavaScript runs in the user's browser, confined to its own origin by a CSP the relay sets on every
response, in a sandboxed iframe without popups or top navigation; it cannot call Open WebUI's API. WebRTC and DNS
prefetching are not covered by CSP. Leave `previewOrigin` empty if that matters.

## Our other features

- **Personal data check before tool calls** ([pii-tool-approval.md](pii-tool-approval.md)) also scans `run_command`
  and `write_file` arguments. A command or a file with names or addresses opens the confirmation dialog like any tool.
- **Upload limit.** `share_file` uploads through `/api/v1/files`, so the gateway's 55 MiB body limit applies (the bridge
  itself allows 256 MiB). Larger results fail with HTTP 413; the user can still download them from the badge's 📁.
- **CSP** ([csp.md](csp.md)). The test stage's report-only policy allows what the sandbox needs. An enforced policy must
  keep `script-src 'unsafe-eval'` (or `'wasm-unsafe-eval'`), `worker-src 'self' blob:`, `connect-src 'self'` with
  `wss:`, and `frame-src 'self'` (preview page and relay holder). `preview.html` and `relays.html` set their own policy.
- **Hidden iframe controls** (`ui/visibility.json`) do not matter: the preview embed only needs Open WebUI's defaults.
- **Airlock WAF.** The Wisp WebSocket carries binary frames, and the bridge loads the image with many range requests.
  If the WAF blocks them, the WAF report ([waf-reports.md](waf-reports.md)) shows it.

## Users' browsers

- WebAssembly JSPI: **Chrome or Edge 137+** (Firefox 153+, Safari 27+). Otherwise the tool tells the model the browser
  cannot run it.
- JSPI needs the browser's JIT. Edge's *enhanced security mode* turns it off for unfamiliar sites. For managed clients
  add the chat's domain to `EnhanceSecurityModeBypassListDomains` (Chrome: `JavaScriptOptimizerAllowedForSites`).
- The VM takes up to 4 GiB of the tab's memory, as the guest uses it (less on devices that report under 8 GB). One CPU:
  Open WebUI is not cross-origin isolated, on purpose.
- The chat tab is the VM. Closing or reloading it stops running commands and previews.

## Operations

- **Updates.** A new unkernel release: `UNKERNEL_REF` and `UNKERNEL_WASM_SHA256` in `sandbox/web/Dockerfile`, and the
  matching `linuxSandbox.pkgproxy.debianSnapshot`. Browsers pick up new files at their next page load (`Cache-Control:
  no-cache` with ETags). A user's saved disk keeps their changes on top of a new image; ⟲ on the badge resets it.
- **Package cache.** `sandbox-pkgcache` is never pruned. To drop files older than 30 days:
  `kubectl exec deploy/sandbox-pkgproxy -- find /cache -mindepth 2 -maxdepth 2 -type f -regex '/cache/[0-9a-f][0-9a-f]/[0-9a-f]\{64\}' -mtime +30 -delete`.
  Keep `/cache/ca/`.
- **Logs.** `kubectl logs deploy/sandbox-pkgproxy` lists what the sandboxes fetched (paths, no user names).
- **Off.** `linuxSandbox.enabled: false`. The seeder then skips the tool and model but does not delete them: add them to
  `seeder/content/removed.json` to remove them.

## Troubleshooting

| Symptom | Cause |
| --- | --- |
| *"the Linux sandbox runs in the user's browser and needs an open chat"* | The call came without a chat page (API, background task). |
| *"this browser cannot run the Linux sandbox (… no JSPI)"* | Old browser, or the JIT is off for the site (Edge enhanced security). See "Users' browsers". |
| A 404 for `sandbox.erofs` or `bridge.mjs` | The `/sandbox` route is missing: `linuxSandbox.enabled`, `templates/httproute-sandbox.yaml`. |
| apt, pip, npm: connection refused or certificate errors | `/sandbox/pkg/ca.crt` must return 200 logged in; the WebSocket on `/sandbox/wisp` must pass; `kubectl logs deploy/sandbox-pkgproxy` for upstream errors (proxy allow list). |
| The network breaks after some quiet minutes | Idle timeout of Envoy or Airlock on the WebSocket. |
| *"previews are set up for the chat at X, but this page is Y"* | `linuxSandbox.chatOrigin` differs from the address users open. |
| *"the preview origin … did not answer"* | Preview DNS, certificate, WAF mapping or route: `https://<preview>/__sandbox/relay.html` must load. |
| `share_file`: HTTP 413 | Over the gateway's upload limit (`gateway.uploadBodyLimit`). |

## Open points

- The badge and file panel (`sandbox/web/www/bridge.mjs`) are English; every other user-visible text is German.
- Per-port preview origins (several previews at once) need a wildcard listener, certificate and WAF mapping.
- A keepalive on the Wisp WebSocket would make the guest's network independent of idle timeouts in between.
- No e2e test: the tool's logic is unit-tested (`tests/seeder/content/test_linux_sandbox_tool.py`); the browser side is
  tested by hand with the `/sandbox/` page.
