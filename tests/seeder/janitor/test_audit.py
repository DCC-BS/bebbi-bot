"""Tests for kdkp_seeder/janitor/audit.py."""

import re

from kdkp_seeder.janitor import audit, config, db

from tests.seeder.janitor.support import FILE_ID


class Cursor:
    def __init__(self):
        self.many = []

    def executemany(self, query, rows):
        self.many.append((query, list(rows)))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_a_dry_run_writes_no_audit_rows(monkeypatch):
    monkeypatch.setattr(config, "DRY_RUN", True)
    cur = Cursor()

    assert audit.record(cur, "files", "file", [(FILE_ID, "u1")], "dangling") == 0
    assert cur.many == []


def test_audit_rows_carry_step_kind_id_owner_and_reason(monkeypatch):
    monkeypatch.setattr(config, "DRY_RUN", False)
    cur = Cursor()

    assert audit.record(cur, "memories", "memory", [("m1", "u1"), ("m2", None), ("m3", "u2", "own")], "gone") == 3

    query, rows = cur.many[0]
    assert "bebbi_bot_janitor_audit" in query
    assert [r[1:] for r in rows] == [
        ("memories", "memory", "m1", "u1", "gone"),
        ("memories", "memory", "m2", "", "gone"),
        ("memories", "memory", "m3", "u2", "own"),
    ]


def test_the_audit_table_carries_the_prefix_the_scans_skip():
    tables = {m for ddl in audit.AUDIT_DDL for m in re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?(\w+)", ddl)}

    assert tables == {audit.AUDIT_TABLE}
    assert audit.AUDIT_TABLE.startswith(db.OWN_TABLE_PREFIX)


def test_pruning_is_off_in_a_dry_run_and_with_zero_days(monkeypatch):
    monkeypatch.setattr(config, "DRY_RUN", True)
    assert audit.prune_audit(conn=None) == 0  # no database access
    monkeypatch.setattr(config, "DRY_RUN", False)
    monkeypatch.setattr(config, "AUDIT_RETENTION_DAYS", 0.0)
    assert audit.prune_audit(conn=None) == 0
