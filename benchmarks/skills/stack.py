# ruff: noqa: S603, S607  (docker and the repo seeder run with fixed arguments)
"""Set up the Open WebUI under test: accounts, the repo's seeded content, the benchmark's own
skills, lean tool variants and models.

`python -m benchmarks.skills.stack up|down` manages the docker compose project; `bootstrap`
is called by run.py.
"""

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from benchmarks.skills import fixtures
from benchmarks.skills.client import Client

HERE = Path(__file__).parent
REPO = fixtures.REPO
PROJECT = os.environ.get("OWUI_SKILLS_PROJECT", "owui-skills")
PORT = int(os.environ.get("OWUI_SKILLS_PORT", "18132"))
GATEWAY_PORT = int(os.environ.get("OWUI_SKILLS_GATEWAY_PORT", "18232"))
ADMIN = {"name": "Bench Admin", "email": "admin@bench.test", "password": "bench-admin-pw"}
USER = {"name": "Bench User", "email": "user@bench.test", "password": "bench-user-pw", "role": "user"}

# Models the benchmark creates from the seeded `bebbi-bot` (same system prompt and builtin tools).
# name -> (toolIds, skillIds, builtin tool overrides)
PROD_TOOLS = ["files_tool"]
LEAN_TOOLS_IDS = list(fixtures.LEAN_TOOLS)
PROD_SKILLS = ["dokumente-erstellen", "dokumente-bearbeiten"]
LEAN_SKILLS = ["lean-dokumente-erstellen", "lean-dokumente-bearbeiten"]
MODELS = {
    "bench-plain": ([], [], {}),
    "bench-cur-attached": (PROD_TOOLS, PROD_SKILLS, {}),
    "bench-skills-off": ([], [], {"skills": False}),
    "bench-cur-discover": (PROD_TOOLS, [], {}),
    "bench-cur-skills-off": (PROD_TOOLS, PROD_SKILLS, {"skills": False}),
    "bench-lean-attached": (LEAN_TOOLS_IDS, LEAN_SKILLS, {}),
    "bench-lean-discover": (LEAN_TOOLS_IDS, [], {}),
}
# bebbi-bot itself is the production baseline: current tools, both skills attached.

# Open WebUI 0.12.4 office variants (README, "Open WebUI 0.12.4: office skills"). Whether attached
# skills are sent in full or only listed is the instance switch ENABLE_SKILL_LAZY_LOADING, which the
# scenario sets (Scenario.lazy), not the model.
# name -> (toolIds, skillIds, office bullets in the system prompt, office_gate filter)
GATE_ID = "office_gate"
OFFICE_MODELS = {
    "bench-o-attached": (PROD_TOOLS, PROD_SKILLS, True, False),
    "bench-o-noprompt": (PROD_TOOLS, PROD_SKILLS, False, False),
    "bench-o-gated": ([], PROD_SKILLS, False, True),
    # the seeded office skill `dokumente` with sub-files instead of the two (fixtures.merged_office_skill)
    "bench-o-merged": (PROD_TOOLS, [fixtures.MERGED_ID], True, False),
}


def compose(*args: str, data: Path | None = None, env: dict | None = None) -> None:
    files = ["-f", str(HERE / "stack" / "docker-compose.yml")]
    if (env or {}).get("GATEWAY_MODE") == "proxy" or os.environ.get("BENCH_LIVE"):
        files += ["-f", str(HERE / "stack" / "docker-compose.live.yml")]
    e = {
        **os.environ,
        "BENCH_PYLIBS": str(HERE / "stack" / "pylibs"),
        "OWUI_SKILLS_DATA": str(data or HERE / "stack" / "data"),
        **(env or {}),
    }
    subprocess.run(["docker", "compose", "-p", PROJECT, *files, *args], check=True, env=e)


def ensure_pylibs() -> Path:
    """pandas, pypdf, openpyxl, python-docx, python-pptx and matplotlib for the code interpreter stand-in."""
    target = HERE / "stack" / "pylibs"
    if (
        not (target / "pandas").exists()
        or not (target / "docx").exists()
        or not (target / "pptx").exists()
        or not (target / "matplotlib").exists()
    ):
        subprocess.run(
            [
                "uv",
                "pip",
                "install",
                "-q",
                "--link-mode",
                "copy",
                "--target",
                str(target),
                "--python",
                "3.12",
                "pandas",
                "pypdf",
                "openpyxl",
                "python-docx",
                "python-pptx",
                "matplotlib",
            ],
            check=True,
        )
    return target


def configure_code_interpreter(admin: Client) -> None:
    """Code interpreter engine jupyter, pointed at the gateway's stand-in."""
    config = admin.api("GET", "/api/v1/configs/code_execution")
    config.update({
        "ENABLE_CODE_INTERPRETER": True,
        "CODE_INTERPRETER_ENGINE": "jupyter",
        "CODE_INTERPRETER_JUPYTER_URL": "http://skills-gateway:8888",
        "CODE_INTERPRETER_JUPYTER_AUTH": "",
    })
    admin.api("POST", "/api/v1/configs/code_execution", config)


def wait_health(base: str, seconds: int = 240) -> None:
    for _ in range(seconds // 2):
        try:
            if urllib.request.urlopen(base + "/health", timeout=3).status == 200:  # noqa: S310
                return
        except OSError:
            pass
        time.sleep(2)
    raise RuntimeError(f"{base} did not become healthy")


def sign_in(base: str, who: dict) -> str:
    """Token of the account; the first sign-up is the admin."""
    body = json.dumps({k: who[k] for k in ("name", "email", "password")}).encode()
    for path, payload in (
        ("/api/v1/auths/signin", json.dumps({"email": who["email"], "password": who["password"]}).encode()),
        ("/api/v1/auths/signup", body),
    ):
        req = urllib.request.Request(base + path, data=payload, headers={"Content-Type": "application/json"})  # noqa: S310
        try:
            return json.loads(urllib.request.urlopen(req, timeout=30).read())["token"]  # noqa: S310
        except OSError:
            continue
    raise RuntimeError(f"cannot sign in {who['email']}")


def ensure_user(admin: Client, base: str) -> str:
    """A normal user (role user) and its token."""
    try:
        return sign_in(base, USER)
    except RuntimeError:
        pass
    admin.api("POST", "/api/v1/auths/add", {**USER, "profile_image_url": "/user.png"})
    return sign_in(base, USER)


def seed(base: str, token: str) -> None:
    # CONTENT_ROOT may point at another copy of the seed content (e.g. a branch of the seeder not merged yet)
    env = {
        "CONTENT_ROOT": str(REPO / "seeder" / "content"),
        **os.environ,
        "OWUI_BASE_URL": base,
        "OWUI_API_KEY": token,
    }
    subprocess.run([sys.executable, str(REPO / "seeder" / "seed.py")], check=True, env=env, cwd=REPO / "seeder")


def upsert_skill(admin: Client, skill: dict) -> None:
    payload = fixtures.skill_payload(skill)
    if admin.api("GET", f"/api/v1/skills/id/{skill['id']}", ok_codes=(404, 401, 400)):
        admin.api("DELETE", f"/api/v1/skills/id/{skill['id']}/delete")
    admin.api("POST", "/api/v1/skills/create", payload)


def upsert_tool(admin: Client, tool_id: str, source: str, title: str) -> None:
    payload = {
        "id": tool_id,
        "name": title,
        "content": source,
        "meta": {"description": title},
        "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}],
    }
    if admin.api("GET", f"/api/v1/tools/id/{tool_id}", ok_codes=(404, 401, 400)):
        admin.api("POST", f"/api/v1/tools/id/{tool_id}/update", payload)
    else:
        admin.api("POST", "/api/v1/tools/create", payload)


def upsert_function(admin: Client, function_id: str, source: str, title: str, valves: dict | None = None) -> None:
    """Create or replace a filter function and switch it on (not global: models opt in with filterIds)."""
    payload = {"id": function_id, "name": title, "content": source, "meta": {"description": title}}
    current = admin.api("GET", f"/api/v1/functions/id/{function_id}", ok_codes=(404, 401, 400))
    if current:
        admin.api("POST", f"/api/v1/functions/id/{function_id}/update", payload)
    else:
        current = admin.api("POST", "/api/v1/functions/create", payload)
    if not current.get("is_active"):
        admin.api("POST", f"/api/v1/functions/id/{function_id}/toggle")
    if valves:
        admin.api("POST", f"/api/v1/functions/id/{function_id}/valves/update", valves)


def set_skill_lazy_loading(admin: Client, on: bool) -> None:
    """Admin Settings > General > «Load selected skills on demand» (Open WebUI 0.12.4)."""
    config = admin.api("GET", "/api/v1/auths/admin/config")
    if "ENABLE_SKILL_LAZY_LOADING" not in config:
        raise RuntimeError("this Open WebUI has no ENABLE_SKILL_LAZY_LOADING (needs 0.12.4 or later)")
    if config["ENABLE_SKILL_LAZY_LOADING"] != on:
        admin.api("POST", "/api/v1/auths/admin/config", {**config, "ENABLE_SKILL_LAZY_LOADING": on})


def upsert_model(admin: Client, model: dict) -> None:
    if admin.api("GET", "/api/v1/models/model?id=" + model["id"], ok_codes=(404, 401, 400)):
        admin.api("POST", "/api/v1/models/model/update?id=" + model["id"], model)
    else:
        admin.api("POST", "/api/v1/models/create", model)


GATEWAY_URL = "http://skills-gateway:18232/v1"


def bootstrap(base: str, endpoint_model: str, do_seed: bool = True) -> dict:
    """Make the stack ready; returns {"admin": token, "user": token}."""
    wait_health(base)
    admin_token = sign_in(base, ADMIN)
    admin = Client(base, admin_token, "bebbi-bot")
    # The connection is stored in the database after the first start, so the environment alone does not move it.
    admin.api(
        "POST",
        "/openai/config/update",
        {
            "ENABLE_OPENAI_API": True,
            "OPENAI_API_BASE_URLS": [GATEWAY_URL],
            "OPENAI_API_KEYS": ["sk-bench-gateway"],
            "OPENAI_API_CONFIGS": {},
        },
    )
    if do_seed:
        seed(base, admin_token)
    # Point every seeded model at the model the endpoint serves.
    for model_id in ("bebbi-bot", "bebbi-bot-thinking", "web-suche", "websuche-thinking"):
        m = admin.api("GET", f"/api/v1/models/model?id={model_id}", ok_codes=(404,))
        if m and m["base_model_id"] != endpoint_model:
            m["base_model_id"] = endpoint_model
            admin.api("POST", f"/api/v1/models/model/update?id={model_id}", _model_form(m))
    configure_code_interpreter(admin)
    # Users may only chat with a model whose base model they can read; production has an entry for its id.
    prod_base = admin.api("GET", "/api/v1/models/model?id=Gemma/Gemma-4-31B", ok_codes=(404,))
    if prod_base and endpoint_model != "Gemma/Gemma-4-31B":
        base_form = _model_form(prod_base)
        base_form["id"] = base_form["name"] = endpoint_model
        base_form["base_model_id"] = None
        upsert_model(admin, base_form)
    for skill in [*fixtures.BENCH_SKILLS, fixtures.long_skill(), *fixtures.two_office_skills()]:
        upsert_skill(admin, skill)
    lean_tools, lean_skills = fixtures.lean_skills_and_tools()
    for tool_id, source in lean_tools.items():
        upsert_tool(admin, tool_id, source, tool_id)
    for skill in lean_skills.values():
        upsert_skill(admin, skill)
    bebbi = admin.api("GET", "/api/v1/models/model?id=bebbi-bot")
    for model_id, (tools, skills, builtin) in MODELS.items():
        m = _model_form(bebbi)
        m["id"], m["name"] = model_id, model_id
        # ask_user waits for an answer from the browser, which a headless run cannot give: switched off.
        m["meta"] = {
            **m["meta"],
            "toolIds": tools,
            "skillIds": skills,
            "builtinTools": {**m["meta"]["builtinTools"], "user_input": False, **builtin},
        }
        upsert_model(admin, m)
    create_office_models(admin, bebbi)
    if os.environ.get("BENCH_BYPASS", "true") == "false":  # a knowledge base needs the vector database
        create_knowledge_models(admin, bebbi)
    return {"admin": admin_token, "user": ensure_user(admin, base)}


def create_office_models(admin: Client, bebbi: dict) -> None:
    """The Open WebUI 0.12.4 office variants (OFFICE_MODELS) and the office_gate filter they use."""
    upsert_function(admin, GATE_ID, fixtures.office_gate_source(), "Office-Werkzeuge bei Bedarf", {"priority": -10})
    for model_id, (tools, skills, office_prompt, gated) in OFFICE_MODELS.items():
        m = _model_form(bebbi)
        m["id"], m["name"] = model_id, model_id
        if not office_prompt:
            m["params"] = {**m["params"], "system": fixtures.prompt_without_office(m["params"]["system"])}
        m["meta"] = {
            **m["meta"],
            "toolIds": tools,
            "skillIds": skills,
            "filterIds": [GATE_ID] if gated else [],
            "builtinTools": {**m["meta"]["builtinTools"], "user_input": False},
        }
        upsert_model(admin, m)


def create_knowledge_models(admin: Client, bebbi: dict) -> None:
    """Open WebUI 0.12.5 display_file: the knowledge base «Bench Wissen» and two models that have it attached.

    bench-kb is bebbi-bot with the knowledge base; bench-kb-nofilectx also has «Gesamtes Dokument verwenden» off
    (capability file_context), so uploaded files reach the model through the file tools instead of the prompt.
    """
    folder = fixtures.build_knowledge(HERE / "stack" / "kbfiles")
    # The vector database lives in tmpfs and is empty after a restart: always build the knowledge base afresh.
    for old in [k for k in admin.api("GET", "/api/v1/knowledge/")["items"] if k["name"] == fixtures.KB_NAME]:
        admin.api("DELETE", f"/api/v1/knowledge/{old['id']}/delete")
    kb_id = admin.api(
        "POST",
        "/api/v1/knowledge/create",
        {"name": fixtures.KB_NAME, "description": "Reglemente für den Benchmark", "access_grants": []},
    )["id"]
    for name in fixtures.KB_FILES:
        f = admin.upload(folder / name, whole_document=False)
        admin.api("POST", f"/api/v1/knowledge/{kb_id}/file/add", {"file_id": f["id"]})
    for model_id, file_context in (("bench-kb", True), ("bench-kb-nofilectx", False)):
        m = _model_form(bebbi)
        m["id"], m["name"] = model_id, model_id
        m["meta"] = {
            **m["meta"],
            "knowledge": [{"type": "collection", "id": kb_id, "name": fixtures.KB_NAME}],
            "capabilities": {**m["meta"]["capabilities"], "file_context": file_context},
            "builtinTools": {**m["meta"]["builtinTools"], "user_input": False},
        }
        upsert_model(admin, m)
    nofilectx = _model_form(bebbi)  # no knowledge attached, file_context off: the file tools without a knowledge base
    nofilectx["id"] = nofilectx["name"] = "bench-nofilectx"
    nofilectx["meta"] = {
        **nofilectx["meta"],
        "capabilities": {**nofilectx["meta"]["capabilities"], "file_context": False},
        "builtinTools": {**nofilectx["meta"]["builtinTools"], "user_input": False},
    }
    upsert_model(admin, nofilectx)


def _model_form(m: dict) -> dict:
    return {
        "id": m["id"],
        "base_model_id": m["base_model_id"],
        "name": m["name"],
        "params": m["params"],
        "meta": m["meta"],
        "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}],
        "is_active": True,
    }


def set_skill_active(admin: Client, active: set[str]) -> None:
    """Only the given skills are active (listed to the model); the others are switched off."""
    for s in admin.api("GET", "/api/v1/skills/") or []:
        if s["is_active"] != (s["id"] in active):
            admin.api("POST", f"/api/v1/skills/id/{s['id']}/toggle")


def set_chat_config(admin: Client, **values) -> None:
    config = admin.api("GET", "/api/v1/chats/config")
    admin.api("POST", "/api/v1/chats/config", {**config, **values})


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    data = Path(os.environ.get("OWUI_SKILLS_DATA", HERE / "stack" / "data"))
    if cmd == "up":
        data.mkdir(parents=True, exist_ok=True)
        compose("up", "-d", data=data)
    elif cmd == "down":
        compose("down", data=data)
        # The container writes as root; remove its data the same way.
        subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "-v",
                f"{data}:/d",
                "--entrypoint",
                "sh",
                os.environ.get("OWUI_IMAGE", "open-webui:v0.13.5-kdkp-local"),
                "-c",
                "rm -rf /d/* /d/.[!.]*",
            ],
            check=False,
        )
    else:
        raise SystemExit("usage: python -m benchmarks.skills.stack up|down")


if __name__ == "__main__":
    main()
