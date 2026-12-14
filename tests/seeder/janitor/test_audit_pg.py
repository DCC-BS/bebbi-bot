"""The audit SQL against a real Postgres. Skipped unless JANITOR_TEST_DATABASE_URL names a throwaway database:

    docker run -d --rm --name janitor-test-pg -e POSTGRES_PASSWORD=x -p 127.0.0.1:55451:5432 pgvector/pgvector:pg16
    JANITOR_TEST_DATABASE_URL=postgresql://postgres:x@127.0.0.1:55451/postgres uv run pytest tests/seeder/janitor

Each test runs in a schema of its own that is dropped afterwards, with the few Open WebUI tables the steps touch.
CI runs them against a Postgres service (.github/workflows/ci.yml); the slow ones only with `-m slow`.
"""

import time

import pytest
from kdkp_seeder.janitor import audit, config, retention, users, vectors

from tests.seeder.janitor.support import URL

pytestmark = pytest.mark.skipif(not URL, reason="JANITOR_TEST_DATABASE_URL is not set")
DAY = 86400
KB = "3f1c0a5e-7c4b-4b0e-8b7a-0c2d1e4f5a69"


def _audit(conn):
    return conn.execute(
        "SELECT step, kind, object_id, owner_id, reason FROM bebbi_bot_janitor_audit ORDER BY kind, object_id"
    ).fetchall()


def test_ensure_audit_table_is_idempotent(conn):
    audit.ensure_audit_table(conn)

    assert _audit(conn) == []


def test_memories_and_rows_of_deleted_users_are_audited(conn):
    conn.execute("INSERT INTO \"user\" VALUES ('alive', 'A', 'a@x')")
    conn.execute("INSERT INTO memory VALUES ('m1', 'gone', 'secret'), ('m2', 'alive', 'keep')")
    conn.execute("INSERT INTO api_key VALUES ('k1', 'gone', 'sk-1')")
    conn.commit()

    users.clean_memories(conn)
    users._delete_user_rows(conn, users._table_columns(conn))

    assert _audit(conn) == [
        ("deleted_users", "api_key", "k1", "gone", "owner deleted"),
        ("memories", "memory", "m1", "gone", "owner deleted"),
    ]
    assert conn.execute("SELECT id FROM memory").fetchall() == [("m2",)]


def test_expired_chats_their_tags_and_old_feedback_are_audited(conn, retention_on):
    now = int(time.time())
    old = now - 400 * DAY
    conn.execute(
        "INSERT INTO chat VALUES ('c1', 'u1', 'Geheim', %s, %s), ('c2', 'u1', 'Neu', %s, '{}')",
        (old, '{"tags": ["budget"]}', now),
    )
    conn.execute("INSERT INTO chat_message VALUES ('msg1', 'c1')")
    conn.execute("INSERT INTO tag VALUES ('budget', 'u1', 'Budget')")
    conn.execute("INSERT INTO bebbi_bot_retention_notice VALUES ('c1', 'u1', %s, %s)", (old, now - 20 * DAY))
    conn.execute("INSERT INTO feedback VALUES ('fb1', 'u1', %s), ('fb2', 'u1', %s)", (old, now))
    conn.commit()

    retention.delete_expired_chats(conn, now)
    retention.delete_old_feedback(conn, now)

    rows = _audit(conn)
    assert [r[:4] for r in rows] == [
        ("retention", "chat", "c1", "u1"),
        ("retention", "feedback", "fb1", "u1"),
        ("retention", "tag", "budget", "u1"),
    ]
    assert not any("Geheim" in r[4] for r in rows)
    assert conn.execute("SELECT id FROM chat").fetchall() == [("c2",)]


def test_a_dry_run_deletes_and_audits_nothing(conn, monkeypatch):
    monkeypatch.setattr(config, "DRY_RUN", True)
    conn.execute("INSERT INTO memory VALUES ('m1', 'gone', 'x')")
    conn.commit()

    users.clean_memories(conn)

    assert _audit(conn) == []
    assert conn.execute("SELECT count(*) FROM memory").fetchone() == (1,)


def test_orphaned_collections_and_chunks_are_audited(conn, monkeypatch):
    monkeypatch.setattr(config, "VECTOR_RECHECK_SECONDS", 0)
    conn.execute("INSERT INTO \"user\" VALUES ('alive', 'A', 'a@x')")
    conn.execute("INSERT INTO file VALUES ('f-live', 'alive', 'a.pdf', 0)")
    conn.execute("INSERT INTO knowledge VALUES (%s, 'alive', 'KB')", (KB,))
    conn.cursor().executemany(
        "INSERT INTO document_chunk VALUES (%s, %s, %s)",
        [
            ("1", "user-memory-gone", "{}"),
            ("2", KB, '{"file_id": "f-gone"}'),
            ("3", KB, '{"file_id": "f-gone"}'),
            ("4", KB, '{"file_id": "f-live"}'),
        ],
    )
    conn.commit()

    vectors.clean_vectors(conn)

    assert [r[1:4] for r in _audit(conn)] == [
        ("chunks", f"{KB}/f-gone", ""),
        ("collection", "user-memory-gone", "gone"),
    ]
    assert conn.execute("SELECT id FROM document_chunk").fetchall() == [("4",)]


def test_old_audit_rows_are_pruned(conn, monkeypatch):
    monkeypatch.setattr(config, "AUDIT_RETENTION_DAYS", 400.0)
    with conn.cursor() as cur:
        audit.record(cur, "files", "file", [("new", None)], "x")
        cur.execute(
            "INSERT INTO bebbi_bot_janitor_audit VALUES (%s, 'files', 'file', 'old', '', 'x')",
            (int(time.time()) - 401 * DAY,),
        )
    conn.commit()

    audit.prune_audit(conn)

    assert [r[2] for r in _audit(conn)] == ["new"]
