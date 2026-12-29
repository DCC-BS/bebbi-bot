"""Unit tests for the Open WebUI seeder (seeder/kdkp_seeder/seeding.py). Pure logic, no network."""

import os
import urllib.error
import urllib.parse
from unittest import mock

import pytest
from kdkp_seeder import seeding as seed

from tests.seeder.conftest import http_error

RES_BY_NAME = {r["name"]: r for r in seed.RESOURCES}


# --- Frontmatter parsing, IDs, and payload building ---------------------------------------------


def test_parse_frontmatter():
    py_src = '"""\ntitle: My Filter\ndescription: does x\n"""\nclass Filter: pass\n'
    fields, content = seed.parse(py_src, "python")
    assert fields == {"title": "My Filter", "description": "does x"}
    assert content == py_src  # python plugins keep the full source including docstring

    md_src = "---\nname: Summarize\ncommand: /summarize\n---\nBody text\n"
    fields, content = seed.parse(md_src, "markdown")
    assert fields == {"name": "Summarize", "command": "/summarize"}
    assert content == "Body text\n"

    assert seed.parse("just body\n", "markdown") == ({}, "just body\n")


@pytest.mark.parametrize(
    ("raw", "sep", "expected"),
    [
        ("My Tool-2", "-", "my-tool-2"),
        ("foo bar", "-", "foo-bar"),
        ("2fa-skill", "-", "2fa-skill"),
        ("My Tool-2", "_", "my_tool_2"),
        ("generate_docx_tool", "_", "generate_docx_tool"),
        ("2fa_filter", "_", "_2fa_filter"),
        ("99 bottles", "_", "_99_bottles"),
    ],
)
def test_sid_sanitises_and_keeps_python_identifiers(raw, sep, expected):
    out = seed.sid(raw, sep)
    assert out == expected
    if sep == "_":
        assert out.isidentifier()


def test_build_payloads_and_sharing():
    rid, payload = seed.build("functions", "my fancy-fn", {"title": "My Fn", "description": "d"}, "code")
    assert (rid, payload["id"], payload["name"]) == ("my_fancy_fn", "my_fancy_fn", "My Fn")
    assert payload["meta"] == {"description": "d", "manifest": {}}
    assert "access_grants" not in payload  # functions are global plugins without access_grants

    rid, payload = seed.build("tools", "my fancy-tool", {}, "code")
    assert rid == "my_fancy_tool" and rid.isidentifier() and payload["name"] == "my fancy-tool"
    assert payload["access_grants"] == [seed.PUBLIC_READ_GRANT]

    rid, payload = seed.build("skills", "dokumente_erstellen", {"description": "d"}, "body")
    assert (rid, payload["id"], payload["description"], payload["meta"]) == (
        "dokumente-erstellen",
        "dokumente-erstellen",
        "d",
        {},
    )
    assert payload["access_grants"] == [seed.PUBLIC_READ_GRANT]

    rid, payload = seed.build("prompts", "foo bar", {}, "body")
    assert (rid, payload["command"]) == ("/foo-bar", "/foo-bar")
    assert payload["access_grants"] == [seed.PUBLIC_READ_GRANT]
    assert seed.build("prompts", "x", {"command": "/sum"}, "body")[0] == "/sum"


@pytest.mark.parametrize("value", ["false", "no", "0", " False "])
def test_shared_false_leaves_resource_without_grants(value):
    _, payload = seed.build("skills", "s", {"shared": value}, "body")
    assert payload["access_grants"] == []
    assert not seed.grants_missing({"access_grants": []}, payload)


# --- Diff detection and merging for frontmatter resources ---------------------------------------


@pytest.mark.parametrize(
    ("existing", "payload", "expected"),
    [
        (
            {"content": "body", "name": "X", "is_active": False, "is_global": True},
            {"content": "body", "name": "X"},
            False,
        ),
        ({"content": "old", "name": "X"}, {"content": "new", "name": "X"}, True),
        ({"content": "body", "name": "X"}, {"content": "body", "name": "Y"}, True),
        (
            {"content": "b", "name": "X", "description": "old"},
            {"content": "b", "name": "X", "description": "new"},
            True,
        ),
        (
            {"content": "b", "name": "X", "meta": {"description": "old"}},
            {"content": "b", "name": "X", "meta": {"description": "new"}},
            True,
        ),
        # Lost public grant is repaired via the access endpoint, not a content save.
        (
            {"content": "b", "name": "X", "access_grants": []},
            {"content": "b", "name": "X", "access_grants": [seed.PUBLIC_READ_GRANT]},
            False,
        ),
    ],
)
def test_needs_update(existing, payload, expected):
    assert seed.needs_update(existing, payload) is expected


@pytest.mark.parametrize(
    ("live_grants", "missing"),
    [
        ([], True),
        ([{"id": "x", "resource_id": "t", **seed.PUBLIC_READ_GRANT}], False),
        ([seed.PUBLIC_READ_GRANT, {"principal_type": "group", "principal_id": "g1", "permission": "write"}], False),
        (None, False),  # omitted by a list endpoint: don't force a write every run
    ],
)
def test_grants_missing(live_grants, missing):
    existing = {"content": "b", "name": "X"}
    if live_grants is not None:
        existing["access_grants"] = live_grants
    payload = {"content": "b", "name": "X", "access_grants": [seed.PUBLIC_READ_GRANT]}
    assert seed.grants_missing(existing, payload) is missing


def test_merge_source_preserves_settings_and_omits_grants():
    existing = {
        "id": "x",
        "content": "old",
        "name": "Old",
        "is_active": False,
        "is_global": True,
        "meta": {"description": "old", "manifest": {"v": 1}},
        "access_control": {"read": ["g1"]},
        "access_grants": [{"principal_type": "group", "principal_id": "g1", "permission": "write", "id": "a"}],
    }
    merged = seed.merge_source(
        existing,
        {"content": "new", "name": "New", "meta": {"description": "new"}, "access_grants": [seed.PUBLIC_READ_GRANT]},
    )
    assert merged["content"] == "new" and merged["name"] == "New"
    assert merged["is_active"] is False and merged["is_global"] is True
    assert merged["access_control"] == {"read": ["g1"]}
    assert merged["meta"] == {"description": "new", "manifest": {"v": 1}}
    assert "access_grants" not in merged  # updates go through the access endpoint instead
    assert existing["content"] == "old" and existing["meta"]["description"] == "old"  # input untouched

    assert seed.merge_source({"description": "old"}, {"content": "c", "description": "new"})["description"] == "new"


def test_ensure_public_grants():
    assert seed.ensure_public(None) == [seed.PUBLIC_READ_GRANT]
    assert seed.ensure_public([]) == [seed.PUBLIC_READ_GRANT]
    assert seed.ensure_public([seed.PUBLIC_READ_GRANT]) == [seed.PUBLIC_READ_GRANT]

    extra = {"principal_type": "group", "principal_id": "g1", "permission": "write"}
    grants = [extra]
    out = seed.ensure_public(grants)
    assert extra in out and seed.PUBLIC_READ_GRANT in out and len(grants) == 1

    server_grant = {"id": "x", "resource_type": "tool", "resource_id": "t", "created_at": 9, **seed.PUBLIC_READ_GRANT}
    assert seed.ensure_public([server_grant]) == [seed.PUBLIC_READ_GRANT]


# --- Models -------------------------------------------------------------------------------------


def test_model_payload_strips_server_fields_sets_defaults_and_cleans_grants():
    extra = {"principal_type": "group", "principal_id": "g1", "permission": "write"}
    cfg = {
        "id": "web-suche",
        "name": "Web Suche",
        "base_model_id": "g",
        "params": {"a": 1},
        "meta": {"builtinTools": {"time": True, "notifications": True}, "hidden": True},
        "is_active": True,
        "access_grants": [{"id": "x", "resource_type": "model", "created_at": 9, **extra}],
        "user_id": "u",
        "user": {"id": "u"},
        "write_access": True,
        "created_at": 1,
        "updated_at": 2,
    }
    p = seed.model_payload(cfg)
    assert set(p) == {"id", "name", "base_model_id", "params", "meta", "is_active", "access_grants"}
    assert p["meta"] == {"builtinTools": {"time": True, "notifications": False}, "hidden": True}
    assert cfg["meta"]["builtinTools"]["notifications"] is True  # input untouched
    assert extra in p["access_grants"] and seed.PUBLIC_READ_GRANT in p["access_grants"]

    minimal = seed.model_payload({"id": "m", "name": "M"})
    assert minimal["meta"] == {"builtinTools": {"notifications": False}}
    assert minimal["params"] == {} and minimal["is_active"] is True
    assert minimal["access_grants"] == [seed.PUBLIC_READ_GRANT]

    for bad in ({"name": "M"}, {"id": "m"}):
        with pytest.raises(ValueError):
            seed.model_payload(bad)


def _model(**kw):
    return {"id": "m", "name": "M", "base_model_id": "g", "meta": {}, "params": {}, "is_active": True} | kw


@pytest.mark.parametrize(
    ("live", "want", "changed"),
    [
        (_model(), _model(), False),
        (_model(name="Old"), _model(name="New"), True),
        (_model(meta={"a": 1, "b": 2}), _model(meta={"b": 2, "a": 1}), False),
        (_model(params={"x": 1}), _model(params={"x": 2}), True),
        # Nulls added by Open WebUI outside capabilities/builtinTools are not changes.
        (_model(meta={"a": 1, "background_image_url": None, "knowledge": None}), _model(meta={"a": 1}), False),
        (_model(params={"x": {"y": 1, "z": None}}), _model(params={"x": {"y": 1}}), False),
        (_model(meta={"a": 1, "knowledge": None}), _model(meta={"a": 2}), True),
        (_model(meta={}), _model(meta={"a": 1}), True),
        # Inside capabilities/builtinTools, null means off while missing means on.
        (
            _model(meta={"builtinTools": {"time": True, "notes": None}}),
            _model(meta={"builtinTools": {"time": True}}),
            True,
        ),
        (_model(meta={"capabilities": {"vision": None}}), _model(meta={"capabilities": {}}), True),
        (
            _model(meta={"builtinTools": {"time": True}, "knowledge": None}),
            _model(meta={"builtinTools": {"time": True}}),
            False,
        ),
        # Access grants: compared when present on live, ignored when absent from list responses.
        (
            _model(access_grants=[seed.PUBLIC_READ_GRANT]),
            _model(
                access_grants=[
                    seed.PUBLIC_READ_GRANT,
                    {"principal_type": "user", "principal_id": "*", "permission": "write"},
                ]
            ),
            True,
        ),
        (_model(), _model(access_grants=[seed.PUBLIC_READ_GRANT]), False),
    ],
)
def test_model_needs_update(live, want, changed):
    assert seed.model_needs_update(live, want) is changed


# --- Tool servers, configs, deep merge ----------------------------------------------------------


def _server(sid="example", **kw):
    return {
        "url": "https://mcp.example.ch",
        "type": "mcp",
        "path": "",
        "auth_type": "none",
        "key": "",
        "config": {"enable": True},
        "info": {"id": sid, "name": "Example"},
    } | kw


def test_tool_server_payload_defaults_and_validation():
    raw = {"url": "https://mcp.example.ch", "type": "mcp", "info": {"id": "example", "name": "Example"}}
    p = seed.tool_server_payload(raw)
    assert (p["path"], p["auth_type"], p["key"], p["config"]["enable"]) == ("", "none", "", True)
    assert "access_grants" not in p["config"]  # admin-only by default
    assert "path" not in raw  # input untouched

    custom = seed.tool_server_payload(
        raw
        | {
            "path": "openapi.json",
            "auth_type": "bearer",
            "config": {"enable": False, "access_grants": [seed.PUBLIC_READ_GRANT]},
        }
    )
    assert custom["path"] == "openapi.json" and custom["config"]["enable"] is False
    assert custom["config"]["access_grants"] == [seed.PUBLIC_READ_GRANT]

    for bad in ({"info": {"id": "x"}}, {"url": "https://x"}):
        with pytest.raises(ValueError):
            seed.tool_server_payload(bad)


def test_tool_server_secrets_come_from_the_environment(monkeypatch):
    raw = {
        "url": "https://mcp.example.ch",
        "type": "mcp",
        "key": "${EXAMPLE_KEY}",
        "headers": {"x-access-key": "${EXAMPLE_HEADER}", "X-Client": "bebbi-bot"},
        "requires_env": ["EXAMPLE_HEADER"],
        "info": {"id": "example"},
    }
    monkeypatch.setenv("EXAMPLE_KEY", "k")
    monkeypatch.setenv("EXAMPLE_HEADER", "secret")
    p = seed.tool_server_payload(raw)
    assert (p["key"], p["headers"]) == ("k", {"x-access-key": "secret", "X-Client": "bebbi-bot"})
    assert "requires_env" not in p  # not sent to Open WebUI
    assert raw["headers"]["x-access-key"] == "${EXAMPLE_HEADER}"  # input untouched

    monkeypatch.delenv("EXAMPLE_KEY")
    monkeypatch.delenv("EXAMPLE_HEADER")
    p = seed.tool_server_payload(raw)
    assert (p["key"], p["headers"]) == ("", {"X-Client": "bebbi-bot"})


def test_tool_server_url_comes_from_the_environment(monkeypatch):
    raw = {"url": "${EXAMPLE_URL}", "type": "mcp", "requires_env": ["EXAMPLE_URL"], "info": {"id": "example"}}
    monkeypatch.setenv("EXAMPLE_URL", "https://app.example.ch/api/integration/mcp")
    assert seed.tool_server_payload(raw)["url"] == "https://app.example.ch/api/integration/mcp"
    assert raw["url"] == "${EXAMPLE_URL}"  # input untouched

    monkeypatch.delenv("EXAMPLE_URL")
    with pytest.raises(ValueError, match="example"):
        seed.tool_server_payload(raw)  # requires_env normally skips the server before this


def test_merge_tool_servers():
    srv = _server()
    assert seed.merge_tool_servers([], [srv]) == ([srv], True)
    assert seed.merge_tool_servers([dict(srv)], [srv]) == ([srv], False)

    live = [
        _server("other", url="https://a"),
        _server(info={"id": "example", "name": "Example", "oauth_client_info": {"client_id": "c"}}),
    ]
    want = _server(url="https://new.example.ch", config={"enable": True, "access_grants": [seed.PUBLIC_READ_GRANT]})
    out, changed = seed.merge_tool_servers(live, [want])
    assert changed is True and len(out) == 2
    assert out[0]["url"] == "https://a"  # admin-added server kept
    assert out[1]["url"] == "https://new.example.ch"
    assert out[1]["info"]["oauth_client_info"] == {"client_id": "c"}  # server-added fields kept
    assert out[1]["config"]["access_grants"] == [seed.PUBLIC_READ_GRANT]
    assert live[1]["url"] == "https://mcp.example.ch"  # input untouched


@pytest.mark.parametrize(
    ("stem", "expected"),
    [("code-execution", "code_execution"), ("code_execution", "code_execution"), ("Tool Servers", "tool_servers")],
)
def test_config_namespace(stem, expected):
    assert seed.config_namespace(stem) == expected


def test_config_paths_override_and_default():
    assert seed.config_paths("code_execution") == ("/api/v1/configs/code_execution", "/api/v1/configs/code_execution")
    assert seed.config_paths("tasks") == ("/api/v1/tasks/config", "/api/v1/tasks/config/update")


def test_deep_merge():
    live = {"a": {"x": 1, "y": 2}, "lst": [1, 2], "keep": True}
    merged = seed.deep_merge(live, {"a": {"y": 3}, "lst": [3]})
    assert merged == {"a": {"x": 1, "y": 3}, "lst": [3], "keep": True}
    assert live["a"]["y"] == 2  # input untouched
    assert seed._canon(seed.deep_merge(live, {"keep": True})) == seed._canon(live)


# --- Valves, global toggle, requires_env --------------------------------------------------------


def test_declared_valves_and_env_placeholders(monkeypatch):
    assert seed.declared_valves({}) is None
    assert seed.declared_valves({"valves": "   "}) is None

    fields, _ = seed.parse('"""\nvalves: {"context_sizes": {"a/b": 1, "c/d": 2}}\n"""\ncode\n', "python")
    assert seed.declared_valves(fields) == {"context_sizes": {"a/b": 1, "c/d": 2}}

    for bad in ("{not json", "[1, 2]"):
        with pytest.raises(ValueError):
            seed.declared_valves({"valves": bad})

    tpl = {
        "valves": '{"URL": "http://svc", "TOKEN": "${DR_SERVICE_TOKEN}", "A": "x${DR_SERVICE_TOKEN}", "B": "$DR_SERVICE_TOKEN"}'
    }
    monkeypatch.setenv("DR_SERVICE_TOKEN", "tok")
    assert seed.declared_valves(tpl) == {
        "URL": "http://svc",
        "TOKEN": "tok",
        "A": "x${DR_SERVICE_TOKEN}",
        "B": "$DR_SERVICE_TOKEN",
    }

    for val in (None, ""):
        if val is None:
            monkeypatch.delenv("DR_SERVICE_TOKEN", raising=False)
        else:
            monkeypatch.setenv("DR_SERVICE_TOKEN", val)
        assert seed.declared_valves(tpl) == {"URL": "http://svc", "A": "x${DR_SERVICE_TOKEN}", "B": "$DR_SERVICE_TOKEN"}


@pytest.mark.parametrize(
    ("live", "declared", "expected_body"),
    [
        (
            {"context_sizes": {"a": 1}, "priority": 0},
            {"context_sizes": {"a": 2}},
            {"context_sizes": {"a": 2}, "priority": 0},
        ),
        ({"context_sizes": {"a": 1}}, {"context_sizes": {"a": 1}}, None),
        ({"context_sizes": {"a": 1}}, None, None),
        (None, {"context_sizes": {"a": 1}}, {"context_sizes": {"a": 1}}),
    ],
)
@pytest.mark.parametrize("api", ["functions", "tools"])
def test_ensure_valves(monkeypatch, api, live, declared, expected_body):
    calls = []
    monkeypatch.setattr(seed, "get_json", lambda *a, **k: live)
    monkeypatch.setattr(seed, "call", lambda m, path, b=None: calls.append((m, path, b)))
    seed.ensure_valves({"api": api}, "fn", declared)
    if expected_body is None:
        assert calls == []
    else:
        assert calls == [("POST", f"/api/v1/{api}/id/fn/valves/update", expected_body)]


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"global": "true"}, True),
        ({"global": "  TRUE "}, True),
        ({"global": "yes"}, True),
        ({"global": "1"}, True),
        ({"global": "false"}, False),
        ({"global": " no "}, False),
        ({"global": "0"}, False),
        ({}, None),
        ({"global": ""}, None),
        ({"global": "maybe"}, None),
    ],
)
def test_declared_global(fields, expected):
    assert seed.declared_global(fields) is expected


@pytest.mark.parametrize(
    ("live_global", "want", "flips"),
    [(False, True, True), (True, True, False), (True, False, True), (False, False, False)],
)
def test_ensure_global_toggles_only_when_needed(monkeypatch, live_global, want, flips):
    calls = []
    monkeypatch.setattr(seed, "call", lambda m, p, b=None: calls.append((m, p)))
    monkeypatch.setattr(seed, "fetch_existing", lambda *a: pytest.fail("should not fetch when existing is passed"))
    seed.ensure_global({"api": "functions"}, "fn", {"id": "fn", "is_global": live_global}, want=want)
    assert calls == ([("POST", "/api/v1/functions/id/fn/toggle/global")] if flips else [])


def test_ensure_global_fetches_when_existing_is_none(monkeypatch):
    calls = []
    monkeypatch.setattr(seed, "call", lambda m, p, b=None: calls.append((m, p)))
    monkeypatch.setattr(seed, "fetch_existing", lambda res, rid: {"id": rid, "is_global": False})
    seed.ensure_global({"api": "functions"}, "fn")
    assert calls == [("POST", "/api/v1/functions/id/fn/toggle/global")]

    calls.clear()
    monkeypatch.setattr(seed, "fetch_existing", lambda res, rid: None)
    seed.ensure_global({"api": "functions"}, "fn")
    assert calls == []


def test_requires_env_gates_plugins_and_models(tmp_path, monkeypatch):
    monkeypatch.setenv("SET_VAR", "x")
    monkeypatch.setenv("EMPTY_VAR", "")
    monkeypatch.delenv("UNSET_VAR", raising=False)
    assert seed.missing_env("SET_VAR, EMPTY_VAR,UNSET_VAR") == ["EMPTY_VAR", "UNSET_VAR"]
    assert seed.missing_env(["SET_VAR"]) == []
    assert seed.missing_env(None) == []

    fn_path = tmp_path / "gated.py"
    fn_path.write_text('"""\ntitle: Gated\nrequires_env: SECRET_TOK\n"""\nclass Pipe: pass\n')
    monkeypatch.delenv("SECRET_TOK", raising=False)
    monkeypatch.setattr(seed, "fetch_existing", lambda *a: pytest.fail("should skip when env missing"))
    seed.process(RES_BY_NAME["functions"], str(fn_path))

    cfg = {"id": "m", "name": "M", "requires_env": "SECRET_TOK"}
    monkeypatch.setattr(seed, "get_json", lambda *a, **k: pytest.fail("should skip when env missing"))
    seed.process_model(cfg)

    monkeypatch.setenv("SECRET_TOK", "t")
    calls = []
    monkeypatch.setattr(seed, "get_json", lambda *a, **k: None)
    monkeypatch.setattr(seed, "call", lambda m, p, b=None: calls.append((m, p, b)))
    seed.process_model(cfg)
    assert "requires_env" not in calls[0][2]


# --- Admin configs, slim hint, groups, skill lookup, error handling -----------------------------


def test_seed_configs_admin_excludes_mfa_and_logs_errors(seeder_env):
    live = {
        "ENABLE_MFA": False,
        "MFA_ALLOW_OAUTH_BYPASS": False,
        "MFA_ALLOW_TRUSTED_HEADER_BYPASS": False,
        "ENABLE_MESSAGE_RATING": True,
        "ENABLE_SIGNUP": False,
    }
    seeder_env.write("configs/admin.json", {"ENABLE_MESSAGE_RATING": False})
    rc, calls, _ = seeder_env.run(seed.seed_configs, live=dict(live))
    assert rc == 0
    assert calls == [("POST", "/api/v1/auths/admin/config", {"ENABLE_MESSAGE_RATING": False, "ENABLE_SIGNUP": False})]

    seeder_env.write("configs/admin.json", {"ENABLE_MESSAGE_RATING": True})
    rc, calls, _ = seeder_env.run(seed.seed_configs, live=dict(live))
    assert (rc, calls) == (0, [])

    seeder_env.write("configs/admin.json", {"ENABLE_MFA": True})
    rc, calls, out = seeder_env.run(seed.seed_configs, live=dict(live))
    assert (rc, calls) == (1, []) and "ENABLE_MFA cannot be set with an API key" in out

    seeder_env.write("configs/admin.json", {"ENABLE_MESSAGE_RATING": False})
    rc, _, out = seeder_env.run(seed.seed_configs, live=dict(live), post_error=http_error(403, '{"detail":"nope"}'))
    assert rc == 1 and "403" in out and '{"detail":"nope"}' in out


def test_slim_embedding_error_names_the_env_var(seeder_env):
    seeder_env.write("configs/embedding.json", {"RAG_EMBEDDING_CONCURRENT_REQUESTS": 2})
    body = '{"detail":"Slim requires an external embedding engine (openai, ollama, azure_openai)."}'
    rc, _, out = seeder_env.run(
        seed.seed_configs,
        live={"RAG_EMBEDDING_ENGINE": "", "RAG_EMBEDDING_CONCURRENT_REQUESTS": 0},
        post_error=http_error(400, body),
    )
    assert rc == 1 and "RAG_EMBEDDING_ENGINE" in out and "hint:" in out
    assert seed.config_error_hint('{"detail":"nope"}') == ""


def test_seed_groups_merges_creates_and_rejects_duplicates(seeder_env):
    want = {"KA": {"workspace": {"models": True}, "sharing": {"models": True}}}
    seeder_env.write("groups/permissions.json", want)

    live = [
        {
            "id": "g1",
            "name": "KA",
            "description": "d",
            "data": {"config": {"share": "members"}},
            "permissions": {"workspace": {"models": False, "tools": True}, "chat": {"share": True}},
        }
    ]
    rc, calls, _ = seeder_env.run(seed.seed_groups, live=live)
    assert rc == 0
    assert calls == [
        (
            "POST",
            "/api/v1/groups/id/g1/update",
            {
                "name": "KA",
                "description": "d",
                "permissions": {
                    "workspace": {"models": True, "tools": True},
                    "chat": {"share": True},
                    "sharing": {"models": True},
                },
            },
        )
    ]

    # Already compliant: noop.
    unchanged = [{"id": "g1", "name": "KA", "description": "d", "permissions": {**want["KA"], "x": 1}}]
    assert seeder_env.run(seed.seed_groups, live=unchanged)[:2] == (0, [])

    # Exact-case match only: "ka" does not match "KA", so "KA" is created.
    rc, calls, _ = seeder_env.run(
        seed.seed_groups, live=[{"id": "g2", "name": "ka", "description": "d", "permissions": {}}]
    )
    ((method, path, body),) = calls
    assert (rc, method, path) == (0, "POST", "/api/v1/groups/create")
    assert body["name"] == "KA" and body["permissions"] == want["KA"]

    # Duplicate names fail without writing.
    dupes = [{"id": "a", "name": "KA", "description": "d"}, {"id": "b", "name": "KA", "description": "d"}]
    assert seeder_env.run(seed.seed_groups, live=dupes)[:2] == (1, [])


def test_find_skill_by_name_fetches_detail_with_content(monkeypatch):
    listing = [{"id": "other-id", "name": "Mein Skill", "description": "d"}]
    detail = {"id": "other-id", "name": "Mein Skill", "description": "d", "content": "Text"}
    monkeypatch.setattr(
        seed,
        "get_json",
        lambda path, absent_codes=(404,): (
            listing if path == "/api/v1/skills/" else detail if path == "/api/v1/skills/id/other-id" else None
        ),
    )
    found = seed.find_skill_by_name("Mein Skill")
    assert found == detail
    assert not seed.needs_update(found, {"name": "Mein Skill", "description": "d", "content": "Text"})

    monkeypatch.setattr(seed, "get_json", lambda *a, **k: [])
    assert seed.find_skill_by_name("nope") is None


def test_seed_resources_skips_disabled_and_continues_after_errors(tmp_path, monkeypatch):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "real_tool.py").write_text("")
    (tmp_path / "tools" / "example_tool.py.disabled").write_text("")
    (tmp_path / "functions").mkdir()
    (tmp_path / "functions" / "a_bad.py").write_text("")
    (tmp_path / "functions" / "b_good.py").write_text("")

    seen = []

    def fake_process(res, path):
        name = os.path.basename(path)
        seen.append(name)
        if name == "a_bad.py":
            raise ValueError("valves frontmatter must be a JSON object")

    monkeypatch.setattr(seed, "CONTENT_ROOT", str(tmp_path))
    monkeypatch.setattr(seed, "process", fake_process)
    assert seed.seed_resources() == 1
    assert seen == ["a_bad.py", "b_good.py", "real_tool.py"]


# --- WriteDenied handling (skills & sharing endpoints) ------------------------------------------


@pytest.mark.parametrize("code", [401, 403])
def test_skill_update_denied_names_owner_and_remedy(monkeypatch, code):
    existing = {
        "id": "sk",
        "name": "N",
        "content": "old",
        "description": "d",
        "user_id": "owner-1",
        "access_grants": [],
    }
    monkeypatch.setattr(seed, "call", lambda *a, **k: (_ for _ in ()).throw(http_error(code)))
    monkeypatch.setattr(
        seed,
        "get_json",
        lambda path, absent_codes=(404,): {"name": "Olga Owner"} if path == "/api/v1/users/owner-1" else existing,
    )
    monkeypatch.setattr(seed, "fetch_existing", lambda *a: existing)
    monkeypatch.setattr(seed, "load", lambda *a: ("sk", {"name": "N", "content": "new", "description": "d"}, {}))

    with pytest.raises(seed.WriteDenied) as exc:
        seed.process(RES_BY_NAME["skills"], "skills/sk.md")
    msg = str(exc.value)
    assert "'sk'" in msg and "owner-1 (Olga Owner)" in msg and "BYPASS_ADMIN_ACCESS_CONTROL" in msg


def test_sharing_denied_explains_owner_and_propagates_500(monkeypatch):
    monkeypatch.setattr(seed, "call", lambda *a, **k: (_ for _ in ()).throw(http_error(403)))
    monkeypatch.setattr(seed, "get_json", lambda *a, **k: {"name": "Eva"})
    with pytest.raises(seed.WriteDenied, match=r"owned by user u9 \(Eva\)"):
        seed.ensure_grants(
            RES_BY_NAME["skills"],
            {"id": "s", "user_id": "u9", "access_grants": []},
            {"access_grants": [seed.PUBLIC_READ_GRANT]},
            "s",
        )

    monkeypatch.setattr(seed, "call", lambda *a, **k: (_ for _ in ()).throw(http_error(401)))
    with pytest.raises(seed.WriteDenied, match="sharing of tool 't' was refused"):
        seed.ensure_grants(
            RES_BY_NAME["tools"],
            {"id": "t", "user_id": "u9", "access_grants": []},
            {"access_grants": [seed.PUBLIC_READ_GRANT]},
            "t",
        )
    with pytest.raises(seed.WriteDenied, match="sharing of model 'm'"):
        seed._write_model_grants("m", seed.model_payload({"id": "m", "name": "M"}), {"user_id": "u9"})

    monkeypatch.setattr(seed, "call", lambda *a, **k: (_ for _ in ()).throw(http_error(500)))
    with pytest.raises(urllib.error.HTTPError):
        seed.ensure_grants(
            RES_BY_NAME["tools"], {"id": "t", "access_grants": []}, {"access_grants": [seed.PUBLIC_READ_GRANT]}, "t"
        )


# --- End-to-end sharing across Open WebUI 0.12.3 and 0.12.4 -------------------------------------


class FakeOwui:
    """In-memory Open WebUI for the sharing paths (0.12.3 vs 0.12.4 save_applies_grants)."""

    def __init__(self, save_applies_grants: bool):
        self.save_applies = save_applies_grants
        self.rows: dict[tuple[str, str], dict] = {}
        self.calls: list[str] = []
        self.sent: list[tuple[str, object]] = []

    def _grants(self, grants):
        return [dict(g, id="g", resource_id="r") for g in grants or []]

    def get_json(self, path, absent_codes=(404,)):
        if path == "/api/v1/prompts/":
            return [o for (a, _), o in self.rows.items() if a == "prompts"]
        if path.startswith("/api/v1/models/model?id="):
            return self.rows.get(("models", urllib.parse.unquote(path.split("=", 1)[1])))
        parts = path.split("/")  # /api/v1/<api>/id/<id>
        return self.rows.get((parts[3], urllib.parse.unquote(parts[5]))) if parts[4] == "id" else None

    def call(self, method, path, body=None):
        self.calls.append(path)
        self.sent.append((path, body))
        if path.endswith("/create"):
            api = path.split("/")[3]
            key = body.get("id") or body["command"]
            row = dict(body, id=key if api != "prompts" else "pid-" + key.strip("/"))
            row["access_grants"] = self._grants(body.get("access_grants"))
            self.rows[(api, row["id"])] = row
        elif path.endswith("/access/update"):
            if path.startswith("/api/v1/models"):
                key = ("models", body["id"])
            else:
                parts = path.split("/")
                key = (parts[3], urllib.parse.unquote(parts[5]))
            self.rows[key]["access_grants"] = self._grants(body["access_grants"])
        elif path.endswith("/update") or "/update?id=" in path:
            if path.startswith("/api/v1/models"):
                key = ("models", urllib.parse.unquote(path.split("=", 1)[1]))
            else:
                parts = path.split("/")
                key = (parts[3], urllib.parse.unquote(parts[5]))
            row = self.rows[key]
            grants = body.get("access_grants")
            row.update({k: v for k, v in body.items() if k != "access_grants"})
            if self.save_applies and grants is not None:
                row["access_grants"] = self._grants(grants)
        return mock.MagicMock()


def _wire_fake_owui(monkeypatch, fake: FakeOwui):
    monkeypatch.setattr(seed, "get_json", fake.get_json)
    monkeypatch.setattr(seed, "call", fake.call)
    monkeypatch.setattr(seed, "_listings", None)


@pytest.mark.parametrize("applies", [True, False], ids=["0.12.3", "0.12.4"])
def test_sharing_end_to_end_is_idempotent(tmp_path, monkeypatch, applies):
    fake = FakeOwui(applies)
    _wire_fake_owui(monkeypatch, fake)
    files = {
        "tools": tmp_path / "t.py",
        "skills": tmp_path / "s.md",
        "prompts": tmp_path / "p.md",
    }
    files["tools"].write_text('"""\ntitle: T\n"""\nclass Tools: pass\n')
    files["skills"].write_text("---\nname: S\n---\nbody\n")
    files["prompts"].write_text("---\nname: P\n---\nbody\n")

    for api, path in files.items():
        seed.process(RES_BY_NAME[api], str(path))
    for (api, _), row in fake.rows.items():
        assert api in files and seed.grant_set(row["access_grants"]) == seed.grant_set([seed.PUBLIC_READ_GRANT])

    fake.calls.clear()
    for api, path in files.items():
        seed.process(RES_BY_NAME[api], str(path))
    assert [c for c in fake.calls if "/create" in c or "update" in c] == []


def test_lost_grant_and_dropped_create_grants_are_repaired(tmp_path, monkeypatch):
    fake = FakeOwui(False)
    orig = fake.call
    fake.call = lambda m, p, b=None: orig(m, p, dict(b, access_grants=[]) if p.endswith("/create") else b)
    _wire_fake_owui(monkeypatch, fake)
    path = tmp_path / "t.py"
    path.write_text('"""\ntitle: T\n"""\nclass Tools: pass\n')

    seed.process(RES_BY_NAME["tools"], str(path))
    assert seed.grant_set(fake.rows[("tools", "t")]["access_grants"]) == seed.grant_set([seed.PUBLIC_READ_GRANT])

    # Drop public grant while keeping an extra group grant: repaired via access endpoint without content save.
    extra = {"principal_type": "group", "principal_id": "g1", "permission": "write"}
    fake.rows[("tools", "t")]["access_grants"] = fake._grants([extra])
    fake.calls.clear()
    seed.process(RES_BY_NAME["tools"], str(path))
    assert fake.calls[-1] == "/api/v1/tools/id/t/access/update"
    assert not any(c.endswith("/id/t/update") for c in fake.calls)
    assert seed.grant_set(fake.rows[("tools", "t")]["access_grants"]) == seed.grant_set([extra, seed.PUBLIC_READ_GRANT])


@pytest.mark.parametrize("applies", [True, False], ids=["0.12.3", "0.12.4"])
def test_content_update_omits_grants_and_keeps_live_grants(tmp_path, monkeypatch, applies):
    fake = FakeOwui(applies)
    _wire_fake_owui(monkeypatch, fake)
    path = tmp_path / "s.md"
    path.write_text("---\nname: S\n---\nv1\n")
    seed.process(RES_BY_NAME["skills"], str(path))
    path.write_text("---\nname: S\n---\nv2\n")
    seed.process(RES_BY_NAME["skills"], str(path))

    body = next(b for p, b in fake.sent if p.endswith("/id/s/update"))
    assert "access_grants" not in body
    assert fake.rows[("skills", "s")]["content"] == "v2\n"
    assert seed.grant_set(fake.rows[("skills", "s")]["access_grants"]) == seed.grant_set([seed.PUBLIC_READ_GRANT])


@pytest.mark.parametrize("applies", [True, False], ids=["0.12.3", "0.12.4"])
def test_model_grants_land_repair_and_stay_idempotent(monkeypatch, applies):
    cfg = {
        "id": "m",
        "name": "M",
        "base_model_id": "b",
        "access_grants": [{"principal_type": "group", "principal_id": "g1", "permission": "read"}],
    }
    fake = FakeOwui(applies)
    _wire_fake_owui(monkeypatch, fake)
    want = seed.grant_set(seed.model_payload(cfg)["access_grants"])

    seed.process_model(cfg)
    assert seed.grant_set(fake.rows[("models", "m")]["access_grants"]) == want

    fake.rows[("models", "m")]["access_grants"] = []
    fake.calls.clear()
    seed.process_model(cfg)
    assert fake.calls == ["/api/v1/models/model/access/update"]
    assert seed.grant_set(fake.rows[("models", "m")]["access_grants"]) == want

    fake.calls.clear()
    seed.process_model(dict(cfg, name="M2"))
    assert fake.calls == ["/api/v1/models/model/update?id=m"]
    assert seed.grant_set(fake.rows[("models", "m")]["access_grants"]) == want

    fake.calls.clear()
    seed.process_model(dict(cfg, name="M2"))
    assert fake.calls == []
