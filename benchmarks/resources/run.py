"""Run the resource harness and write results.json.

    uv run python -m benchmarks.resources.run --out benchmarks/resources/results.json
    uv run python -m benchmarks.resources.run --only create_docx,dr_delivery --quick
    docker run --rm -v "$PWD:/work" -w /work -e PYTHONPATH=/work <image> python3 -m benchmarks.resources.run ...   # see README

Each cell (scenario x concurrency) runs in a fresh process (worker.py). --quick measures concurrency 1 only.
"""

import argparse
import contextlib
import json
import os
import platform
import re
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from benchmarks.resources import (
    budget as budgets,
    capacity,
    components,
    env,
)

LINEARITY_SIZES = (100_000, 1_000_000)


def cell(spec: dict, timeout: int) -> dict:
    """Run one worker; a cell that crashes, is killed or runs out of time still yields a result."""
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "benchmarks.resources.worker", json.dumps(spec)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
        env={**os.environ, "PYTHONPATH": os.pathsep.join([str(env.HARNESS_ROOT), os.environ.get("PYTHONPATH", "")])},
        cwd=str(env.HARNESS_ROOT),
    )
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        return {
            "outcome": "crash",
            "note": f"no result within {timeout} s (killed)",
            "p50_ms": timeout * 1000.0,
            "p95_ms": timeout * 1000.0,
            "cpu_ms": 0.0,
            "peak_rss_mb": 0.0,
            "loop_lag_max_ms": 0.0,
        }
    for line in reversed(out.splitlines()):
        if line.startswith("RESULT "):
            result = json.loads(line[7:])
            break
    else:
        reason = (
            "killed by the kernel (out of memory?)"
            if proc.returncode == -signal.SIGKILL
            else f"exit {proc.returncode}: {err.strip()[-200:]}"
        )
        result = {"outcome": "crash", "note": reason}
    result.setdefault("p50_ms", 0.0)
    result.setdefault("p95_ms", 0.0)
    result.setdefault("cpu_ms", 0.0)
    result.setdefault("peak_rss_mb", 0.0)
    result.setdefault("loop_lag_max_ms", 0.0)
    return result


def scenario_entry(scenario, concurrency: int, result: dict) -> dict:
    ok = result["outcome"] == scenario.expect or (scenario.expect == "either" and result["outcome"] in ("ok", "error"))
    note = result.get("note", "")
    if result["outcome"] != "ok":
        note = f"{result['outcome']}: {note}"
    if result.get("lo_slots"):
        note += f" [includes {result['lo_slots']} x {result.get('child_rss_mb', 0):.0f} MB LibreOffice]"
    return {
        "name": scenario.name,
        "concurrency": concurrency,
        "p50_ms": round(result["p50_ms"], 1),
        "p95_ms": round(result["p95_ms"], 1),
        "cpu_ms": round(result["cpu_ms"], 1),
        "peak_rss_mb": round(result["peak_rss_mb"], 1),
        "loop_lag_max_ms": round(result["loop_lag_max_ms"], 1),
        "ok": bool(ok),
        "note": note.strip()[:240],
    }


def linearity(component, log) -> dict:
    if component.pathological is None:
        return {"ratio_1mb_vs_100kb": None, "ok": None, "note": "no pathological input defined"}
    times = {}
    for size in LINEARITY_SIZES:
        result = cell({"component": component.id, "linearity_size": size, "concurrency": 1, "rounds": 4}, 90)
        if result["outcome"] != "ok" and re.search(r"LimitError|too long|too large", result.get("note", "")):
            # Refused above its cap: the cap is what keeps the time linear.
            return {
                "ratio_1mb_vs_100kb": None,
                "ok": True,
                "note": f"{size // 1000} kB input is refused: {result['note'][:100]}",
            }
        if result["outcome"] != "ok":
            log(f"    linearity {size}: {result['outcome']} {result.get('note', '')}")
            return {
                "ratio_1mb_vs_100kb": None,
                "ok": False,
                "note": f"{size // 1000} kB input: {result['outcome']} ({result.get('note', '')[:120]})",
            }
        times[size] = max(result["p50_ms"], 5.0)
    ratio = times[LINEARITY_SIZES[1]] / times[LINEARITY_SIZES[0]]
    return {
        "ratio_1mb_vs_100kb": round(ratio, 2),
        "ok": ratio <= budgets.LINEAR_LIMIT,
        "note": f"{times[LINEARITY_SIZES[0]]:.0f} ms -> {times[LINEARITY_SIZES[1]]:.0f} ms",
    }


def measure_component(
    component, quick: bool = False, branch: str = "main", log=lambda _m: None, with_linearity: bool = True
) -> dict:
    scenarios = []
    for scenario in component.scenarios:
        if scenario.needs_libreoffice and not env.has_libreoffice():
            log(f"  skip {scenario.name}: no LibreOffice")
            continue
        for concurrency in (1,) if quick else scenario.concurrency:
            rounds = max(2, scenario.rounds - 1) if quick and scenario.rounds > 1 else scenario.rounds
            started = time.monotonic()
            result = cell(
                {"component": component.id, "scenario": scenario.name, "concurrency": concurrency, "rounds": rounds},
                scenario.timeout_s,
            )
            row = scenario_entry(scenario, concurrency, result)
            scenarios.append(row)
            log(
                f"  {scenario.name} c={concurrency}: p95 {row['p95_ms']:.0f} ms, rss {row['peak_rss_mb']:.0f} MB, lag {row['loop_lag_max_ms']:.0f} ms, "
                f"{'ok' if row['ok'] else 'UNEXPECTED'} ({time.monotonic() - started:.0f} s)"
            )
    lin = linearity(component, log) if with_linearity else {"ratio_1mb_vs_100kb": None, "ok": None, "note": "skipped"}
    return assemble(component, scenarios, lin, branch)


def assemble(component, scenarios: list, lin: dict, branch: str, limits: dict | None = None) -> dict:
    if limits is None:
        try:
            limits = {
                "max_input_chars": None,
                "concurrency": None,
                "timeout_s": None,
                "other": None,
                **component.limits(),
            }
        except Exception as e:  # a probe that cannot load the module is a finding too
            limits = {
                "max_input_chars": None,
                "concurrency": None,
                "timeout_s": None,
                "other": f"limits could not be read: {e}",
            }
    budget_file = budgets.load(component.id) if (budgets.BUDGETS / f"{component.id}.toml").exists() else {"budget": {}}
    b = budget_file["budget"]
    entry = {
        "id": component.id if branch == "main" else f"{component.id}@{branch}",
        "name": component.name,
        "kind": component.kind,
        "file": component.file,
        "branch": branch,
        "runs_in": component.runs_in,
        "untrusted_input": component.untrusted_input,
        "limits": limits,
        "budget": {"p95_ms": b.get("p95_ms", 0), "peak_rss_mb": b.get("peak_rss_mb", 0)},
        "scenarios": scenarios,
        "linearity": lin,
        "status": "ok",
        "gaps": [],
        "notes": component.notes,
    }
    if scenarios:
        checks = budgets.evaluate(entry, budget_file)
        entry["gaps"] = [f"{c.name}: {c.detail}" for c in checks if not c.passed]
        entry["status"] = budgets.status_of(checks)
        extra = {k: v for k, v in b.items() if k not in ("p95_ms", "peak_rss_mb", "required_limits", "linearity")}
        entry["notes"] = f"{component.notes} Also budgeted: {extra}.".strip()
        known = budget_file.get("known_gaps")
        if known and entry["gaps"]:
            entry["notes"] += f" Known gaps ({known.get('branch', '')}): {known.get('reason', '')}"
    else:
        entry["status"] = "ok"
    return entry


def reassess(source: Path, out: Path, profile: dict) -> int:
    """Budgets and the capacity model change more often than the measurements: evaluate the stored ones again."""
    data = json.loads(source.read_text())
    entries = []
    for old in data["components"]:
        entry = assemble(
            components.get(old["id"].split("@")[0]), old["scenarios"], old["linearity"], old["branch"], old["limits"]
        )
        entry["id"] = old["id"]
        measured = old["notes"][old["notes"].find(" Measured ") :] if " Measured " in old["notes"] else ""
        entry["notes"] += measured
        entries.append(entry)
    data["components"] = entries
    data["pod_profiles"] = profile["pods"]
    data["capacity"] = capacity.model(entries, profile)
    data["assumptions"] = capacity.assumptions(profile)
    out.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return 0


def host_info() -> dict:
    cpu = "unknown"
    try:
        cpu = next(
            line.split(":", 1)[1].strip()
            for line in Path("/proc/cpuinfo").read_text().splitlines()
            if line.startswith("model name")
        )
    except (OSError, StopIteration):
        cpu = platform.processor() or platform.machine()
    ram_gb = 0.0
    with contextlib.suppress(OSError, ValueError, IndexError):
        ram_gb = round(int(Path("/proc/meminfo").read_text().split()[1]) / 1024 / 1024, 1)
    limit = Path("/sys/fs/cgroup/cpu.max")
    cpus = os.cpu_count() or 1
    try:
        quota, period = limit.read_text().split()
        if quota != "max":
            cpus = max(1, round(int(quota) / int(period)))
    except (OSError, ValueError):
        pass
    return {"cpu": cpu, "cpus": cpus, "ram_gb": ram_gb}


def git_ref(root: Path) -> str:
    if os.environ.get("RESOURCES_GIT_REF"):  # inside the image there is no usable git
        return os.environ["RESOURCES_GIT_REF"]

    def git(*args):
        try:
            return subprocess.run(  # noqa: S603
                ["git", "-C", str(root), *args],  # noqa: S607
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return ""

    return f"{git('rev-parse', '--abbrev-ref', 'HEAD') or 'unknown'}@{git('rev-parse', '--short', 'HEAD') or 'unknown'}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="benchmarks/resources/results.json")
    parser.add_argument("--only", default="", help="comma-separated component ids")
    parser.add_argument("--quick", action="store_true", help="concurrency 1 only, fewer rounds")
    parser.add_argument("--no-linearity", action="store_true")
    parser.add_argument(
        "--environment", default=os.environ.get("RESOURCES_ENVIRONMENT", "local"), help="local or image:<tag>"
    )
    parser.add_argument(
        "--branch-of", default="", help="tag every entry with this branch name (measuring a worktree via KDKP_ROOT)"
    )
    parser.add_argument(
        "--merge", default="", help="merge the components of this results.json into the output (other branches)"
    )
    parser.add_argument(
        "--reassess", default="", help="re-evaluate a results.json against the current budgets, without measuring"
    )
    parser.add_argument(
        "--capacity-profile",
        default="",
        help=f"deployment profile JSON for the capacity model (default: ${capacity.PROFILE_ENV}, else the example)",
    )
    args = parser.parse_args()

    def log(message: str) -> None:
        print(message, flush=True)

    profile = capacity.load_profile(args.capacity_profile or None)
    if args.reassess:
        return reassess(Path(args.reassess), Path(args.out), profile)
    wanted = {x for x in args.only.split(",") if x}
    branch = args.branch_of or "main"
    started = time.monotonic()
    entries = []
    for component in components.REGISTRY:
        if wanted and component.id not in wanted:
            continue
        log(f"{component.id}")
        entries.append(measure_component(component, args.quick, branch, log, not args.no_linearity))
    header = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_ref": git_ref(env.ROOT),
        "environment": args.environment,
        "host": host_info(),
    }
    if args.merge and Path(args.merge).exists():
        # Entries measured here (another branch, maybe not in the image) join a finished run, whose header stays.
        merged = json.loads(Path(args.merge).read_text())
        for e in entries:
            e["notes"] += (
                f" Measured {header['generated_at']} in environment {args.environment} on {header['host']['cpu']}."
            )
        header = {k: merged[k] for k in header}
        mine = {e["id"] for e in entries}
        entries = [e for e in merged["components"] if e["id"] not in mine] + entries
    data = {
        **header,
        "pod_profiles": profile["pods"],
        "components": entries,
        "capacity": capacity.model(entries, profile),
        "assumptions": capacity.assumptions(profile),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    log(f"wrote {out} in {time.monotonic() - started:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
