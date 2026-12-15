"""Contract checks for the checked-in files under seeder/content/."""

import json
import re
from pathlib import Path

import pytest
from kdkp_seeder import seeding as seed
from kdkp_seeder.janitor import models, users

REPO = Path(__file__).resolve().parents[2]
CONTENT = REPO / "seeder" / "content"
UPSTREAM_UI_CONTROLS = REPO / "tests" / "data" / "ui_visibility_controls.txt"

CHAT_MODEL_FILES = [
    "default.json",
    "default_thinking.json",
    "websuche.json",
    "websuche_thinking.json",
    "linux_sandbox.json",
]
REPETITION_GUARD = {"max_pattern_size": 2, "min_pattern_size": 1, "min_count": 500}
SAMPLING_KEYS = {
    "temperature",
    "top_p",
    "top_k",
    "repetition_penalty",
    "presence_penalty",
    "frequency_penalty",
    "max_tokens",
}

PROMPT_VAR = re.compile(r"{{\s*([^|}\s]+)\s*\|\s*([^}]+)\s*}}")
PROMPT_PROP = re.compile(r'(\w+)(?:=("[^"]*"|\[[^\]]*\]))?')


def _seeded_models() -> list[dict]:
    out = []
    for path in sorted((CONTENT / "models").glob("*.json")):
        doc = json.loads(path.read_text())
        out.extend(doc if isinstance(doc, list) else [doc])
    return out


def test_shipped_content_has_no_stray_files():
    # Everything in the image's content dir is seeded.
    for res in seed.RESOURCES:
        for path in (CONTENT / res["name"]).iterdir():
            if not path.is_file():
                continue  # __pycache__ from test imports
            assert path.name.endswith(res["ext"]), path.name


def test_seeded_servers_are_on_and_public():
    for path in sorted((CONTENT / "tool-servers").iterdir()):
        conf = seed.tool_server_payload(json.loads(path.read_text()))["config"]
        assert conf["enable"], path.name
        assert seed.PUBLIC_READ_GRANT in (conf.get("access_grants") or []), path.name


def test_every_prompt_is_a_labelled_form():
    # Open WebUI's chat input opens a form for `{{name | type:prop=value:flag}}`.
    for path in sorted((CONTENT / "prompts").glob("*.md")):
        fields, content = seed.parse(path.read_text(), "markdown")
        assert fields.get("command", "").startswith("/"), path.name
        assert "CLIPBOARD" not in content, path.name  # needs clipboard permission; the form replaces it
        found = PROMPT_VAR.findall(content)
        assert found, path.name
        assert content.count("{{") == len(found), f"{path.name}: placeholder without a type"
        required = 0
        for var, definition in found:
            kind, _, rest = definition.partition(":")
            props = {k: json.loads(v) if v else True for k, v in PROMPT_PROP.findall(rest)}
            assert kind.strip() in {"text", "textarea", "select"}, (path.name, var)
            assert "label" in props, (path.name, var)
            if kind.strip() == "select":
                assert props.get("default") in props["options"], (path.name, var)
            required += props.get("required", False) is True
        if path.name != "zusammenfassung.md":  # may summarise an attached document instead
            assert required >= 1, path.name


def test_deep_research_content_is_gated_and_action_is_model_scoped():
    for name in ("bebbi_deep_research.py", "bebbi_deep_research_download.py"):
        fields, _ = seed.parse((CONTENT / "functions" / name).read_text(), "python")
        assert fields.get("requires_env") == "DR_SERVICE_TOKEN, DR_SERVICE_URL", name

    # Global, the action and its icon ride in every chat request (model_item), which the Airlock WAF blocked.
    dl_fields, _ = seed.parse((CONTENT / "functions" / "bebbi_deep_research_download.py").read_text(), "python")
    assert seed.declared_global(dl_fields) is False
    assert not dl_fields.get("icon_url", "").startswith("data:")
    dr_meta = json.loads((CONTENT / "models" / "deep_research.json").read_text())[0]["meta"]
    assert "bebbi_deep_research_download" in dr_meta["actionIds"]


def test_linux_sandbox_is_gated_on_its_services():
    # The tool needs the sandbox's services behind /sandbox/ (docs/linux-sandbox.md): the deployment sets
    # LINUX_SANDBOX_ENABLED on the seeder Job only where they run, so neither the tool nor its model appears without them.
    fields, _ = seed.parse((CONTENT / "tools" / "linux_sandbox.py").read_text(), "python")
    assert fields.get("requires_env") == "LINUX_SANDBOX_ENABLED"
    model = json.loads((CONTENT / "models" / "linux_sandbox.json").read_text())[0]
    assert model["requires_env"] == ["LINUX_SANDBOX_ENABLED"]
    assert "linux_sandbox" in model["meta"]["toolIds"]
    assert model["params"]["function_calling"] == "native"
    # The sandbox replaces Pyodide's code interpreter on this model; both on would offer two ways to run code.
    assert model["meta"]["builtinTools"]["code_interpreter"] is False
    assert "requires_env" not in seed.model_payload(model)
    # Previews load only from the app's own server (CSP) and the sandbox reaches no CDN: the model must not try CDN links.
    assert "CDN" in model["params"]["system"]
    assert "CDN" in (CONTENT / "tools" / "linux_sandbox.py").read_text()


def test_shipped_models_stay_a_noop_against_a_server_that_adds_nulls():
    for cfg in _seeded_models():
        payload = seed.model_payload(cfg)
        live = dict(payload, meta={**payload["meta"], "background_image_url": None, "knowledge": None})
        assert not seed.model_needs_update(live, payload), cfg["id"]


def test_seeded_models_decide_every_builtin_category_and_capabilities():
    all_models = _seeded_models()
    assert all_models
    for model in all_models:
        meta = model["meta"]
        # A missing key means enabled; `notifications` is forced off by seed.model_payload.
        declared = set(meta.get("builtinTools", {})) | {"notifications"}
        missing = set(models.BUILTIN_TOOL_CATEGORIES) - declared
        assert not missing, f"{model['id']} leaves {sorted(missing)} to the upstream default"
        assert meta["builtinTools"].get("tools") is False, model["id"]
        assert meta["builtinTools"].get("users") is False, model["id"]  # 0.13.5: search_users
        if meta.get("capabilities") is not None:
            assert meta["capabilities"].get("video_generation") is False, model["id"]
        if not meta.get("hidden") and meta.get("builtinTools", {}).get("code_interpreter"):
            assert "code_interpreter" in meta.get("defaultFeatureIds", []), model["id"]


def test_seeded_chat_models_read_files_only_through_files_tool():
    all_models = _seeded_models()
    chat = [m for m in all_models if m.get("base_model_id")]
    assert {m["id"] for m in chat} == {
        "bebbi-bot",
        "web-suche",
        "bebbi-bot-thinking",
        "websuche-thinking",
        "linux-sandbox",
    }
    for model in chat:
        meta = model["meta"]
        assert meta["capabilities"]["file_context"] is False, model["id"]
        assert meta["builtinTools"]["files"] is False, model["id"]
        assert "files_tool" in meta["toolIds"], model["id"]
    for model in all_models:
        if not model.get("base_model_id") and model["id"].startswith("bebbi_deep_research"):
            assert model["meta"]["capabilities"]["file_context"] is False
        elif not model.get("base_model_id"):
            assert model["meta"]["capabilities"]["file_context"] is True, model["id"]


@pytest.mark.parametrize("name", CHAT_MODEL_FILES)
def test_chat_models_carry_the_repetition_guard_and_no_sampling_overrides(name):
    for model in json.loads((CONTENT / "models" / name).read_text()):
        params = model["params"]
        assert json.loads(params["custom_params"]["repetition_detection"]) == REPETITION_GUARD
        assert not SAMPLING_KEYS & params.keys()
        assert not SAMPLING_KEYS & params["custom_params"].keys()


def test_shipped_configs_keep_required_safety_defaults():
    embedding = json.loads((CONTENT / "configs" / "embedding.json").read_text())
    assert embedding["RAG_EMBEDDING_CONCURRENT_REQUESTS"] == 2

    audio = json.loads((CONTENT / "configs" / "audio.json").read_text())
    assert audio["realtime"]["ENABLED"] is False

    perms = json.loads((CONTENT / "configs" / "permissions.json").read_text())
    assert perms["workspace"]["models"] is False
    assert perms["chat"]["valves"] is False
    assert perms["chat"]["params"] is False
    # Skills: only knowledge admins create and share them (groups/permissions.json), never with everyone.
    assert perms["workspace"]["skills"] is False
    assert perms["sharing"]["skills"] is False
    assert perms["sharing"]["public_skills"] is False
    group = json.loads((CONTENT / "groups" / "permissions.json").read_text())["AP_PD-StatA_OpenWebUi-KnowledgeAdmin"]
    assert group["workspace"]["skills"] is True
    assert group["sharing"]["skills"] is True
    assert group["sharing"]["public_skills"] is False


def test_seeded_ids_cover_every_seeded_resource_type():
    ids = users.seeded_ids(str(CONTENT))
    assert {"bebbi-bot", "web-suche"} <= models.seeded_model_ids(str(CONTENT))
    assert "web-suche" in ids["model"]
    assert "files_tool" in ids["tool"]
    assert "context_usage" in ids["function"]
    assert "dokumente" in ids["skill"]
    assert any(cmd.startswith("/") for cmd in ids["prompt"])


def test_the_shipped_removed_json_names_nothing_that_is_still_declared():
    path = CONTENT / seed.REMOVED_FILE
    if not path.is_file():
        pytest.skip("no content/removed.json")
    declared = seed.declared_ids(str(CONTENT))
    assert [r for r in seed.load_removed(str(path)) if r[1] in declared.get(r[0], ())] == []


def test_shipped_ui_visibility_ids_exist_upstream_and_hide_denied_model_controls():
    upstream = {line for line in UPSTREAM_UI_CONTROLS.read_text().splitlines() if line and not line.startswith("#")}
    shipped = json.loads((CONTENT / "ui" / "visibility.json").read_text())

    assert set(shipped) <= upstream, sorted(set(shipped) - upstream)
    assert all(v is False for v in shipped.values())

    wanted = {f"model_editor.tools.{c}" for c in models.DENIED_BUILTIN_TOOLS} | {
        f"model_editor.capabilities.{c}" for c in models.DENIED_CAPABILITIES
    }
    wanted |= {"model_editor.defaults.image_generation", "model_editor.defaults.video_generation"}
    missing = {w for w in wanted if w in upstream and shipped.get(w) is not False}
    assert not missing, sorted(missing)


# Namespaces served by GET/POST /api/v1/configs/<ns> (routers/configs.py, one *_CONFIG_KEYS map each). Every other
# file in content/configs/ needs an entry in CONFIG_ENDPOINTS: 0.13.5 removed /api/v1/evaluations/config, and a file
# left behind then failed every sync with a 404.
GENERIC_CONFIG_NAMESPACES = frozenset({"models", "subagents"})


def test_every_shipped_config_file_has_an_endpoint():
    names = {f.stem.replace("-", "_") for f in (CONTENT / "configs").glob("*.json")}

    unknown = names - set(seed.CONFIG_ENDPOINTS) - GENERIC_CONFIG_NAMESPACES

    assert not unknown, f"content/configs/ files without an endpoint: {sorted(unknown)}"


def test_the_removed_evaluations_endpoint_is_no_longer_known():
    assert "evaluations" not in seed.CONFIG_ENDPOINTS
    assert not (CONTENT / "configs" / "evaluations.json").exists()


@pytest.mark.parametrize(
    "path", sorted([*CONTENT.glob("functions/*.py"), *CONTENT.glob("tools/*.py")]), ids=lambda p: p.name
)
def test_declared_valves_are_fields_of_the_plugin(path):
    # Valves(**body) ignores unknown keys, so a misspelled valve would never take effect.
    source = path.read_text()
    declared = json.loads(re.search(r"^valves:\s*(.+)$", source, re.M).group(1)) if "\nvalves:" in source else {}
    for key in declared:
        assert re.search(rf"^\s+{key}\s*:", source, re.M), f"{path.name}: valve {key} is not a Valves field"
