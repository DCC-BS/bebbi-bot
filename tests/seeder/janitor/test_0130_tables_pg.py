"""Tables Open WebUI 0.13.0 added (comment, comment_reaction, notification, chat_view_state, auth_session) against a
real Postgres (see test_audit_pg.py for how to run). The janitor deletes by SQL what Open WebUI's own deletion would
(models/chats.py delete_chat_by_id, models/skills.py delete_skill_by_id, models/users.py delete_user_by_id)."""

import time

import pytest
from kdkp_seeder.janitor import config, retention, users

from tests.seeder.janitor.support import DAY, URL

pytestmark = pytest.mark.skipif(not URL, reason="JANITOR_TEST_DATABASE_URL is not set")

TABLES_0130 = (
    "CREATE TABLE chat_view_state (user_id TEXT, chat_id TEXT, state JSON, updated_at BIGINT, PRIMARY KEY (user_id, chat_id))",
    "CREATE TABLE comment (id TEXT PRIMARY KEY, user_id TEXT, resource_type TEXT, resource_id TEXT, content TEXT)",
    "CREATE TABLE comment_reaction (id TEXT PRIMARY KEY, user_id TEXT, comment_id TEXT, name TEXT)",
    "CREATE TABLE notification (id TEXT PRIMARY KEY, user_id TEXT, resource_type TEXT, resource_id TEXT, data JSON,"
    " object_type TEXT, object_id TEXT)",
    "CREATE TABLE auth_session (id TEXT PRIMARY KEY, user_id TEXT, data JSON)",
    "CREATE TABLE access_grant (id TEXT PRIMARY KEY, resource_type TEXT, resource_id TEXT)",
    "CREATE TABLE skill (id TEXT PRIMARY KEY, user_id TEXT)",
    "CREATE TABLE skill_history (id TEXT PRIMARY KEY, skill_id TEXT)",
    "CREATE TABLE automation (id TEXT PRIMARY KEY, user_id TEXT)",
    "CREATE TABLE automation_run (id TEXT PRIMARY KEY, automation_id TEXT, chat_id TEXT)",
)


@pytest.fixture
def conn_0130(conn):
    for ddl in TABLES_0130:
        conn.execute(ddl)
    return conn


def _counts(conn):
    return {
        t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]  # noqa: S608
        for t in ("chat_view_state", "comment", "comment_reaction", "notification")
    }


def _fill(conn, resource_type, gone, kept):
    conn.execute(
        "INSERT INTO comment VALUES ('cm-gone', 'u1', %s, %s, 'x'), ('cm-kept', 'u1', %s, %s, 'y')",
        (resource_type, gone, resource_type, kept),
    )
    conn.execute("INSERT INTO comment VALUES ('cm-other-type', 'u1', 'note', %s, 'z')", (gone,))
    conn.execute("INSERT INTO comment_reaction VALUES ('r1', 'u1', 'cm-gone', 'x'), ('r2', 'u1', 'cm-kept', 'x')")
    conn.execute(
        "INSERT INTO notification VALUES ('n1', 'u1', %s, %s, '{}'), ('n2', 'u1', %s, %s, '{}'),"
        " ('n3', 'u1', 'note', %s, '{}')",
        (resource_type, gone, resource_type, kept, gone),
    )


def test_an_expired_chat_takes_its_view_state_comments_and_notifications_with_it(conn_0130, retention_on):
    conn = conn_0130
    now = int(time.time())
    old = now - 400 * DAY
    conn.execute("INSERT INTO chat VALUES ('c1', 'u1', 'Alt', %s, '{}'), ('c2', 'u1', 'Neu', %s, '{}')", (old, now))
    conn.execute("INSERT INTO bebbi_bot_retention_notice VALUES ('c1', 'u1', %s, %s)", (old, now - 20 * DAY))
    conn.execute(
        "INSERT INTO chat_view_state VALUES ('u1', 'c1', '{}', 0), ('u2', 'c1', '{}', 0), ('u1', 'c2', '{}', 0)"
    )
    _fill(conn, "chat", "c1", "c2")
    conn.commit()

    retention.delete_expired_chats(conn, now)

    assert conn.execute("SELECT id FROM chat").fetchall() == [("c2",)]
    # only the rows of the deleted chat go: a comment on another resource type with the same id stays
    assert _counts(conn) == {"chat_view_state": 1, "comment": 2, "comment_reaction": 1, "notification": 2}
    assert conn.execute("SELECT id FROM comment ORDER BY id").fetchall() == [("cm-kept",), ("cm-other-type",)]


def test_a_chat_is_still_deleted_on_an_open_webui_without_the_new_tables(conn, retention_on):
    now = int(time.time())
    old = now - 400 * DAY
    conn.execute("INSERT INTO chat VALUES ('c1', 'u1', 'Alt', %s, '{}')", (old,))
    conn.execute("INSERT INTO bebbi_bot_retention_notice VALUES ('c1', 'u1', %s, %s)", (old, now - 20 * DAY))
    conn.commit()

    retention.delete_expired_chats(conn, now)

    assert conn.execute("SELECT count(*) FROM chat").fetchone() == (0,)


def test_a_skill_deleted_by_sql_takes_its_comments_and_notifications_with_it(conn_0130):
    conn = conn_0130
    conn.execute("INSERT INTO skill VALUES ('s1', 'gone'), ('s2', 'alive')")
    _fill(conn, "skill", "s1", "s2")
    conn.commit()

    users._delete_skill_sql(conn, "s1", "gone")

    assert conn.execute("SELECT id FROM skill").fetchall() == [("s2",)]
    assert _counts(conn) == {"chat_view_state": 0, "comment": 2, "comment_reaction": 1, "notification": 2}


def test_sessions_of_deleted_users_go_and_those_of_existing_users_stay(conn_0130):
    conn = conn_0130
    conn.execute("INSERT INTO \"user\" VALUES ('alive', 'A', 'a@x')")
    conn.execute("INSERT INTO auth_session VALUES ('s1', 'gone', '{}'), ('s2', 'alive', '{}'), ('s3', NULL, '{}')")
    conn.commit()

    users._delete_user_rows(conn, users._table_columns(conn))

    assert conn.execute("SELECT id FROM auth_session ORDER BY id").fetchall() == [("s2",), ("s3",)]


def _orphans(conn):
    conn.execute("INSERT INTO chat VALUES ('c-live', 'u1', 'T', 0, '{}')")
    conn.execute("INSERT INTO skill VALUES ('s-live', 'u1')")
    conn.execute("INSERT INTO chat_view_state VALUES ('u1', 'c-gone', '{}', 0), ('u1', 'c-live', '{}', 0)")
    for cid, rtype, rid in (
        ("cm1", "chat", "c-gone"),
        ("cm2", "chat", "c-live"),
        ("cm3", "skill", "s-gone"),
        ("cm4", "skill", "s-live"),
        ("cm5", "note", "n-gone"),  # a type the sweep does not own
    ):
        conn.execute("INSERT INTO comment VALUES (%s, 'u1', %s, %s, 'x')", (cid, rtype, rid))
    conn.execute(
        "INSERT INTO comment_reaction VALUES ('r1', 'u1', 'cm1', 'x'), ('r2', 'u1', 'cm2', 'x'),"
        " ('r3', 'u1', 'cm-missing', 'x')"
    )
    conn.execute(
        "INSERT INTO notification VALUES ('n1', 'u1', 'chat', 'c-gone', '{}'), ('n2', 'u1', 'chat', 'c-live', '{}'),"
        " ('n3', 'u1', 'skill', 's-gone', '{}'), ('n4', 'u1', 'note', 'n-gone', '{}')"
    )
    conn.commit()


def test_orphans_of_a_gone_chat_or_skill_are_swept_and_the_rest_stays(conn_0130):
    conn = conn_0130
    _orphans(conn)

    retention.clean_comment_orphans(conn)

    assert [r[0] for r in conn.execute("SELECT id FROM comment ORDER BY id")] == ["cm2", "cm4", "cm5"]
    assert [r[0] for r in conn.execute("SELECT id FROM comment_reaction ORDER BY id")] == ["r2"]
    assert [r[0] for r in conn.execute("SELECT id FROM notification ORDER BY id")] == ["n2", "n4"]
    assert conn.execute("SELECT chat_id FROM chat_view_state").fetchall() == [("c-live",)]
    audited = conn.execute("SELECT kind, count(*) FROM bebbi_bot_janitor_audit GROUP BY 1 ORDER BY 1").fetchall()
    assert audited == [("chat_view_state", 1), ("comment", 2), ("comment_reaction", 2), ("notification", 2)]


def test_the_orphan_sweep_changes_nothing_in_a_dry_run(conn_0130, monkeypatch, capsys):
    conn = conn_0130
    monkeypatch.setattr(config, "DRY_RUN", True)
    _orphans(conn)
    before = _counts(conn)

    retention.clean_comment_orphans(conn)

    assert _counts(conn) == before
    assert "would delete 2 orphaned comment row(s)" in capsys.readouterr().out


def test_the_orphan_sweep_deletes_in_batches_up_to_the_cap(conn_0130, monkeypatch):
    conn = conn_0130
    monkeypatch.setattr(retention, "ORPHAN_BATCH", 2)
    monkeypatch.setattr(config, "MAX_DELETE", 5)
    for i in range(8):
        conn.execute("INSERT INTO comment VALUES (%s, 'u1', 'chat', %s, 'x')", (f"cm{i}", f"gone{i}"))
    conn.commit()

    retention.clean_comment_orphans(conn)

    assert conn.execute("SELECT count(*) FROM comment").fetchone() == (3,)


def test_the_orphan_sweep_runs_on_an_open_webui_without_the_new_tables(conn):
    retention.clean_comment_orphans(conn)  # no comment, notification or chat_view_state table here


def test_the_notifications_of_a_deleted_users_automations_and_their_runs_go_with_them(conn_0130):
    conn = conn_0130
    conn.execute("INSERT INTO \"user\" VALUES ('alive', 'A', 'a@x')")
    conn.execute("INSERT INTO automation VALUES ('a-gone', 'gone'), ('a-live', 'alive')")
    conn.execute("INSERT INTO automation_run VALUES ('ar-gone', 'a-gone', NULL), ('ar-live', 'a-live', NULL)")
    conn.execute(
        "INSERT INTO notification VALUES ('n1', 'u1', 'automation', 'a-gone', '{}', NULL, NULL),"
        " ('n2', 'u1', NULL, NULL, '{}', 'automation_run', 'ar-gone'),"
        " ('n3', 'u1', 'automation', 'a-live', '{}', NULL, NULL),"
        " ('n4', 'u1', NULL, NULL, '{}', 'automation_run', 'ar-live')"
    )
    conn.commit()

    users._delete_user_rows(conn, users._table_columns(conn))

    assert [r[0] for r in conn.execute("SELECT id FROM notification ORDER BY id")] == ["n3", "n4"]
    assert [r[0] for r in conn.execute("SELECT id FROM automation")] == ["a-live"]
