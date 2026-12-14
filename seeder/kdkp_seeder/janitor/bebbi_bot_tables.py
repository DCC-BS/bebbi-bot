"""Our tables in Open WebUI's database (prefix bebbi_bot_): schema version and the event log."""

import json
import time
import uuid

from kdkp_seeder.janitor.db import _table_exists

# Events are stamped after the mails went out; comparisons with "N days ago" allow this
# much, so a daily job does not slip to day N+1.
SCHEDULE_SLACK = 6 * 3600


# The janitor creates no tables: the Open WebUI image migrates all bebbi_bot_ tables at startup
# (image/site-packages/bebbi_bot_governance/store.py MIGRATIONS). This is the lowest schema version whose tables and
# columns this janitor uses; raise it only when janitor code starts using a newer step (steps
# only add, so a newer schema works). tests/seeder/janitor/test_bebbi_bot_tables.py keeps it <= store.SCHEMA_VERSION.
BEBBI_BOT_SCHEMA_VERSION = 1


DAY = 86400


def bebbi_bot_schema_version(conn) -> int:
    """Version of the bebbi_bot_ tables (0: the Open WebUI image has not migrated them yet)."""
    with conn.cursor() as cur:
        version = 0
        if _table_exists(cur, "bebbi_bot_schema_version"):
            cur.execute("SELECT max(version) FROM bebbi_bot_schema_version")
            row = cur.fetchone()
            version = (row[0] if row else 0) or 0
    conn.commit()
    return version


def _gov_event(cur, kind: str, subject: str, data: dict | None = None) -> None:
    cur.execute(
        "INSERT INTO bebbi_bot_gov_event (id, at, user_id, kind, subject, data) VALUES (%s, %s, 'janitor', %s, %s, %s)",
        (str(uuid.uuid4()), int(time.time()), kind, subject, json.dumps(data or {}, ensure_ascii=False)),
    )


def _record_event(conn, kind: str, subject: str, data: dict | None = None) -> None:
    with conn.cursor() as cur:
        _gov_event(cur, kind, subject, data)
    conn.commit()
