"""The budget checks themselves: what counts as a missing limit, a bad outcome or memory that does not scale."""

from benchmarks.resources import budget


def scenario(name, concurrency=1, ok=True, rss=10.0, p95=100.0, lag=5.0, note=""):
    return {
        "name": name,
        "concurrency": concurrency,
        "p50_ms": p95,
        "p95_ms": p95,
        "cpu_ms": p95,
        "peak_rss_mb": rss,
        "loop_lag_max_ms": lag,
        "ok": ok,
        "note": note,
    }


def entry(scenarios, limits=None, linearity=None):
    return {
        "limits": {"max_input_chars": None, "concurrency": None, "timeout_s": None, **(limits or {})},
        "scenarios": scenarios,
        "linearity": linearity or {"ratio_1mb_vs_100kb": None, "ok": None},
    }


def checks(e, **budget_values):
    cfg = {"budget": {"required_limits": ["max_input_chars"], **budget_values}}
    return {c.name: c for c in budget.evaluate(e, cfg)}


def test_a_limit_is_present_when_the_over_the_cap_input_is_refused_whatever_the_code_calls_it():
    e = entry([scenario("realistic: a"), scenario("over the cap: 1 MB", ok=True)])
    assert checks(e)["limits.max_input_chars"].passed


def test_a_limit_is_missing_when_the_over_the_cap_input_is_processed():
    e = entry([scenario("realistic: a"), scenario("over the cap: 1 MB", ok=False)], limits={"max_input_chars": 100})
    result = checks(e)["limits.max_input_chars"]
    assert not result.passed and "over the cap" in result.detail


def test_without_an_over_the_cap_scenario_the_declared_limit_decides():
    assert not checks(entry([scenario("realistic: a")]))["limits.max_input_chars"].passed
    assert checks(entry([scenario("realistic: a")], limits={"max_input_chars": 5}))["limits.max_input_chars"].passed


def test_each_scenario_has_its_own_outcome_check_and_over_the_cap_ones_are_left_to_the_limit_check():
    e = entry([
        scenario("realistic: a"),
        scenario("worst: b", ok=False, note="crash"),
        scenario("over the cap: c", ok=False),
    ])
    result = checks(e)
    assert result["outcome:realistic: a"].passed
    assert not result["outcome:worst: b"].passed
    assert "outcome:over the cap: c" not in result


def test_outcome_checks_look_at_concurrency_one_only_and_scaling_covers_the_rest():
    e = entry([scenario("worst: b"), scenario("worst: b", concurrency=8, ok=False, note="crash: killed")])
    result = checks(e)
    assert result["outcome:worst: b"].passed
    assert not result["scaling"].passed


def test_memory_at_eight_parallel_calls_is_checked_against_one_call_times_the_slots():
    limits = {"concurrency": 2}
    fine = entry([scenario("worst: b", rss=100), scenario("worst: b", concurrency=8, rss=250)], limits=limits)
    assert checks(fine)["scaling"].passed
    leaking = entry([scenario("worst: b", rss=100), scenario("worst: b", concurrency=8, rss=1150)], limits=limits)
    assert not checks(leaking)["scaling"].passed
    no_slots = entry([scenario("worst: b", rss=100), scenario("worst: b", concurrency=8, rss=1150)])
    assert checks(no_slots)["scaling"].passed  # without a limit all 8 may run, and need 8 times the memory


def test_scaling_has_nothing_to_say_when_only_concurrency_one_was_measured():
    assert checks(entry([scenario("worst: b")]))["scaling"].detail.startswith("not measured")


def test_linearity_allows_twenty_times_for_ten_times_the_input():
    ok = checks(entry([scenario("realistic: a")], linearity={"ratio_1mb_vs_100kb": 15.2, "ok": True}), linearity=True)
    assert ok["linearity"].passed
    assert budget.LINEAR_LIMIT == 20.0
    bad = checks(entry([scenario("realistic: a")], linearity={"ratio_1mb_vs_100kb": 25.0, "ok": False}), linearity=True)
    assert not bad["linearity"].passed
