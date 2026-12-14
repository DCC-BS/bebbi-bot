"""Latency and throughput statistics for the queueing benchmark."""

from dataclasses import dataclass


@dataclass
class Result:
    kind: str  # "short" or "long"
    start: float  # seconds since the run started
    ttft: float | None  # seconds to the first streamed chunk; None on error
    e2e: float | None
    prompt_tokens: int
    completion_tokens: int
    error: str | None = None


def percentile(values: list[float], q: float) -> float | None:
    """Linear-interpolation percentile (numpy's default); None for an empty list."""
    if not 0 <= q <= 100:
        raise ValueError(f"percentile out of range: {q}")
    if not values:
        return None
    xs = sorted(values)
    pos = (len(xs) - 1) * q / 100
    lo = int(pos)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def _latency(prefix: str, values: list[float]) -> dict:
    return {
        f"{prefix}_p50": percentile(values, 50),
        f"{prefix}_p95": percentile(values, 95),
        f"{prefix}_max": max(values) if values else None,
    }


def summarize(results: list[Result], wall_s: float) -> dict:
    """Per-kind latency summary plus overall token throughput over the wall time."""
    out: dict[str, dict] = {}
    for kind in sorted({r.kind for r in results}):
        rs = [r for r in results if r.kind == kind]
        ok = [r for r in rs if r.error is None and r.ttft is not None]
        out[kind] = {
            "n": len(rs),
            "errors": len(rs) - len(ok),
            **_latency("ttft", [r.ttft for r in ok]),
            **_latency("e2e", [r.e2e for r in ok if r.e2e is not None]),
            "prompt_tokens_mean": sum(r.prompt_tokens for r in ok) / len(ok) if ok else None,
        }
    done = [r for r in results if r.error is None]
    out["all"] = {
        "wall_s": wall_s,
        "completion_tok_s": sum(r.completion_tokens for r in done) / wall_s,
        "prompt_tok_s": sum(r.prompt_tokens for r in done) / wall_s,
    }
    return out
