"""Tests for kdkp_seeder/janitor/users.py."""

import pytest
from kdkp_seeder.janitor import users

from tests.seeder.conftest import http_error


@pytest.mark.parametrize(
    ("grants", "expected"),
    [
        ([], "not shared"),
        ([("user", "*", "read")], "public read"),
        ([("group", "g1", "read"), ("group", "g2", "write"), ("user", "u1", "read")], "2 group(s) (write), 1 user(s)"),
        ([("user", "*", "read"), ("group", "g1", "read")], "public read, 1 group(s)"),
    ],
)
def test_summarize_grants(grants, expected):
    assert users.summarize_grants(grants) == expected


@pytest.mark.parametrize("value", [1776643200, 1776643200_000, 1776643200_000_000_000])
def test_epoch_date_accepts_seconds_millis_and_nanos(value):
    assert users._epoch_date(value) == "2026-04-20"


@pytest.mark.parametrize("code", [401, 403])
def test_deleting_a_skill_falls_back_to_sql_when_the_api_refuses_the_admin(monkeypatch, code):
    # Actual SQL behavior is verified against real Postgres in test_0130_tables_pg.py.
    called = []
    monkeypatch.setattr(users, "call", lambda *_a, **_k: (_ for _ in ()).throw(http_error(code)))
    monkeypatch.setattr(users, "_delete_skill_sql", lambda conn, sid, owner=None: called.append((conn, sid, owner)))

    assert users._delete_resource("conn", "skill", "DELETE", "/api/v1/skills/id/{id}/delete", "s1") == 0
    assert called == [("conn", "s1", "")]


def test_other_resources_are_not_deleted_by_sql_when_the_api_refuses(monkeypatch):
    monkeypatch.setattr(users, "call", lambda *_a, **_k: (_ for _ in ()).throw(http_error(401)))
    monkeypatch.setattr(users, "_delete_skill_sql", lambda *a, **k: pytest.fail("SQL fallback is only for skills"))

    assert users._delete_resource("conn", "tool", "DELETE", "/api/v1/tools/id/{id}/delete", "t1") == 1
