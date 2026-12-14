"""Tests for the opt-in removal of retired resources (content/removed.json) in kdkp_seeder/seeding.py."""

import pytest
from kdkp_seeder import seeding as seed


@pytest.fixture
def env(seeder_env):
    seeder_env.write("tools/kept_tool.py", '"""\ntitle: Kept\n"""\n')
    seeder_env.write("models/m.json", {"id": "kept-model", "name": "M"})
    return seeder_env


def test_without_removed_json_nothing_is_deleted(env):
    assert env.run(seed.remove_resources)[:2] == (0, [])


def test_listed_resources_are_deleted_when_they_exist(env):
    live = {
        "/api/v1/tools/id/old_tool": {"id": "old_tool"},
        "/api/v1/prompts/": [{"id": "p-123", "command": "/alt"}],
        "/api/v1/models/model?id=old-model": {"id": "old-model"},
    }
    env.write(
        seed.REMOVED_FILE,
        [
            {"type": "tools", "id": "old_tool"},
            {"type": "prompts", "id": "/alt"},
            {"type": "models", "id": "old-model"},
            {"type": "skills", "id": "already-gone"},
        ],
    )

    rc, calls, _ = env.run(seed.remove_resources, live=live)

    assert rc == 0
    assert calls == [
        ("DELETE", "/api/v1/tools/id/old_tool/delete", None),
        ("DELETE", "/api/v1/prompts/id/p-123/delete", None),
        ("POST", "/api/v1/models/model/delete", {"id": "old-model"}),
    ]


def test_a_resource_still_declared_is_not_deleted(env):
    live = {"/api/v1/tools/id/kept_tool": {"id": "kept_tool"}, "/api/v1/models/model?id=kept-model": {"id": "x"}}
    env.write(seed.REMOVED_FILE, [{"type": "tools", "id": "kept_tool"}, {"type": "models", "id": "kept-model"}])

    assert env.run(seed.remove_resources, live=live)[:2] == (1, [])


@pytest.mark.parametrize("doc", [{"type": "tools"}, [{"type": "configs", "id": "x"}], [{"type": "tools", "id": 3}]])
def test_a_malformed_removed_json_deletes_nothing(env, doc):
    env.write(seed.REMOVED_FILE, doc)

    assert env.run(seed.remove_resources, live={"/api/v1/tools/id/x": {"id": "x"}})[:2] == (1, [])
