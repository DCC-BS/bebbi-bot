"""Measurement core: runs inside a fresh worker process, one (scenario, concurrency) cell per process.

A cell starts `concurrency` calls at once on one event loop, like parallel tool calls inside the
single uvicorn worker of an Open WebUI pod, and repeats that for a few rounds. Measured:

* wall time of every call (p50 / p95 over the warm rounds; the first round is the cold one)
* CPU time of the process, all threads (user + system), plus child processes (LibreOffice)
* peak RSS above the level before the first call: a 2 ms sampler of /proc/self/statm, and the
  kernel's high-water mark when the run raised it; child RSS is the largest child (RUSAGE_CHILDREN)
* the largest event-loop lag: a task that sleeps 5 ms and records how late it wakes up
"""

import asyncio
import gc
import os
import resource
import statistics
import threading
import time

PAGE = os.sysconf("SC_PAGE_SIZE")
TICK = 0.005
SAMPLE = 0.002


def rss_bytes() -> int:
    with open("/proc/self/statm") as fh:
        return int(fh.read().split()[1]) * PAGE


def hwm_bytes() -> int:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024


def children_hwm_bytes() -> int:
    return resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024


def cpu_seconds() -> float:
    t = os.times()
    return t.user + t.system + t.children_user + t.children_system


class RssSampler(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.peak = rss_bytes()
        self._stop_event = threading.Event()

    def run(self):
        while not self._stop_event.wait(SAMPLE):
            try:
                self.peak = max(self.peak, rss_bytes())
            except OSError:
                return

    def stop(self) -> int:
        self._stop_event.set()
        self.join()
        self.peak = max(self.peak, rss_bytes())
        return self.peak


def percentile(values: list, q: float) -> float:
    """Nearest-rank percentile; with few samples p95 is the slowest one."""
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, int(-(-q * len(ordered) // 1)) - 1))]


async def run_cell(call, concurrency: int, rounds: int) -> dict:
    """`call()` is an async function returning (outcome, note); outcome is "ok", "error" or "crash"."""
    loop = asyncio.get_running_loop()
    lag = {"max": 0.0}
    running = True

    async def monitor():
        while running:
            start = loop.time()
            await asyncio.sleep(TICK)
            lag["max"] = max(lag["max"], loop.time() - start - TICK)

    gc.collect()
    hwm_before = hwm_bytes()
    rss_before = rss_bytes()
    sampler = RssSampler()
    sampler.start()
    watcher = asyncio.create_task(monitor())
    await asyncio.sleep(TICK * 3)
    lag["max"] = 0.0

    async def timed():
        start = time.perf_counter()
        try:
            outcome, note = await call()
        except MemoryError:
            outcome, note = "crash", "MemoryError"
        except Exception as e:
            outcome, note = "crash", f"{type(e).__name__}: {e}"[:200]
        return time.perf_counter() - start, outcome, note

    walls, cpus, outcomes, notes = [], [], [], []
    for index in range(rounds):
        cpu_start = cpu_seconds()
        results = await asyncio.gather(*(timed() for _ in range(concurrency)))
        cpu = (cpu_seconds() - cpu_start) / concurrency
        if index > 0 or rounds == 1:
            walls += [r[0] for r in results]
            cpus.append(cpu)
        outcomes += [r[1] for r in results]
        notes += [r[2] for r in results]
    running = False
    await watcher
    peak = sampler.stop()
    hwm_after = hwm_bytes()
    if hwm_after > hwm_before:
        peak = max(peak, hwm_after)
    outcome = "ok" if set(outcomes) == {"ok"} else ("crash" if "crash" in outcomes else "error")
    return {
        "p50_ms": statistics.median(walls) * 1000,
        "p95_ms": percentile(walls, 0.95) * 1000,
        "cpu_ms": statistics.median(cpus) * 1000,
        "peak_rss_mb": max(0, peak - rss_before) / 2**20,
        "child_rss_mb": children_hwm_bytes() / 2**20,
        "loop_lag_max_ms": lag["max"] * 1000,
        "outcome": outcome,
        "note": next((n for n, o in zip(notes, outcomes, strict=True) if o == outcome and n), ""),
    }
