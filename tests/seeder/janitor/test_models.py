"""Tests for kdkp_seeder/janitor/models.py."""

import io
import json
from pathlib import Path

import pytest
from kdkp_seeder.janitor import config, models


def test_enforce_policy_denies_missing_keys_explicitly():
    # Open WebUI treats a missing key as enabled, so an empty meta violates the policy.
    meta, changes = models.enforce_policy({})

    assert meta["capabilities"] == dict.fromkeys(models.DENIED_CAPABILITIES, False)
    assert meta["builtinTools"] == dict.fromkeys(models.DENIED_BUILTIN_TOOLS, False)
    assert "capabilities.image_generation=false" in changes
    assert "builtinTools.web_search=false" in changes
    assert "builtinTools.notes=false" in changes


def test_enforce_policy_keeps_allowed_settings_as_the_user_chose_them():
    meta, _ = models.enforce_policy({"capabilities": {"vision": False, "citations": True}})

    assert meta["capabilities"]["vision"] is False
    assert meta["capabilities"]["citations"] is True
    assert "code_interpreter" not in meta["capabilities"]


def test_enforce_policy_disables_unknown_enabled_keys():
    meta, changes = models.enforce_policy({"builtinTools": {"future_tool": True}})

    assert meta["builtinTools"]["future_tool"] is False
    assert "builtinTools.future_tool=false" in changes


def test_enforce_policy_keeps_allowed_default_features():
    own = {"defaultFeatureIds": ["web_search", "code_interpreter"]}

    meta, changes = models.enforce_policy(own)

    assert meta["defaultFeatureIds"] == ["web_search", "code_interpreter"]
    assert not any("defaultFeatureIds" in c for c in changes)


def test_enforce_policy_drops_denied_default_features():
    meta, changes = models.enforce_policy({"defaultFeatureIds": ["image_generation", "code_interpreter"]})

    assert meta["defaultFeatureIds"] == ["code_interpreter"]
    assert "defaultFeatureIds=['image_generation', 'code_interpreter'] -> ['code_interpreter']" in changes


def test_enforce_policy_drops_the_key_when_no_default_feature_is_left():
    meta, _ = models.enforce_policy({"defaultFeatureIds": ["image_generation"]})

    assert "defaultFeatureIds" not in meta


def test_web_search_capability_stays_for_the_rewrite_tool_but_builtin_search_is_off():
    meta, changes = models.enforce_policy({"capabilities": {"web_search": True}, "builtinTools": {"web_search": True}})

    assert meta["capabilities"]["web_search"] is True
    assert meta["builtinTools"]["web_search"] is False
    assert "builtinTools.web_search=false" in changes


def test_code_interpreter_and_skills_are_left_on():
    on = {"code_interpreter": True, "skills": True}

    meta, changes = models.enforce_policy({"capabilities": {"code_interpreter": True}, "builtinTools": on})

    assert meta["capabilities"]["code_interpreter"] is True
    assert all(meta["builtinTools"][k] is True for k in on)
    assert not any(k in c for c in changes for k in ("code_interpreter", "skills"))


def test_chats_visualizations_and_video_generation_are_denied_for_user_models():
    # 0.13.4 (decision 2026-11-20): `chats` now includes search_users (name and email of every user),
    # `visualizations` renders model-written HTML, `video_generation` is a new capability and category.
    meta, changes = models.enforce_policy({
        "capabilities": {"video_generation": True},
        "builtinTools": {"chats": True, "visualizations": True, "video_generation": True},
    })

    assert meta["capabilities"]["video_generation"] is False
    assert all(meta["builtinTools"][k] is False for k in ("chats", "visualizations", "video_generation"))
    for expected in (
        "capabilities.video_generation=false",
        "builtinTools.chats=false",
        "builtinTools.visualizations=false",
        "builtinTools.video_generation=false",
    ):
        assert expected in changes


def test_users_category_is_denied_and_search_users_left_chats_in_0135():
    # 0.13.5 moved search_users out of `chats` into the category `users` (utils/tools.py
    # `is_builtin_tool_enabled('users')`); decision 2026-12-04: denied. send_message is under `subagents`.
    meta, changes = models.enforce_policy({"builtinTools": {"users": True, "subagents": True}})

    assert meta["builtinTools"]["users"] is False
    assert meta["builtinTools"]["subagents"] is True
    assert "builtinTools.users=false" in changes
    assert models.BUILTIN_TOOL_CATEGORIES["users"] == ("search_users",)
    assert "search_users" not in models.BUILTIN_TOOL_CATEGORIES["chats"]
    assert "send_message" in models.BUILTIN_TOOL_CATEGORIES["subagents"]


def test_enforce_policy_compliant_model_is_unchanged():
    compliant = {
        "capabilities": dict.fromkeys(models.DENIED_CAPABILITIES, False) | {"vision": True},
        "builtinTools": dict.fromkeys(models.DENIED_BUILTIN_TOOLS, False),
        "defaultFeatureIds": [],
        "description": "x",
    }

    meta, changes = models.enforce_policy(compliant)

    assert changes == []
    assert meta == compliant


def test_enforce_policy_does_not_mutate_input():
    original = {"capabilities": {"web_search": True}, "defaultFeatureIds": ["web_search"]}
    snapshot = json.loads(json.dumps(original))

    models.enforce_policy(original)

    assert original == snapshot


def test_allowed_and_denied_lists_do_not_overlap():
    assert not models.ALLOWED_CAPABILITIES & models.DENIED_CAPABILITIES
    assert not models.ALLOWED_BUILTIN_TOOLS & models.DENIED_BUILTIN_TOOLS


DATA = Path(__file__).parents[2] / "data"


# Tools Open WebUI adds outside tools/builtin.py's function list: re-exported
# (knowledge_fs.kb_exec), built inline (play_animation) or dispatch-only (call_tool).
NOT_IN_BUILTIN_PY = {"kb_exec", "play_animation", "call_tool"}


def _upstream_builtin_tools() -> set[str]:
    return {line.strip() for line in (DATA / "builtin_tools.txt").read_text().splitlines() if line.strip()}


def _named_by_policy() -> set[str]:
    return {t for tools in models.BUILTIN_TOOL_CATEGORIES.values() for t in tools} | set(
        models.BUILTIN_TOOLS_OUTSIDE_MODEL_POLICY
    )


def test_every_upstream_builtin_tool_is_named_by_the_policy():
    # tests/data/builtin_tools.txt is the recon's builtin-tools-<TO>.txt. After an Open WebUI
    # upgrade, replace it: a tool that is not in BUILTIN_TOOL_CATEGORIES (or explicitly outside
    # the model policy) fails here, and its category has to be allowed or denied on purpose.
    missing = _upstream_builtin_tools() - _named_by_policy()

    assert not missing, f"builtin tools the janitor policy does not name: {sorted(missing)}"


def test_policy_names_no_tool_that_does_not_exist_upstream():
    stale = _named_by_policy() - _upstream_builtin_tools() - NOT_IN_BUILTIN_PY

    assert not stale, f"tools in the policy that the pinned upstream list lacks: {sorted(stale)}"


def test_every_builtin_category_is_allowed_or_denied():
    categories = set(models.BUILTIN_TOOL_CATEGORIES)

    assert categories == models.ALLOWED_BUILTIN_TOOLS | models.DENIED_BUILTIN_TOOLS


def test_tools_outside_the_model_policy_say_why():
    for name, verdict in models.BUILTIN_TOOLS_OUTSIDE_MODEL_POLICY.items():
        assert verdict.startswith(("allowed", "forbidden")), name


def test_denied_default_features_inherited_from_instance_defaults_are_written_narrowed():
    # utils/models.py gives a model without the key the DEFAULT_MODEL_METADATA value; only a
    # stored list overrides it (0.12.3), so dropping the key would leave the features on.
    meta, changes = models.enforce_policy({}, ["image_generation", "web_search"])

    assert meta["defaultFeatureIds"] == ["web_search"]
    assert any(c.startswith("defaultFeatureIds=['web_search'] (instance default") for c in changes)


def test_allowed_inherited_default_features_leave_the_model_alone():
    meta, changes = models.enforce_policy({}, ["web_search", "code_interpreter"])

    assert "defaultFeatureIds" not in meta
    assert not any("defaultFeatureIds" in c for c in changes)


def test_a_denied_own_default_feature_becomes_an_empty_list_when_defaults_exist():
    meta, _ = models.enforce_policy({"defaultFeatureIds": ["image_generation"]}, ["image_generation"])

    assert meta["defaultFeatureIds"] == []


def test_stored_empty_default_features_are_compliant_even_with_instance_defaults():
    compliant, _ = models.enforce_policy({}, ["image_generation"])

    meta, changes = models.enforce_policy(compliant, ["image_generation"])

    assert changes == []
    assert meta == compliant


def test_without_instance_defaults_a_missing_default_features_key_is_compliant():
    _, changes = models.enforce_policy({"capabilities": dict.fromkeys(models.DENIED_CAPABILITIES, False)})

    assert not any("defaultFeatureIds" in c for c in changes)


class _Calls:
    """Stand-in for seed.call / get_json used by models.enforce_models."""

    def __init__(self, models, default_metadata=None):
        self.models, self.default_metadata, self.posted = models, default_metadata, []

    def get_json(self, path, absent_codes=(404,)):
        if path == "/api/v1/models/all":
            return self.models
        if path == "/api/v1/configs/models":
            return {"DEFAULT_MODEL_METADATA": self.default_metadata}
        raise AssertionError(path)

    def call(self, method, path, body=None):
        self.posted.append((method, path, body))
        return io.BytesIO(b"{}")


def _user_model(**meta):
    return {
        "id": "u-model",
        "name": "Mine",
        "base_model_id": "base",
        "meta": meta,
        "params": {},
        "is_active": True,
        "user_id": "x",
        "version_id": "v1",
    }


@pytest.fixture
def enforce_calls(monkeypatch):
    def wire(rows, default_metadata=None, *, dry_run=False):
        fake = _Calls(rows, default_metadata)
        monkeypatch.setattr(config, "DRY_RUN", dry_run)
        monkeypatch.setattr(models, "get_json", fake.get_json)
        monkeypatch.setattr(models, "call", fake.call)
        return fake

    return wire


def test_enforce_models_labels_the_history_entry_and_leaves_sharing_alone(enforce_calls):
    fake = enforce_calls([_user_model(builtinTools={"notes": True})])

    assert models.enforce_models() == 0

    ((method, path, body),) = fake.posted
    assert (method, path) == ("POST", "/api/v1/models/model/update")
    assert body["commit_message"].startswith("janitor: model policy (")
    assert "builtinTools.notes=false" in body["commit_message"]
    assert "access_grants" not in body  # an absent field leaves the grants untouched
    assert body["meta"]["builtinTools"]["notes"] is False


def test_enforce_models_reads_the_instance_default_features(enforce_calls):
    fake = enforce_calls(
        [_user_model()], default_metadata={"defaultFeatureIds": ["image_generation", "code_interpreter"]}
    )

    models.enforce_models()

    assert fake.posted[0][2]["meta"]["defaultFeatureIds"] == ["code_interpreter"]


def test_enforce_models_dry_run_changes_nothing(enforce_calls):
    fake = enforce_calls([_user_model()], dry_run=True)

    assert models.enforce_models() == 0
    assert fake.posted == []


def test_enforce_models_logs_id_and_owner_not_the_model_name(enforce_calls, capsys):
    enforce_calls([_user_model(builtinTools={"notes": True})], dry_run=True)

    models.enforce_models()

    out = capsys.readouterr().out
    assert out.startswith("model u-model owner x: ") and "builtinTools.notes=false" in out
    assert "Mine" not in out


def test_enforce_models_skips_base_and_seeded_models(enforce_calls, monkeypatch):
    rows = [
        {"id": "provider/base", "name": "B", "base_model_id": None, "meta": {}, "params": {}},
        {"id": "bebbi-bot", "name": "Bebbi", "base_model_id": "x", "meta": {}, "params": {}},
    ]
    fake = enforce_calls(rows)
    monkeypatch.setattr(models, "seeded_model_ids", lambda: {"bebbi-bot"})

    models.enforce_models()

    assert fake.posted == []


def test_builtin_tools_inherited_from_instance_defaults_keep_their_false_for_allowed_categories():
    # utils/models.py inherits builtinTools as a whole and only for a model without the key. A dict
    # of just our denials would turn the defaults' `memory: false` back on.
    defaults = {"memory": False, "time": True, "notes": True}

    meta, _ = models.enforce_policy({}, None, defaults)

    assert meta["builtinTools"]["memory"] is False
    assert meta["builtinTools"]["time"] is True
    assert meta["builtinTools"]["notes"] is False  # denied by policy, whatever the default says


def test_a_model_with_its_own_builtin_tools_does_not_take_the_defaults():
    meta, _ = models.enforce_policy({"builtinTools": {"time": False}}, None, {"memory": False})

    assert "memory" not in meta["builtinTools"]


def test_enforce_models_passes_the_instance_builtin_tools_defaults(enforce_calls):
    fake = enforce_calls([_user_model()], default_metadata={"builtinTools": {"memory": False}})

    models.enforce_models()

    assert fake.posted[0][2]["meta"]["builtinTools"]["memory"] is False
