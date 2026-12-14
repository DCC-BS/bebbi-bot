"""Write the OpenAI tools array Open WebUI sends for the default model (run inside the OWUI image): its builtin tools
(time, memory, code interpreter, ask_user, sub-agents ...) and the seeded office tools.

    mkdir -p /tmp/out && docker run --rm --user $(id -u) --tmpfs /tmp/d:uid=$(id -u) -v /tmp/out:/out -v $PWD:/w -w /w \
        -e DATA_DIR=/tmp/d -e PYTHONPATH=/app/backend -e WEBUI_SECRET_KEY=bench-only-0123456789abcdef0123456789 \
        --entrypoint python open-webui:v0.12.4-kdkp-local -m benchmarks.repetition.gen_tools /out/tools.json
    cp /tmp/out/tools.json benchmarks/repetition/data/tools.json
"""

import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import open_webui.utils.tools as owui_tools
from open_webui.utils.tools import get_builtin_tools, get_tool_specs

TOOLS = ["files_tool"]


async def _config_on(*keys):
    """Feature switches as in prod: memory, code interpreter and sub-agents on; web search, notes, channels ... off."""
    off = {
        "subagents.background_enabled",
        "web.search.enable",
        "image_generation.enable",
        "images.edit.enable",
        "notes.enable",
        "channels.enable",
        "automations.enable",
        "calendar.enable",
    }
    return {k: k not in off for k in keys}


def builtin_tools() -> list:
    model = json.loads(Path("seeder/content/models/default.json").read_text())[0]
    owui_tools.Config.get_many = _config_on
    tools = asyncio.run(
        get_builtin_tools(
            MagicMock(),
            {"__user__": {"id": "u", "role": "admin"}, "__event_emitter__": None, "__event_call__": None},
            features={"memory": True, "code_interpreter": True},
            model={"info": {"meta": model["meta"], "params": model["params"]}},
        )
    )
    return [{"type": "function", "function": t["spec"]} for t in tools.values()]


def main():
    out = builtin_tools()
    for name in TOOLS:
        spec = importlib.util.spec_from_file_location(name, Path("seeder/content/tools") / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        instance = module.Tools()
        out += [{"type": "function", "function": s} for s in get_tool_specs(instance)]
    Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
