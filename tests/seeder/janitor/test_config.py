"""Tests for kdkp_seeder/janitor/config.py."""

import pytest
from kdkp_seeder.janitor import config


@pytest.mark.parametrize(
    ("value", "expected"), [("false", False), ("0", False), ("true", True), ("ture", True), ("", True)]
)
def test_dry_run_switches_stay_dry_on_anything_but_an_explicit_no(monkeypatch, value, expected):
    monkeypatch.setenv("X_DRY_RUN", value)

    assert config._flag("X_DRY_RUN", "false") is expected


@pytest.mark.parametrize(
    ("janitor_url", "app_url", "expected"),
    [
        ("postgresql://janitor@db/owui", "postgresql://owui@db/owui", "postgresql://janitor@db/owui"),
        ("", "postgresql://owui@db/owui", "postgresql://owui@db/owui"),
        ("  ", "postgresql://owui@db/owui", "postgresql://owui@db/owui"),
    ],
)
def test_the_janitor_uses_its_own_database_url_if_given(monkeypatch, janitor_url, app_url, expected):
    monkeypatch.setenv("JANITOR_DATABASE_URL", janitor_url)
    monkeypatch.setenv("DATABASE_URL", app_url)

    assert config.database_url() == expected


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("1h", True),
        ("15min", True),
        ("900 s", True),
        ("1.5h", True),
        ("24d", True),
        ("900", False),  # Postgres would read milliseconds
        ("15m", False),
        ("0s", False),  # switches the limit off
        ("500us", False),  # Postgres rounds it to 0: no limit
        ("1000us", True),
        ("25d", False),  # over 2^31 - 1 ms, Postgres refuses it
    ],
)
def test_statement_timeout_needs_a_unit(monkeypatch, value, ok):
    monkeypatch.setattr(config, "STATEMENT_TIMEOUT", value)

    assert (config.statement_timeout_error() is None) is ok
