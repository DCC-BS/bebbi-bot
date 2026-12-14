"""One measurement cell in its own process: `python -m benchmarks.resources.worker '<json spec>'`.

The spec names a component and either a scenario or a linearity size, plus concurrency and rounds. The last
line printed is `RESULT <json>`. A fresh process per cell keeps one cell's memory out of the next one's numbers.
"""

import asyncio
import json
import os
import sys
import traceback

from benchmarks.resources import components, env, measure


def main() -> int:
    spec = json.loads(sys.argv[1])
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        os.environ.pop(var, None)
    env.prepare_path()
    component = components.get(spec["component"])
    try:
        if "linearity_size" in spec:
            call = component.pathological(spec["linearity_size"])
            spawns = 0
        else:
            scenario = next(s for s in component.scenarios if s.name == spec["scenario"])
            call = scenario.setup()
            spawns = scenario.spawns
        result = asyncio.run(measure.run_cell(call, spec["concurrency"], spec["rounds"]))
        slots = min(spec["concurrency"], 2) if spawns else 0
        result["peak_rss_mb"] += result["child_rss_mb"] * slots
        result["lo_slots"] = slots
    except Exception as e:
        result = {
            "outcome": "crash",
            "note": f"setup failed: {type(e).__name__}: {e}",
            "traceback": traceback.format_exc()[-1500:],
        }
    print("RESULT " + json.dumps(result), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
