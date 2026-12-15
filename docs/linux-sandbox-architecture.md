# Architecture change: Linux sandbox in Bebbi Bot

Status: implemented, **off on every stage** (`linuxSandbox.enabled: false`). Feature page: [linux-sandbox.md](linux-sandbox.md).

## In one paragraph

Bebbi Bot gets an optional model, **Bebbi Bot Linux-Sandbox (Beta)**, that runs shell commands in a Linux VM. The VM
does **not** run in the cluster: it boots in the user's browser tab (unkernel, a Linux kernel compiled to WebAssembly)
and uses the user's CPU and memory. The cluster gains three small services (two stateless, one with a cache volume) that serve the VM's
files, give the VM a tightly fenced network (read-only package downloads), and relay app previews. Open WebUI itself,
its database, its image and its hooks are unchanged; the tool and model arrive through the seeder like all other
content.

## Before and after

### Before

```mermaid
flowchart LR
    B[Browser] --> A[Airlock WAF] --> G[Envoy Gateway<br/>ListenerSet: chat, firecrawl]
    G -->|chat host /*| OW[open-webui<br/>Deployment]
    OW --> R[(open-webui-redis)]
    OW --> PG[(Postgres / S3 / pgvector)]
    OW --> FC[firecrawl stack]
    OW --> KIS[KIS model APIs]
    S[seeder Job<br/>PostSync] -->|REST API| OW
```

### After

```mermaid
flowchart LR
    B[Browser<br/>chat tab runs the VM] --> A[Airlock WAF] --> G[Envoy Gateway<br/>ListenerSet: chat, firecrawl,<br/>chat-preview optional]
    G -->|chat host /*| OW[open-webui]
    G -->|chat host /sandbox/*| W[sandbox-web<br/>Caddy :80]
    G -->|preview host /*| WP[sandbox-web<br/>Caddy :81 preview relay]
    W -->|forward_auth /api/v1/auths/| OW
    W -->|/sandbox/wisp WebSocket| WI[sandbox-wisp]
    W -->|/sandbox/pkg/ca.crt| PP
    WI -->|TCP 80/443, allowed names only| PP[sandbox-pkgproxy<br/>+ PVC sandbox-pkgcache]
    PP -->|HTTPS via proxy.bs.ch| EXT[deb.debian.org, PyPI, npm,<br/>GitHub, GitLab, Codeberg]
    S[seeder Job] -->|+ tool linux_sandbox<br/>+ model linux-sandbox| OW
```

What happens on a call: the model calls `run_command` → Open WebUI's tool sends an `execute` event to the user's chat
page → the page imports `/sandbox/bridge.mjs` and runs the command in the VM in that tab → the result goes back to the
tool and the model. The server never executes the command.

## New components

| Component | Kind | Image (built in kdkp-open-web-ui) | Replicas | State | Purpose |
| --- | --- | --- | --- | --- | --- |
| `sandbox-web` | Deployment + Service (80→8080, 81→8081) | `ghcr.io/dcc-bs/open-webui-sandbox-web` (Caddy) | 2 | none (emptyDir) | Serves the VM's files at `/sandbox/` (bridge, 13 MB kernel, 176 MB Debian image via range requests); login check before the VM's network; preview relay site |
| `sandbox-wisp` | Deployment + Service (8080) | `ghcr.io/dcc-bs/open-webui-sandbox-wisp` (Node) | 1 | none | The VM's only network: one WebSocket per VM carrying TCP streams, allowed names on ports 80/443 only, all sent to the package proxy |
| `sandbox-pkgproxy` | Deployment (Recreate) + Service (8080; 80→8081, 443→8443) | `ghcr.io/dcc-bs/open-webui-sandbox-pkgproxy` (Node) | 1 | PVC `sandbox-pkgcache` (RWO, 20 Gi) | Read-only package/git proxy: terminates the VM's TLS with its own name-constrained CA, allows only reads of known paths, caches files |
| NetworkPolicy `sandbox-wisp` | | | | | Wisp: ingress only from `sandbox-web`; egress only to `sandbox-pkgproxy` and DNS |
| NetworkPolicy `sandbox-pkgproxy` | | | | | Proxy: ingress only from `sandbox-wisp` and `sandbox-web` |
| HTTPRoute `<release>-sandbox` | Gateway API | | | | Chat host: `/sandbox/wisp` (no request timeout) and `/sandbox` → `sandbox-web:80` |
| HTTPRoute `<release>-sandbox-preview` | Gateway API | | | | Preview host (only when `previewOrigin` is set) → `sandbox-web:81` |
| Tool `linux_sandbox`, model `linux-sandbox` | Open WebUI content (seeder) | seeder image | | Open WebUI DB | The tool and an opt-in model on Gemma 4 31B; seeded only where `LINUX_SANDBOX_ENABLED` is set |
| Workflow `build-sandbox.yml` | GitHub Actions | | | | Builds the three images; prints `tag@sha256` for the deployment repository |

## Changed components

| Component | Change |
| --- | --- |
| `templates/seeder.yaml` | Sets `LINUX_SANDBOX_ENABLED=true` on the seeder Job when `linuxSandbox.enabled`. Nothing else. |
| `values.yaml` | New `linuxSandbox:` block (off, images, origins, web domains empty, resources, cache size). |
| `test.yaml` | Prepared `linuxSandbox:` block for test (still `enabled: false`, `chatOrigin` set). |
| `dns-management.prefixes` | Unchanged for now. Previews need `chat-preview` added per stage (a new listener and DNS name). |
| Seeder content | New tool and model; `linux-sandbox` appended to `MODEL_ORDER_LIST` (not pinned). |
| Open WebUI image, hooks, env, database schema | **Unchanged.** |
| Main HTTPRoute, uploads route, CSP, Redis, Firecrawl, janitor | **Unchanged.** `/sandbox` is a more specific prefix in its own route, so the main route keeps everything else. |

## Network flows (new)

| From | To | Protocol | Why | Fence |
| --- | --- | --- | --- | --- |
| Browser | chat host `/sandbox/*` | HTTPS (GET, Range) | Load bridge, kernel, Debian image | Static files only |
| Browser | chat host `/sandbox/wisp` | WSS, long-lived | The VM's TCP | Open WebUI login required (Caddy `forward_auth`), cookie stripped |
| Browser | chat host `/sandbox/pkg/ca.crt` | HTTPS | Install the sandbox CA in the VM | Login required |
| Browser | preview host | HTTPS | Service worker relay for previews | Serves only static relay files; app content comes from the user's own tab |
| `sandbox-web` | `open-webui:80` `/api/v1/auths/` | HTTP | Login check | Read-only call |
| `sandbox-web` | `sandbox-wisp:8080`, `sandbox-pkgproxy:8080` | HTTP/WS | Proxy the above | NetworkPolicies |
| `sandbox-wisp` | `sandbox-pkgproxy:80/443` | TCP | Every allowed name goes here, never to the real host | Wisp allow list + NetworkPolicy (no other egress) |
| `sandbox-pkgproxy` | Internet via `proxy.bs.ch:3128` | HTTPS | Fetch packages, git, snapshots | Path rules per host, read-only methods, fixed headers |

**New egress requirement:** `proxy.bs.ch` must allow (443) `deb.debian.org`, `snapshot.debian.org`, `pypi.org`,
`files.pythonhosted.org`, `registry.npmjs.org`, `github.com`, `codeload.github.com`, `raw.githubusercontent.com`,
`objects.githubusercontent.com`, `release-assets.githubusercontent.com`, `gitlab.com`, `codeberg.org`.

## Security model: what moved where

| Question | Answer |
| --- | --- |
| Does model-written code run on our servers? | No. It runs in the user's browser, inside the browser's WebAssembly sandbox and a Web Worker. The servers only serve files and proxy read-only downloads. |
| What can the VM reach? | Only the package proxy, through Wisp; the proxy only allows reads of package and git paths on the listed hosts. Not Open WebUI, not Postgres, not internal services, not other websites. Enforced twice: in Wisp/proxy code and by NetworkPolicies. |
| Can the VM exfiltrate data? | Not through requests: no writes, no query strings, no client headers or credentials reach upstream. Remaining side channel: download patterns of public packages (visible to their publishers); the cache slows it. Whole web domains (`webDomains`, `webFullDomains`) are **off**: in this network a `bs.ch` name can resolve to internal services. |
| Who may use it? | Only logged-in users (login check on the network endpoints), and only users who can see the model and tool (public read grant via the seeder, like other content). |
| Where is user data? | The VM's files live in the user's browser (IndexedDB of the chat origin). Only files the model shares (`share_file`) are uploaded, as the user's own files, through the normal upload path (55 MiB gateway limit, janitor rules apply). |
| New trust in the browser? | The tool's results come from the user's browser, so a user could fake them; that only affects their own chat. Nothing server-side relies on them. |
| Previews | The app runs in the user's browser on a separate origin (preview host), with a CSP restricting it to that origin, in a sandboxed iframe; it cannot call Open WebUI's API or read its cookies. Not covered by CSP: WebRTC, DNS prefetch. Previews stay off until `previewOrigin` is set. |
| Existing controls still apply | PII tool approval scans `run_command`/`write_file` arguments; tool metrics count the calls; CSP report-only already allows what the sandbox needs. |

## Platform prerequisites (outside these repositories)

1. Egress allow list on `proxy.bs.ch` (above).
2. Images built and their digests in `linuxSandbox.*.image.tag`.
3. For previews only: `chat-preview` listener (dns-management prefix), its name in the listener certificate
   `<release>-tls`, an Airlock mapping for the public preview name, and wildcard-free DNS (one name).
4. Gateway/WAF: WebSockets with binary frames on `/sandbox/wisp`, Range requests passed through, an idle timeout that
   tolerates quiet VMs (Envoy stream idle timeout is set on the tenant gateway's ClientTrafficPolicy).
5. Users: Chrome/Edge 137+; on managed Edge with enhanced security, the chat domain in
   `EnhanceSecurityModeBypassListDomains`.

## Capacity

- Server side is light: `sandbox-web` serves about 190 MB per first VM boot per browser (then cached by the browser,
  revalidated by ETag); `sandbox-wisp` holds one WebSocket per active VM; `sandbox-pkgproxy` streams downloads and grows
  its cache (never pruned automatically; see Operations in the feature page).
- Requests/limits: web 50m/64Mi → 500m/256Mi (×2), wisp 50m/64Mi → 500m/256Mi, pkgproxy 100m/128Mi → 1/512Mi,
  plus a 20 Gi PVC.
- Client side is heavy: up to 4 GiB of the tab's memory and one emulated CPU per VM. Installs and builds are slow
  (minutes); a `npm install` of a Nuxt app takes about 3 minutes.

## Rollout

1. Merge kdkp-open-web-ui → build the seeder (automatic) and the sandbox images (automatic on `sandbox/` changes).
2. Deployment repository: image tags in `values.yaml`; on test set `linuxSandbox.enabled: true` (previews later).
3. Sync test. Check `/sandbox/` with the test page, then the model in a chat.
4. UAT/prod after the egress allow list, WAF behaviour and browser policy are confirmed there. `chatOrigin` per stage.

Rollback: `linuxSandbox.enabled: false` removes services and routes (the PVC is kept); the seeder stops updating the
tool and model; list them in `seeder/content/removed.json` to delete them.

## Risks and open points

- Airlock/Envoy idle timeouts on the long-lived WebSocket (the VM's network has no keepalive).
- Browser support and Edge enhanced security mode on managed clients.
- Single preview origin shows one guest port per tab at a time; per-port origins need wildcard DNS/TLS/WAF.
- Badge and file panel UI are English.
- Licenses: the web image distributes the Linux kernel (GPL-2.0) and Debian packages to browsers (see `NOTICE`).
