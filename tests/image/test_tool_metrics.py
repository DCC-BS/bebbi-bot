"""Per-tool metrics (kdkp_office.metrics): no-op without OTEL, bounded attributes, never breaks a tool."""

import asyncio
import time

import pytest
from opentelemetry import metrics
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

import kdkp_metrics as tool_metrics
from kdkp_metrics import count_event, tool_call


@pytest.fixture(autouse=True)
def _fresh_instruments(monkeypatch):
    monkeypatch.setattr(tool_metrics, "_instruments", None)
    monkeypatch.setattr(tool_metrics, "_event_counters", {})


@pytest.fixture
def reader(monkeypatch):
    """A real SDK provider in place of Open WebUI's, read in memory."""
    reader = InMemoryMetricReader()
    provider = MeterProvider(metric_readers=[reader])
    monkeypatch.setattr(metrics, "get_meter_provider", lambda: provider)
    return reader


def _points(reader):
    """{metric name: [(attributes, data point)]}"""
    out = {}
    data = reader.get_metrics_data()
    for rm in data.resource_metrics if data else []:
        for sm in rm.scope_metrics:
            for m in sm.metrics:
                out[m.name] = [(dict(p.attributes), p) for p in m.data.data_points]
    return out


def test_without_otel_the_helper_does_nothing():
    # Open WebUI with ENABLE_OTEL_METRICS off never sets a provider: the API hands out a proxy.
    with tool_call("edit_docx") as call:
        call.outcome = "refused_limit"
    assert tool_metrics._instruments is None


async def test_without_otel_slot_still_works():
    sem = asyncio.Semaphore(1)
    with tool_call("edit_docx") as call:
        async with call.slot(sem, 5):
            assert sem.locked()
    assert not sem.locked()


def test_ok_call_records_count_and_duration(reader):
    with tool_call("generate_docx"):
        time.sleep(0.02)
    points = _points(reader)
    ((attrs, count),) = points["kdkp.tool.calls"]
    assert attrs == {"tool": "generate_docx", "outcome": "ok"}
    assert count.value == 1
    ((attrs, hist),) = points["kdkp.tool.duration"]
    assert attrs == {"tool": "generate_docx"}
    assert hist.count == 1
    assert 20 <= hist.sum < 2000  # milliseconds
    assert "kdkp.tool.slot_wait" not in points  # no slot used


@pytest.mark.parametrize("outcome", ["refused_limit", "busy"])
def test_outcome_set_by_the_tool(reader, outcome):
    with tool_call("edit_xlsx") as call:
        call.outcome = outcome
    ((attrs, _),) = _points(reader)["kdkp.tool.calls"]
    assert attrs["outcome"] == outcome


def test_exception_is_error_and_propagates(reader):
    with pytest.raises(ValueError, match="boom"), tool_call("edit_pptx"):
        raise ValueError("boom")
    ((attrs, _),) = _points(reader)["kdkp.tool.calls"]
    assert attrs == {"tool": "edit_pptx", "outcome": "error"}


async def test_cancellation_is_not_an_error(reader):
    async def run():
        with tool_call("edit_pptx"):
            await asyncio.sleep(10)

    task = asyncio.create_task(run())
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    ((attrs, _),) = _points(reader)["kdkp.tool.calls"]
    assert attrs["outcome"] == "cancelled"


def test_unknown_outcome_cannot_widen_the_label_set(reader):
    with tool_call("edit_docx") as call:
        call.outcome = "user 1234 hit file abc"
    ((attrs, _),) = _points(reader)["kdkp.tool.calls"]
    assert attrs["outcome"] == "error"


async def test_slot_wait_is_measured(reader):
    sem = asyncio.Semaphore(1)
    await sem.acquire()
    asyncio.get_running_loop().call_later(0.05, sem.release)
    with tool_call("edit_docx") as call:
        async with call.slot(sem, 5):
            pass
    ((attrs, wait),) = _points(reader)["kdkp.tool.slot_wait"]
    assert attrs == {"tool": "edit_docx"}
    assert 40 <= wait.sum < 2000
    assert not sem.locked()


async def test_slot_is_released_when_the_body_raises(reader):
    sem = asyncio.Semaphore(1)
    with pytest.raises(RuntimeError), tool_call("edit_docx") as call:
        async with call.slot(sem, 5):
            raise RuntimeError
    assert not sem.locked()


def test_duration_buckets_cover_a_minute(reader):
    with tool_call("edit_docx"):
        pass
    ((_, hist),) = _points(reader)["kdkp.tool.duration"]
    assert hist.explicit_bounds[-1] >= 60_000  # SDK default tops out at 10 s, where a slow conversion would vanish


def test_event_counter_has_no_attributes_and_can_start_at_zero(reader):
    count_event("kdkp.waf.blocks", "Requests the WAF blocked.", 0)
    ((attrs, point),) = _points(reader)["kdkp.waf.blocks"]
    assert (attrs, point.value) == ({}, 0)
    count_event("kdkp.waf.blocks", "Requests the WAF blocked.")
    count_event("kdkp.waf.blocks", "Requests the WAF blocked.")
    ((attrs, point),) = _points(reader)["kdkp.waf.blocks"]
    assert (attrs, point.value) == ({}, 2)


def test_event_counter_without_otel_and_with_a_failing_exporter(monkeypatch):
    count_event("kdkp.waf.blocks", "Requests the WAF blocked.")  # proxy provider: nothing is created
    assert tool_metrics._event_counters == {}

    class Broken:
        def add(self, *a, **k):
            raise RuntimeError("exporter down")

    monkeypatch.setattr(tool_metrics, "_event_counters", {"kdkp.waf.blocks": Broken()})
    count_event("kdkp.waf.blocks", "Requests the WAF blocked.")


def test_a_failing_exporter_never_breaks_the_tool(monkeypatch):
    class Broken:
        def add(self, *a, **k):
            raise RuntimeError("exporter down")

        record = add

    monkeypatch.setattr(tool_metrics, "_instruments", tool_metrics._Instruments(Broken(), Broken(), Broken()))
    with tool_call("edit_docx") as call:
        call.outcome = "ok"


@pytest.mark.slow
def test_overhead_is_negligible(reader):
    n = 5000
    start = time.perf_counter()
    for _ in range(n):
        with tool_call("edit_docx"):
            pass
    per_call_us = (time.perf_counter() - start) / n * 1e6
    assert per_call_us < 200  # a tool call is milliseconds to seconds; generous bound to stay stable on CI


async def test_slot_gives_up_after_the_timeout_and_counts_busy(reader):
    sem = asyncio.Semaphore(1)
    await sem.acquire()  # held by someone else for the whole test
    start = time.perf_counter()
    with pytest.raises(TimeoutError), tool_call("edit_docx") as call:
        async with call.slot(sem, 0.05):
            pytest.fail("the slot was not free")
    assert time.perf_counter() - start < 1
    ((attrs, _),) = _points(reader)["kdkp.tool.calls"]
    assert attrs == {"tool": "edit_docx", "outcome": "busy"}
    ((_, wait),) = _points(reader)["kdkp.tool.slot_wait"]
    assert wait.sum >= 40
    assert sem.locked()  # still the other holder's: a timed-out waiter must not release it
