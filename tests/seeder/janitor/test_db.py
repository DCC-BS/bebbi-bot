"""Tests for kdkp_seeder/janitor/db.py and bebbi_bot_tables schema invariants."""

import re

import pytest
from kdkp_seeder.janitor import bebbi_bot_tables, db, governance

from bebbi_bot_governance import store


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgresql://u:p@db:5432/owui", "postgresql://u:p@db:5432/owui"),
        ("postgresql+psycopg2://u:p@db/owui", "postgresql://u:p@db/owui"),
        ("postgres://u:p@db/owui?sslmode=require", "postgresql://u:p@db/owui?sslmode=require"),
    ],
)
def test_pg_conninfo_strips_sqlalchemy_driver(url, expected):
    assert db.pg_conninfo(url) == expected


def test_every_table_of_ours_carries_the_prefix_the_scans_skip():
    tables = {
        m
        for steps in store.MIGRATIONS
        for ddl in (*steps, store.VERSION_TABLE_DDL)
        for m in re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?(\w+)", ddl)
    }
    assert tables
    assert all(t.startswith(db.OWN_TABLE_PREFIX) for t in tables)


def test_the_janitor_needs_no_schema_version_the_image_does_not_migrate_to():
    # A later migration the janitor does not use must not stop retention until the image is rolled out.
    assert 1 <= bebbi_bot_tables.BEBBI_BOT_SCHEMA_VERSION <= store.SCHEMA_VERSION
    assert 1 <= governance.GOVERNANCE_SCHEMA_VERSION <= store.SCHEMA_VERSION
