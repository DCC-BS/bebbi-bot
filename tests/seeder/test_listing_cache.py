"""Tests for the per-run list cache of kdkp_seeder/seeding.py (find_prompt, find_skill_by_name)."""

from unittest import mock

from kdkp_seeder import seeding as seed


def test_a_run_lists_prompts_once_and_again_after_a_write(monkeypatch):
    gets = []

    def fake_get_json(path, absent=(404,)):
        gets.append(path)
        return [{"id": "p1", "command": "/a"}, {"id": "p2", "command": "/b"}]

    monkeypatch.setattr(seed, "get_json", fake_get_json)
    monkeypatch.setattr(seed, "call", lambda m, p, b=None: mock.MagicMock())
    monkeypatch.setattr(seed, "_listings", {})

    assert seed.find_prompt("/a")["id"] == "p1"
    assert seed.find_prompt("/b")["id"] == "p2"
    assert seed.find_prompt("/c") is None
    assert gets == ["/api/v1/prompts/"]

    seed.create({"api": "prompts", "activate": False}, "/c", {"command": "/c"})
    seed.find_prompt("/c")
    assert gets == ["/api/v1/prompts/", "/api/v1/prompts/"]


def test_outside_a_run_every_lookup_lists_afresh(monkeypatch):
    gets = []
    monkeypatch.setattr(seed, "get_json", lambda path, absent=(404,): gets.append(path) or [])

    seed.find_prompt("/a")
    seed.find_skill_by_name("x")
    seed.find_prompt("/a")

    assert gets == ["/api/v1/prompts/", "/api/v1/skills/", "/api/v1/prompts/"]
    assert seed._listings is None
