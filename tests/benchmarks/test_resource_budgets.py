"""Resource budgets of everything we add to Open WebUI (marker `resources`).

    uv run pytest -m resources                    # measures every component quickly (concurrency 1)
    RESOURCES_RESULTS=../bebbibot-internal/benchmarks/resources/results.json uv run pytest -m resources   # check a full run instead

Each component has a budget file in benchmarks/resources/budgets/. A check fails when a measured
value is over its budget or a required limit (input cap, concurrency slots, timeout) is missing.
A check listed under `known_gaps` in the budget file is expected to fail until the branch named
there lands; it is an xfail(strict) so the entry has to go once the gap is closed.
"""

import json
import os
import shutil
from pathlib import Path

import pytest

from benchmarks.resources import (
    budget,
    components,
    run as harness,
)

pytestmark = pytest.mark.resources

HAS_LIBREOFFICE = bool(shutil.which("soffice") or shutil.which("libreoffice"))
MEASURED = [c for c in components.REGISTRY if c.scenarios]
CASES = [(c.id, name) for c in MEASURED for name in budget.check_names(c.id)]
_cache: dict = {}


def _entry(component_id: str) -> dict:
    """The component's result entry: from RESOURCES_RESULTS if set, else measured now (quick)."""
    if component_id not in _cache:
        path = os.environ.get("RESOURCES_RESULTS")
        if path:
            data = json.loads(Path(path).read_text())
            _cache.update({c["id"]: c for c in data["components"] if c.get("branch") == "main"})
        if component_id not in _cache:
            _cache[component_id] = harness.measure_component(components.get(component_id), quick=True)
    return _cache[component_id]


@pytest.mark.parametrize(("component_id", "check"), CASES, ids=[f"{c}::{n}" for c, n in CASES])
def test_budget(component_id, check, request):
    component = components.get(component_id)
    if component.needs_libreoffice and not HAS_LIBREOFFICE:
        pytest.skip("LibreOffice is not installed (the Open WebUI image has it)")
    gaps = budget.load(component_id).get("known_gaps", {})
    if check in gaps.get("checks", []):
        request.applymarker(
            pytest.mark.xfail(strict=True, reason=f"{gaps.get('branch', '?')}: {gaps.get('reason', '')}")
        )
    result = {c.name: c for c in budget.evaluate(_entry(component_id), budget.load(component_id))}[check]
    if check == "scaling" and result.detail.startswith("not measured"):
        pytest.skip(
            "scaling needs the full run (concurrency 4 and 8): RESOURCES_RESULTS=../bebbibot-internal/benchmarks/resources/results.json"
        )
    assert result.passed, result.detail


def test_every_component_has_a_budget_file():
    missing = [c.id for c in components.REGISTRY if not (budget.BUDGETS / f"{c.id}.toml").exists()]
    assert not missing, f"no budgets/<id>.toml for {missing}"


def test_unmeasured_components_say_why():
    for c in components.REGISTRY:
        if not c.scenarios:
            assert c.notes, f"{c.id} has no scenarios and no note explaining why it is not measured"
