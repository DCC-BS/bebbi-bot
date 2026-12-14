"""Unit tests for benchmarks/vllm_queueing: percentile maths, summaries and the arrival schedule.

The end-to-end proof is the live run against a vLLM server (benchmarks/vllm_queueing/README.md).
"""

import pytest

from benchmarks.vllm_queueing.stats import Result, percentile, summarize
from benchmarks.vllm_queueing.workload import build_schedule


def test_percentile_interpolates_linearly():
    assert percentile([1, 2, 3, 4], 50) == pytest.approx(2.5)
    assert percentile([1, 2, 3, 4], 0) == 1
    assert percentile([1, 2, 3, 4], 100) == 4
    assert percentile(list(range(101)), 95) == pytest.approx(95)


def test_percentile_single_value_and_unsorted_input():
    assert percentile([7], 95) == 7
    assert percentile([4, 1, 3, 2], 50) == pytest.approx(2.5)


def test_percentile_empty_is_none():
    assert percentile([], 50) is None


def test_percentile_rejects_out_of_range():
    with pytest.raises(ValueError):
        percentile([1], 101)


def _r(kind, ttft, e2e=10.0, prompt=1000, out=100, error=None):
    return Result(kind=kind, start=0.0, ttft=ttft, e2e=e2e, prompt_tokens=prompt, completion_tokens=out, error=error)


def test_summarize_splits_by_kind_and_ignores_errors_for_latency():
    results = [_r("short", 1.0), _r("short", 3.0), _r("short", None, error="timeout"), _r("long", 20.0, prompt=60000)]
    s = summarize(results, wall_s=10.0)
    assert s["short"]["n"] == 3
    assert s["short"]["errors"] == 1
    assert s["short"]["ttft_p50"] == pytest.approx(2.0)
    assert s["short"]["ttft_max"] == 3.0
    assert s["long"]["ttft_p95"] == 20.0
    assert s["long"]["prompt_tokens_mean"] == 60000


def test_summarize_throughput_is_tokens_over_wall_time():
    results = [_r("short", 1.0, prompt=2000, out=100), _r("long", 5.0, prompt=60000, out=50)]
    s = summarize(results, wall_s=10.0)
    assert s["all"]["completion_tok_s"] == pytest.approx(15.0)
    assert s["all"]["prompt_tok_s"] == pytest.approx(6200.0)


def test_summarize_kind_without_results_is_absent_not_crashing():
    s = summarize([_r("short", 1.0)], wall_s=1.0)
    assert "long" not in s


def test_schedule_is_deterministic_and_sorted():
    a = build_schedule(
        seed=1, duration_s=60, n_long=3, long_tokens=(50000, 70000), short_rate=1.0, short_tokens=(1000, 3000)
    )
    b = build_schedule(
        seed=1, duration_s=60, n_long=3, long_tokens=(50000, 70000), short_rate=1.0, short_tokens=(1000, 3000)
    )
    assert a == b
    assert [p.at_s for p in a] == sorted(p.at_s for p in a)


def test_schedule_has_requested_mix():
    plan = build_schedule(
        seed=2, duration_s=120, n_long=4, long_tokens=(50000, 70000), short_rate=0.5, short_tokens=(1000, 3000)
    )
    longs = [p for p in plan if p.kind == "long"]
    shorts = [p for p in plan if p.kind == "short"]
    assert len(longs) == 4
    assert all(50000 <= p.prompt_tokens <= 70000 for p in longs)
    assert all(1000 <= p.prompt_tokens <= 3000 for p in shorts)
    assert all(0 <= p.at_s < 120 for p in plan)
    # Poisson at 0.5/s over 120 s: about 60 short requests
    assert 30 <= len(shorts) <= 100


def test_longs_arrive_early_enough_to_overlap_with_shorts():
    plan = build_schedule(
        seed=3, duration_s=120, n_long=3, long_tokens=(60000, 60000), short_rate=1.0, short_tokens=(1000, 1000)
    )
    assert all(p.at_s <= 120 * 0.6 for p in plan if p.kind == "long")


def test_schedule_rejects_bad_ranges():
    with pytest.raises(ValueError):
        build_schedule(seed=1, duration_s=10, n_long=1, long_tokens=(5, 1), short_rate=1.0, short_tokens=(1, 2))
