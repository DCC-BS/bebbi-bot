"""Capacity model: what one pod can run at once, and how much of that 3,000 users use at their busiest.

Inputs are the measurements (results.json components), the deployed pod sizes and the load
assumptions below. All of them are written into results.json, so a reader can change one and see what moves.
"""

import math

from benchmarks.resources import budget

# Pods as deployed (test, uat). Prod has no values file yet; 4 pods of the uat size is an assumption.
POD_PROFILES = [
    {"env": "test", "cpu_limit": 1, "mem_limit_mb": 4096, "replicas": 2},
    {"env": "uat", "cpu_limit": 2, "mem_limit_mb": 8192, "replicas": 4},
    {"env": "prod", "cpu_limit": 2, "mem_limit_mb": 8192, "replicas": 4},
]

USERS = 3000
ACTIVE_SHARE = 0.20  # of all users, active in the busiest hour
MESSAGES_PER_ACTIVE_USER = 8  # in that hour
BURST = 5  # the busiest minute runs this much above the hourly mean
BASE_RSS_MB = 1350  # highest working set seen on a uat pod in 7 days (measured, see ASSUMPTIONS); typical is 650
MEMORY_SHARE = 0.60  # of (limit - base) that tool work may use; the rest is headroom for chat streaming and the GC
INPROCESS_CPU_SHARE = 0.50  # of the one core a single uvicorn worker can use, for tool work
LAG_LIMIT_MS = 250  # a stall longer than this is felt in every chat on the pod
LATENCY_TARGET_MS = 10_000  # p95 a user waits for a tool call
LATENCY_TARGET_LIBREOFFICE_MS = 60_000
MEASURED_MAX = 8

# Calls per chat message, or absolute calls per second over the whole fleet ("total_per_s").
LOAD = {
    "create_docx": ("per_message", 0.02, "2% of messages create a Word file"),
    "create_pptx": ("per_message", 0.005, "0.5% create a presentation"),
    "create_pdf": ("per_message", 0.005, "0.5% create a PDF"),
    "create_xlsx": ("per_message", 0.01, "1% create a workbook"),
    "edit_docx": ("per_message", 0.03, "3% call read/edit/render_docx (about 3 calls per editing session)"),
    "edit_pptx": ("per_message", 0.01, "1% call the pptx tools"),
    "edit_xlsx": ("per_message", 0.015, "1.5% call the xlsx tools"),
    "web_search_rewrite": ("per_message", 0.15, "15% search the web"),
    "context_usage": ("per_message", 1.0, "every answer"),
    "office_edit_hint": ("per_message", 1.0, "every message"),
    "dr_delivery": (
        "total_per_s",
        200 / 1800,
        "200 night-run reports delivered within 30 minutes, spread over the pods",
    ),
    "entra_sync": ("total_per_s", 1800 / 1800, "1,800 logins within 30 minutes on a Monday morning"),
}
SERVICE_TIME_MS: dict[str, int] = {}

ASSUMPTIONS = [
    f"{USERS} registered users; {ACTIVE_SHARE:.0%} are active in the busiest hour ({int(USERS * ACTIVE_SHARE)} users) and send "
    f"{MESSAGES_PER_ACTIVE_USER} messages each: {USERS * ACTIVE_SHARE * MESSAGES_PER_ACTIVE_USER / 3600:.2f} messages/s over the fleet. "
    f"The busiest minute runs {BURST}x above that (a workshop, the start of the working day).",
    "Requests spread evenly over the replicas (no stickiness). Replicas are those deployed now: uat 4, test 2 (4 GiB each). "
    " Prod has no values file yet: assumed 4 pods of the uat size.",
    "MEASURED, uat, 4 pods (Grafana, 7 days 2026-10-12 to 2026-10-19, 28-minute steps, so short peaks are smoothed; a weekend night snapshot "
    "agrees): active users (3-minute window) 6.4 on average, 40 at most; working set per pod typically 0.5 to 0.7 GB (about 0.65), 1.34 GB at "
    "most (15.6% of the 8 GiB limit), 0.32 GB right after a restart; CPU per pod 0.7 to 1% of the 2 CPUs on average, 4.4% at most; no OOMKill; "
    "vLLM requests waiting: 0.09 on average, 20 at most. Chat completions per minute (mean 16.75, max 99) come from telemetry that merges the "
    "replicas and is an upper bound only. Tool metrics are not deployed yet, so tool load at peak is UNMEASURED: the user counts, messages per "
    "hour, tool mix and burst below stay assumptions until a weekday-daytime snapshot with tool metrics exists.",
    "MEASURED, uat, one weekday (Thursday 2026-10-16, 00:00 to 24:00, 4 pods): about 1,400 registered users, 287 active that day, peak "
    "concurrent active users (3-minute window) 29, mean 6.9. Working set per pod at most 1.34 GB, typically 0.5 to 0.6 GB; CPU at most 14.5% of "
    "the 2 CPUs; 32 to 94 threads; no restart, no OOMKill. CFS throttling is not scraped (no data). Chat completions per hour (rolling maximum "
    "about 915) come from telemetry that merges the replicas, so they are an upper bound; the request rate (147 per second at most over all "
    "routes) is mostly static assets.",
    "Scaling that day to 3,000 users: the users double (1,400 registered), so about 60 concurrent active users at the peak (EXTRAPOLATED, linear "
    "in registered users). The Open WebUI pods then still have more than 5 times headroom in memory and CPU (measured peak 15.6% of memory and "
    "14.5% of CPU at 29 active users); they are not the limit. What limits first is the model side:",
    "vLLM Gemma (MEASURED that day): at most 10 running and 18 waiting requests, KV cache at most 52% with only about 10 running (long "
    "contexts dominate: prompt tokens p50 about 2.7k, p99 above 100k), no preemption, queue time p95 up to 45.7 s (aggregated over models). "
    "EXTRAPOLATED: each long-context request holds about 5% of the KV cache, so about 19 of them saturate it at the current max-model-len "
    "(uat 256k, test 150k), whatever --max-num-seqs says (uat 256, test 64). Running requests grew with the active users (about 0.34 per "
    "active user at the peak); at 60 active users that is about 21 running, which is at the KV limit: waiting then grows quickly, not "
    "linearly. The wait comes from KV cache and GPU time, not from the number of pods.",
    "Embedding (Qwen3-Embedding-4B, MEASURED): up to 2,941 requests waiting during an ingestion burst. Query embeddings for RAG queue behind "
    "the ingestion, so chats with retrieval slow down while documents are being indexed. A latency limit, not a memory one. Not extrapolated.",
    "Docling (MEASURED): one worker, queue of 5 at most, estimated wait up to 2,360 s. Uploads wait in line; upstream's loader (since 0.13.5) polls "
    "with no time limit and no concurrency cap, and holds a worker thread meanwhile. A latency limit.",
    f"Base memory of a pod without tool work: {BASE_RSS_MB} MB, the highest working set seen in 7 days (typical 650 MB); tool work may use "
    f"{MEMORY_SHARE:.0%} of the rest of the memory limit. A pod over its limit is OOM-killed and drops every chat on it.",
    "Tool mix: " + "; ".join(f"{k} {v[2]}" for k, v in LOAD.items() if v[0] == "per_message") + ".",
    "Absolute rates: " + "; ".join(f"{k} {v[2]}" for k, v in LOAD.items() if v[0] == "total_per_s") + ".",
    f"Safe concurrency per pod is the highest of 1, 4 or 8 parallel calls at which memory fits, p95 stays under "
    f"{LATENCY_TARGET_MS // 1000} s ({LATENCY_TARGET_LIBREOFFICE_MS // 1000} s with LibreOffice) and the event loop never stalls longer than "
    f"{LAG_LIMIT_MS} ms, in every scenario, including the worst ones. The harness measures up to {MEASURED_MAX} parallel calls.",
    "Wall times come from the host in results.json host (see environment). A CPU-bound call needs the same CPU time on a slower core: scale "
    "wall times by the ratio of single-thread speed before trusting a latency margin.",
    "Model side (kdkp-kis-k8s-config apps/vllm-gemma4): vLLM serves at most 256 sequences at once in uat (--max-num-seqs 256, context 256k) and "
    "64 in test (context 150k); the chart default is 1. Every running chat holds one sequence while it streams, so the model server, not the "
    "Open WebUI pods, limits how many chats can generate at the same moment: 256 in uat for all pods together. Tool calls here happen between "
    "model turns and do not hold a sequence.",
    "Not modelled, and the largest unknown: the load of the chats themselves (streaming tokens to the browser, websockets, the database). It "
    "shares the one event loop and the memory with the tools, so every figure here is an upper bound on what is left for them. Replace the "
    "guesses with measurements from the running pods: container_memory_working_set_bytes (idle and peak per pod), CFS throttling "
    "(container_cpu_cfs_throttled_periods_total), OOMKilled restarts, peak messages per hour and tool calls per tool and hour (from the chat "
    "database), p95 tool call duration, the number of threads, and the event-loop lag.",
    "LibreOffice: each tool module has its own pair of slots, so up to 6 soffice processes (edit_docx, edit_pptx, edit_xlsx; 8 with create_pdf "
    "on main) can run at once in one pod, about 240 MB each. In a 2 GiB pod that alone would not fit next to Open WebUI, which is why test has 4 GiB per pod.",
    "THREAD_POOL_SIZE is 2000 in values.yaml, so a blocked worker thread (Docling polling) does not queue behind others, and RAG_FILE_MAX_SIZE "
    "is not set, so an upload has no size cap beyond what the ingress allows.",
]


def _at(entry: dict, concurrency: int, realistic: bool | None = None) -> list:
    rows = [s for s in entry["scenarios"] if s["concurrency"] == concurrency]
    if realistic is not None:
        rows = [s for s in rows if s["name"].startswith("realistic") == realistic]
    return rows


def _safe_concurrency(entry: dict, mem_free_mb: float, realistic_only: bool = False) -> tuple:
    scenarios = (
        [s for s in entry["scenarios"] if s["name"].startswith("realistic")] if realistic_only else entry["scenarios"]
    )
    entry = {**entry, "scenarios": scenarios}
    spawns = any("LibreOffice" in s["note"] or "LibreOffice" in s["name"] for s in scenarios)
    target = LATENCY_TARGET_LIBREOFFICE_MS if spawns else LATENCY_TARGET_MS
    rss_one = max((s["peak_rss_mb"] for s in _at(entry, 1)), default=0) or 1
    memory = max(1, int(mem_free_mb * MEMORY_SHARE // rss_one))
    levels = sorted({s["concurrency"] for s in scenarios})
    safe, why = 1, "even one call at a time"
    for level in levels:
        rows = _at(entry, level)
        if any(r["loop_lag_max_ms"] > LAG_LIMIT_MS for r in rows):
            why = f"the event loop stalls over {LAG_LIMIT_MS} ms at {level} parallel calls"
            break
        if any(r["p95_ms"] > target for r in _at(entry, level, True)):
            why = f"p95 passes {target // 1000} s at {level} parallel calls"
            break
        safe = level
        why = f"measured up to {level} parallel calls"
    slots = 2 if spawns else None
    cap = min(c for c in (memory, safe, slots, MEASURED_MAX) if c)
    if cap == memory and memory < safe:
        why = f"memory: {rss_one:.0f} MB per call against {mem_free_mb * MEMORY_SHARE:.0f} MB for tool work"
    elif slots and slots < safe:
        why = "2 LibreOffice slots per worker"
    return max(1, cap), why


def model(entries: list, pods: list) -> list:
    out = []
    messages_total = USERS * ACTIVE_SHARE * MESSAGES_PER_ACTIVE_USER / 3600
    mains = {e["id"]: e for e in entries if e["branch"] == "main" and e["scenarios"]}
    for pod in pods:
        mem_free = pod["mem_limit_mb"] - BASE_RSS_MB
        core = min(pod["cpu_limit"], 1.0) * INPROCESS_CPU_SHARE
        cpu_total, mem_total = 0.0, 0.0
        for cid, entry in mains.items():
            if cid not in LOAD:
                continue
            kind, value, _ = LOAD[cid]
            per_pod = (messages_total * value if kind == "per_message" else value) / pod["replicas"]
            real = _at(entry, 1, True) or _at(entry, 1)
            service_ms = SERVICE_TIME_MS.get(cid) or sum(s["p50_ms"] for s in real) / len(real)
            cpu_ms = sum(s["cpu_ms"] for s in real) / len(real)
            rss_mb = max((s["peak_rss_mb"] for s in real), default=0)
            burst = per_pod * BURST
            needed = burst * service_ms / 1000
            cpu_share = burst * cpu_ms / 1000 / core
            open_gap = (budget.BUDGETS / f"{cid}.toml").exists() and "known_gaps" in budget.load(cid)
            safe, why = _safe_concurrency(entry, mem_free, realistic_only=open_gap)
            if open_gap:
                why += (
                    "; the worst case is unbounded on main until the owner branch lands, so it does not set this figure"
                )
            headroom = safe / needed if needed else math.inf
            cpu_total += per_pod * BURST * cpu_ms / 1000
            mem_total += needed * rss_mb
            out.append({
                "env": pod["env"],
                "component_id": cid,
                "safe_concurrency_per_pod": safe,
                "assumption": (
                    f"Busiest minute: {burst:.3f} calls/s per pod ({per_pod:.4f} on average), each about {service_ms / 1000:.2f} s, so "
                    f"{needed:.2f} running at once against {safe} safe ({why}): {headroom:.0f}x headroom. "
                    f"CPU: {cpu_ms:.0f} ms per call, {cpu_share:.0%} of the {core:.2f} core tool work may use."
                ),
            })
        out.append({
            "env": pod["env"],
            "component_id": "pod_total",
            "safe_concurrency_per_pod": 0,
            "assumption": (
                f"All tools together in the busiest minute: {cpu_total / core:.0%} of the {core:.2f} core available to tool work, "
                f"{mem_total:.0f} MB of {(mem_free * MEMORY_SHARE):.0f} MB for tool work ({pod['replicas']} pods, {pod['mem_limit_mb']} MB limit each)."
            ),
        })
    for env_name, seqs, ctx, kv in (("test", 64, "150k", None), ("uat", 256, "256k", 19)):
        out.append({
            "env": env_name,
            "component_id": "vllm_gemma4",
            "safe_concurrency_per_pod": kv or seqs,
            "assumption": (
                f"Not a pod: the model server all Open WebUI pods share (--max-num-seqs {seqs}, context {ctx}). "
                + (
                    "MEASURED on uat: 10 long-context requests running used 52% of the KV cache; 18 waiting at most; queue time p95 up to 45.7 s. "
                    "EXTRAPOLATED: about 19 long-context requests saturate the KV cache, about 21 are running at 60 active users (3,000 registered). "
                    "The figure here is that KV limit, not max-num-seqs. First hard limit of the whole system."
                    if kv
                    else "Not measured on test; the KV limit scales with context and cache size of that deployment."
                )
            ),
        })
    out.append({
        "env": "uat",
        "component_id": "vllm_embedding",
        "safe_concurrency_per_pod": 0,
        "assumption": "MEASURED on uat: up to 2,941 embedding requests waiting during an ingestion burst; RAG query embeddings queue behind it. "
        "A latency bottleneck while documents are indexed, not a memory one; no concurrency figure can be derived.",
    })
    out.append({
        "env": "uat",
        "component_id": "docling",
        "safe_concurrency_per_pod": 1,
        "assumption": "MEASURED on uat: 1 Docling worker, queue 5 at most, estimated wait up to 2,360 s (upstream's loader polls with no time limit, "
        "so such an upload waits). The figure is the worker count. A latency bottleneck for uploads, not a memory one.",
    })
    return out
