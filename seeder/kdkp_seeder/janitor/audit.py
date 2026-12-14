"""Audit log of the janitor's deletions: one row per deleted chat, file, S3 object, collection, row, ...

The table is the janitor's own (prefix bebbi_bot_, so the reference scans and the deleted-users report skip it).
Unlike the governance tables it is not created by the Open WebUI image's migration but by the janitor itself, at
the start of a live run: it is the janitor's record and nothing else reads or writes it. A row holds when, which
step, what kind of thing, its id, the owner's user id (empty when unknown) and why; never titles, file names or
content. A dry run writes nothing. Rows older than AUDIT_RETENTION_DAYS are pruned at the end of every live run.

SQL deletes write their audit rows in the same transaction as the delete (they commit or roll back together);
deletes through the Open WebUI API or S3 write them right after the call succeeded.
"""

import time
from collections.abc import Iterable

from kdkp_seeder.janitor import config
from kdkp_seeder.janitor.bebbi_bot_tables import DAY
from kdkp_seeder.janitor.db import _table_exists

AUDIT_TABLE = "bebbi_bot_janitor_audit"
AUDIT_DDL = (
    "CREATE TABLE IF NOT EXISTS bebbi_bot_janitor_audit (at BIGINT NOT NULL, step TEXT NOT NULL, kind TEXT NOT NULL,"
    " object_id TEXT NOT NULL, owner_id TEXT NOT NULL, reason TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS bebbi_bot_janitor_audit_at ON bebbi_bot_janitor_audit (at)",
    "CREATE INDEX IF NOT EXISTS bebbi_bot_janitor_audit_object ON bebbi_bot_janitor_audit (object_id)",
)


def ensure_audit_table(conn) -> None:
    """Create the audit table unless it exists (a live run only). Raises if it cannot.

    Checked first, so a janitor role without CREATE on the schema works once the table was created for it.
    """
    with conn.cursor() as cur:
        if not _table_exists(cur, AUDIT_TABLE):
            for statement in AUDIT_DDL:
                cur.execute(statement)
    conn.commit()


# (object id, owner user id or None) or (object id, owner, reason) to override the call's reason for that row.
Row = tuple[str, str | None] | tuple[str, str | None, str]


def record(cur, step: str, kind: str, rows: Iterable[Row], reason: str) -> int:
    """Write one audit row per entry of `rows` with the caller's cursor. Returns the count.

    Writes nothing in a dry run. The caller commits, together with the delete when it is SQL.
    """
    if config.DRY_RUN:
        return 0
    now = int(time.time())
    values = []
    for object_id, owner, *own_reason in rows:
        values.append((now, step, kind, str(object_id), owner or "", own_reason[0] if own_reason else reason))
    if values:
        cur.executemany(
            "INSERT INTO bebbi_bot_janitor_audit (at, step, kind, object_id, owner_id, reason)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            values,
        )
    return len(values)


def record_now(conn, step: str, kind: str, rows: Iterable[Row], reason: str) -> None:
    """record() in a transaction of its own, for a delete through the API or S3 that already happened."""
    with conn.cursor() as cur:
        record(cur, step, kind, rows, reason)
    conn.commit()


def prune_audit(conn) -> int:
    """Delete audit rows older than AUDIT_RETENTION_DAYS (0 or less keeps them all). Returns 0."""
    if config.DRY_RUN or config.AUDIT_RETENTION_DAYS <= 0:
        return 0
    cutoff = int(time.time() - config.AUDIT_RETENTION_DAYS * DAY)
    with conn.cursor() as cur:
        cur.execute("DELETE FROM bebbi_bot_janitor_audit WHERE at < %s", (cutoff,))
        pruned = cur.rowcount
    conn.commit()
    print(f"audit: {pruned} row(s) older than {config.AUDIT_RETENTION_DAYS:g} days pruned", flush=True)
    return 0
