"""Capacity model: what one pod can run at once, and how much of that the users use at their busiest.

Inputs are the measurements (results.json components), a deployment profile and the load assumptions below.
The profile is a JSON file named by RESOURCES_CAPACITY_PROFILE (or --capacity-profile in run.py); without one the
model uses capacity_profile.example.json, whose figures are placeholders. A profile holds:

    pods             [{"env", "cpu_limit", "mem_limit_mb", "replicas"}], one per environment
    users, active_share, messages_per_active_user, burst, base_rss_mb   load and memory baseline
    notes            measurements and facts of that deployment, appended to the assumptions
    shared_services  capacity entries for what the pods share (model server, embedding, Docling), copied as they are

Everything is written into results.json, so a reader can change one input and see what moves.
"""

import json
import math
import os
from pathlib import Path

from benchmarks.resources import budget

PROFILE_ENV = "RESOURCES_CAPACITY_PROFILE"
EXAMPLE_PROFILE = Path(__file__).with_name("capacity_profile.example.json")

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


def load_profile(path: str | Path | None = None) -> dict:
    """The deployment profile: the given file, else $RESOURCES_CAPACITY_PROFILE, else the example."""
    return json.loads(Path(path or os.environ.get(PROFILE_ENV) or EXAMPLE_PROFILE).read_text())


def messages_per_s(profile: dict) -> float:
    return profile["users"] * profile["active_share"] * profile["messages_per_active_user"] / 3600


def assumptions(profile: dict) -> list[str]:
    users, share = profile["users"], profile["active_share"]
    return [
        f"{users} registered users; {share:.0%} are active in the busiest hour ({int(users * share)} users) and send "
        f"{profile['messages_per_active_user']} messages each: {messages_per_s(profile):.2f} messages/s over the fleet. "
        f"The busiest minute runs {profile['burst']}x above that (a workshop, the start of the working day).",
        "Requests spread evenly over the replicas (no stickiness). Pods per environment: "
        + "; ".join(
            f"{p['env']} {p['replicas']} x {p['cpu_limit']} CPU / {p['mem_limit_mb']} MB" for p in profile["pods"]
        )
        + ".",
        f"Base memory of a pod without tool work: {profile['base_rss_mb']} MB; tool work may use {MEMORY_SHARE:.0%} of the rest "
        "of the memory limit. A pod over its limit is OOM-killed and drops every chat on it.",
        "Tool mix: " + "; ".join(f"{k} {v[2]}" for k, v in LOAD.items() if v[0] == "per_message") + ".",
        "Absolute rates: " + "; ".join(f"{k} {v[2]}" for k, v in LOAD.items() if v[0] == "total_per_s") + ".",
        f"Safe concurrency per pod is the highest of 1, 4 or 8 parallel calls at which memory fits, p95 stays under "
        f"{LATENCY_TARGET_MS // 1000} s ({LATENCY_TARGET_LIBREOFFICE_MS // 1000} s with LibreOffice) and the event loop never stalls longer than "
        f"{LAG_LIMIT_MS} ms, in every scenario, including the worst ones. The harness measures up to {MEASURED_MAX} parallel calls.",
        "Wall times come from the host in results.json host (see environment). A CPU-bound call needs the same CPU time on a slower core: scale "
        "wall times by the ratio of single-thread speed before trusting a latency margin.",
        "Not modelled, and the largest unknown: the load of the chats themselves (streaming tokens to the browser, websockets, the database). It "
        "shares the one event loop and the memory with the tools, so every figure here is an upper bound on what is left for them. Replace the "
        "guesses with measurements from the running pods: container_memory_working_set_bytes (idle and peak per pod), CFS throttling "
        "(container_cpu_cfs_throttled_periods_total), OOMKilled restarts, peak messages per hour and tool calls per tool and hour (from the chat "
        "database), p95 tool call duration, the number of threads, and the event-loop lag.",
        "LibreOffice: each tool module has its own pair of slots, so up to 6 soffice processes (edit_docx, edit_pptx, edit_xlsx; 8 with create_pdf "
        "on main) can run at once in one pod, about 240 MB each. A 2 GiB pod cannot hold that next to Open WebUI.",
        *profile.get("notes", []),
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


def model(entries: list, profile: dict) -> list:
    out = []
    messages_total = messages_per_s(profile)
    burst_factor = profile["burst"]
    mains = {e["id"]: e for e in entries if e["branch"] == "main" and e["scenarios"]}
    for pod in profile["pods"]:
        mem_free = pod["mem_limit_mb"] - profile["base_rss_mb"]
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
            burst = per_pod * burst_factor
            needed = burst * service_ms / 1000
            cpu_share = burst * cpu_ms / 1000 / core
            open_gap = (budget.BUDGETS / f"{cid}.toml").exists() and "known_gaps" in budget.load(cid)
            safe, why = _safe_concurrency(entry, mem_free, realistic_only=open_gap)
            if open_gap:
                why += (
                    "; the worst case is unbounded on main until the owner branch lands, so it does not set this figure"
                )
            headroom = safe / needed if needed else math.inf
            cpu_total += per_pod * burst_factor * cpu_ms / 1000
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
    out.extend(profile.get("shared_services", []))
    return out
