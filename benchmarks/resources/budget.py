"""Budgets (budgets/<component>.toml) and the checks that compare a measured component against them."""

import tomllib
from dataclasses import dataclass
from pathlib import Path

BUDGETS = Path(__file__).resolve().parent / "budgets"
WARN_AT = 0.75  # share of a budget that is used up before the status turns to warn


@dataclass
class Check:
    name: str
    passed: bool
    detail: str
    used: float = 0.0  # measured / budget, for the warn threshold


def load(component_id: str) -> dict:
    return tomllib.loads((BUDGETS / f"{component_id}.toml").read_text())


def check_names(component_id: str) -> list:
    from benchmarks.resources import components

    b = load(component_id)["budget"]
    names = [f"limits.{n}" for n in b.get("required_limits", [])]
    names += [f"outcome:{s.name}" for s in components.get(component_id).scenarios if not is_over_cap(s.name)]
    for key, name in (
        ("p95_ms", "p95"),
        ("worst_p95_ms", "worst_p95"),
        ("peak_rss_mb", "peak_rss"),
        ("loop_lag_ms", "loop_lag"),
    ):
        if key in b:
            names.append(name)
    names.append("scaling")
    if b.get("linearity"):
        names.append("linearity")
    return names


def is_over_cap(name: str) -> bool:
    return name.startswith("over the cap")


def is_realistic(scenario: dict) -> bool:
    return scenario["name"].startswith("realistic")


def _at_one(entry: dict, realistic: bool | None = None) -> list:
    rows = [s for s in entry["scenarios"] if s["concurrency"] == 1]
    if realistic is None:
        return rows
    return [s for s in rows if is_realistic(s) == realistic]


def _worst_of(rows: list, key: str):
    row = max(rows, key=lambda s: s[key], default=None)
    return (row[key], row["name"]) if row else (0.0, "-")


def _limit_check(name: str, entry: dict) -> Check:
    declared = entry["limits"].get(name)
    if name == "max_input_chars":
        # Behaviour first: an input over the cap must be refused, whatever the code calls its limit.
        over = [s for s in _at_one(entry) if is_over_cap(s["name"])]
        if over:
            bad = [s for s in over if not s["ok"]]
            if bad:
                return Check(f"limits.{name}", False, f"{bad[0]['name']} was not refused: {bad[0]['note'][:100]}")
            return Check(f"limits.{name}", True, "the input over the cap is refused")
    if declared is None:
        return Check(f"limits.{name}", False, f"{name} is missing")
    return Check(f"limits.{name}", True, f"{name} is set to {declared}")


def _scaling(entry: dict) -> Check:
    """Parallel calls must not crash, and memory must stay within one call's peak times the calls that may run at once."""
    slots = entry["limits"].get("concurrency")
    by_name: dict = {}
    for s in entry["scenarios"]:
        by_name.setdefault(s["name"], {})[s["concurrency"]] = s
    if not any(len(rows) > 1 for rows in by_name.values()):
        return Check("scaling", True, "not measured (concurrency 1 only)")
    bad = []
    for name, rows in by_name.items():
        one = rows.get(1)
        for c, row in rows.items():
            if c == 1 or one is None:
                continue
            parallel = min(c, slots or c)
            if "LibreOffice" in row["note"]:
                parallel = max(parallel, min(c, 2))  # its own two slots
            allowed = one["peak_rss_mb"] * parallel * 1.5 + 60
            if one["ok"] and not row["ok"]:
                bad.append(f"{name} (c={c}) {row['note'][:80]}")
            elif row["peak_rss_mb"] > allowed:
                bad.append(
                    f"{name} (c={c}) uses {row['peak_rss_mb']:.0f} MB, one call {one['peak_rss_mb']:.0f} MB x {min(c, slots or c)} slots"
                )
    return Check(
        "scaling", not bad, "; ".join(bad[:3]) if bad else "memory and outcomes hold at 4 and 8 parallel calls"
    )


def evaluate(entry: dict, budget: dict) -> list:
    """Every check of one component against its budget; `entry` has the results.json component shape."""
    b = budget["budget"]
    checks = [_limit_check(name, entry) for name in b.get("required_limits", [])]
    for s in _at_one(entry):
        if not is_over_cap(s["name"]):
            checks.append(Check(f"outcome:{s['name']}", s["ok"], "ended as expected" if s["ok"] else s["note"][:200]))
    for key, name, realistic, field in (
        ("p95_ms", "p95", True, "p95_ms"),
        ("worst_p95_ms", "worst_p95", False, "p95_ms"),
        ("peak_rss_mb", "peak_rss", None, "peak_rss_mb"),
        ("loop_lag_ms", "loop_lag", None, "loop_lag_max_ms"),
    ):
        if key not in b:
            continue
        value, where = _worst_of(_at_one(entry, realistic), field)
        limit = b[key]
        checks.append(
            Check(
                name,
                value <= limit,
                f"{value:.0f} against a budget of {limit} ({where})",
                value / limit if limit else 0,
            )
        )
    checks.append(_scaling(entry))
    if b.get("linearity"):
        lin = entry.get("linearity") or {}
        ratio = lin.get("ratio_1mb_vs_100kb")
        ok = lin.get("ok") is not False
        detail = (
            f"1 MB takes {ratio:.1f}x the time of 100 kB (linear: 10x, limit {LINEAR_LIMIT}x)"
            if ratio
            else str(lin.get("note", "not measured"))
        )
        checks.append(Check("linearity", ok, detail))
    return checks


LINEAR_LIMIT = 20.0


def status_of(checks: list, warn_at: float = WARN_AT) -> str:
    if any(not c.passed for c in checks):
        return "fail"
    return "warn" if any(c.used >= warn_at for c in checks) else "ok"
