"""Run benchmarks/office_edit against the tool-to-skill variants of the skills stack.

    uv run python -m benchmarks.skills.office_compare --runs 3 --out <folder>

The variants are the models `stack.bootstrap` creates (see README): the production setup, the
same tools with the skills left to discovery, and lean tools with their usage text in a skill, with
the skills attached or only listed. The office_edit client does not send the skill ids that the browser
preselects, which since Open WebUI 0.12.3 is what loads an attached skill; this runner sends them.
"""

import argparse
import json
import time
from pathlib import Path

from benchmarks.office_edit import run as office_run
from benchmarks.office_edit.fixtures import build
from benchmarks.office_edit.scenarios import SCENARIOS
from benchmarks.skills import stack
from benchmarks.skills.client import Client
from benchmarks.skills.scenarios import ACTIVE, OFFICE_VARIANTS

HERE = Path(__file__).parent
# variant -> (model, active skills, ENABLE_SKILL_LAZY_LOADING)
VARIANTS = {
    "cur-attached": ("bench-cur-attached", "cur", False),
    "cur-discover": ("bench-cur-discover", "cur", False),
    "skills-off-attached-real": ("bench-cur-skills-off", "cur", False),
    "lean-attached": ("bench-lean-attached", "lean", False),
    "lean-discover": ("bench-lean-discover", "lean", False),
    # Open WebUI 0.12.4 (README, "Open WebUI 0.12.4: office skills"); need the 0.12.4 image.
    **{f"o-{name}": (model, active, lazy) for name, (model, lazy, active) in OFFICE_VARIANTS.items() if name != "prod"},
    # Open WebUI 0.13: attached files preloaded (production) or read through the chat file tools (filetools.py models).
    "preload": ("bench-preload", "cur", False),
    "filetools": ("bench-filetools", "cur", False),
    "filetools-tuned": ("bench-filetools-tuned", "cur", False),
    "own-files": ("bench-own-files", "cur", False),
}
DEFAULT_VARIANTS = [
    v for v in VARIANTS if not v.startswith("o-") and v not in ("preload", "filetools", "filetools-tuned")
]


class BrowserLike(Client):
    """The office_edit client interface, sending like the browser (tools and skills preselected)."""

    def send(self, text: str, files: list, timeout: int = 900) -> dict:
        return self.send_chat(text, files, timeout=timeout)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base-url", default=f"http://localhost:{stack.PORT}")
    p.add_argument("--variants", nargs="*", default=DEFAULT_VARIANTS, help=f"any of {', '.join(VARIANTS)}")
    p.add_argument("--only", nargs="*", default=[], help="office_edit scenario ids or prefixes")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--out", type=Path, default=HERE / "results" / ("office-" + time.strftime("%Y%m%d-%H%M%S")))
    args = p.parse_args()

    admin_token = stack.sign_in(args.base_url, stack.ADMIN)
    admin = Client(args.base_url, admin_token, "bebbi-bot")
    selected = [s for s in SCENARIOS.values() if not args.only or any(s.id.startswith(x) for x in args.only)]
    fixtures = build(args.out / "fixtures")
    summary = {}
    for variant in args.variants:
        model, active, lazy = VARIANTS[variant]
        stack.set_skill_active(admin, ACTIVE[active])
        if lazy or variant.startswith("o-"):  # needs 0.12.4; the older variants leave the switch alone
            stack.set_skill_lazy_loading(admin, lazy)
        owui = BrowserLike(args.base_url, admin_token, model)
        records = []
        for run_no in range(1, args.runs + 1):
            for scenario in selected:
                folder = args.out / variant / f"run{run_no}" / scenario.id
                try:
                    record = office_run.run_scenario(owui, scenario, fixtures, folder)
                except Exception as e:  # keep going; the failure is a result
                    record = {
                        "scenario": scenario.id,
                        "passed": False,
                        "seconds": 0,
                        "tool_calls": {},
                        "files": [],
                        "checks": [{"name": "run", "passed": False, "error": f"{type(e).__name__}: {e}"}],
                    }
                records.append(record)
                print(f"{variant} run {run_no} {scenario.id}: {'pass' if record['passed'] else 'FAIL'}", flush=True)
        (args.out / variant).mkdir(parents=True, exist_ok=True)
        (args.out / variant / "report.md").write_text(office_run.report(records, model))
        summary[variant] = {
            ext: [
                sum(r["passed"] for r in records if SCENARIOS[r["scenario"]].file.endswith(ext)),
                sum(1 for r in records if SCENARIOS[r["scenario"]].file.endswith(ext)),
            ]
            for ext in (".docx", ".pptx", ".xlsx")
        }
        summary[variant]["all"] = [sum(r["passed"] for r in records), len(records)]
    stack.set_skill_active(admin, ACTIVE["default"] | ACTIVE["cur"])
    if any(VARIANTS[v][2] for v in args.variants):
        stack.set_skill_lazy_loading(admin, False)
    (args.out / "summary.json").write_text(json.dumps(summary, indent=1))
    lines = ["| Variant | Word | PowerPoint | Excel | All |", "|---|---|---|---|---|"]
    for variant, s in summary.items():
        lines.append(
            f"| {variant} | " + " | ".join(f"{s[k][0]}/{s[k][1]}" for k in (".docx", ".pptx", ".xlsx", "all")) + " |"
        )
    (args.out / "report.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
