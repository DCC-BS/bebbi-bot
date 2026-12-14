"""Tags in Open WebUI 0.13.5 (migration b7d4f1a2c960) against a real Postgres (see test_audit_pg.py for how to run).

0.13.5 moves a chat's and a note's tags from `meta.tags` into `resource_tag` rows. What the chat DELETE route removes
(models/chats.py `delete_chat_by_id` -> models/tags.py `delete_resource_tags`) the janitor's SQL path mirrors."""

import time

import pytest
from kdkp_seeder.janitor import retention, users

from tests.seeder.janitor.support import DAY, URL

pytestmark = pytest.mark.skipif(not URL, reason="JANITOR_TEST_DATABASE_URL is not set")

RESOURCE_TAG = (
    "CREATE TABLE resource_tag (id TEXT PRIMARY KEY, resource_type TEXT, resource_id TEXT, tag_id TEXT, user_id TEXT,"
    " created_at BIGINT)"
)


@pytest.fixture
def conn_tags(conn):
    conn.execute(RESOURCE_TAG)
    return conn


def _link(conn, n, rtype, rid, tag, user="u1"):
    conn.execute("INSERT INTO resource_tag VALUES (%s, %s, %s, %s, %s, 0)", (f"l{n}", rtype, rid, tag, user))


def test_an_expired_chat_takes_its_tag_links_and_unused_tags_with_it(conn_tags, retention_on):
    conn = conn_tags
    now = int(time.time())
    old = now - 400 * DAY
    # meta carries no tags any more at 0.13.5
    conn.execute("INSERT INTO chat VALUES ('c1', 'u1', 'Alt', %s, '{}'), ('c2', 'u1', 'Neu', %s, '{}')", (old, now))
    conn.execute("INSERT INTO bebbi_bot_retention_notice VALUES ('c1', 'u1', %s, %s)", (old, now - 20 * DAY))
    conn.execute("INSERT INTO tag VALUES ('only-c1', 'u1', 'only-c1'), ('both', 'u1', 'both'), ('note-too', 'u1', 'n')")
    conn.execute("INSERT INTO tag VALUES ('both', 'u2', 'both'), ('keep-other-user', 'u2', 'k')")
    _link(conn, 1, "chat", "c1", "only-c1")
    _link(conn, 2, "chat", "c1", "both")
    _link(conn, 3, "chat", "c2", "both")
    _link(conn, 4, "chat", "c1", "note-too")
    _link(conn, 5, "note", "n1", "note-too")
    _link(conn, 6, "chat", "c-other", "both", user="u2")
    conn.commit()

    retention.delete_expired_chats(conn, now)

    assert conn.execute("SELECT id FROM chat").fetchall() == [("c2",)]
    # the links of the deleted chat go; those of other chats and of a note with the same tag stay
    assert [r[0] for r in conn.execute("SELECT id FROM resource_tag ORDER BY id")] == ["l3", "l5", "l6"]
    # a tag stays while any chat or note of the user still carries it; another user's tag of the same id is theirs
    assert conn.execute("SELECT id, user_id FROM tag ORDER BY 1, 2").fetchall() == [
        ("both", "u1"),
        ("both", "u2"),
        ("keep-other-user", "u2"),
        ("note-too", "u1"),
    ]
    audited = conn.execute("SELECT object_id FROM bebbi_bot_janitor_audit WHERE kind = 'tag'").fetchall()
    assert audited == [("only-c1",)]


def test_a_chat_with_tags_in_its_meta_is_still_handled_without_resource_tag(conn, retention_on):
    now = int(time.time())
    old = now - 400 * DAY
    conn.execute("INSERT INTO chat VALUES ('c1', 'u1', 'Alt', %s, '{\"tags\": [\"t1\"]}')", (old,))
    conn.execute("INSERT INTO bebbi_bot_retention_notice VALUES ('c1', 'u1', %s, %s)", (old, now - 20 * DAY))
    conn.execute("INSERT INTO tag VALUES ('t1', 'u1', 't1')")
    conn.commit()

    retention.delete_expired_chats(conn, now)

    assert conn.execute("SELECT count(*) FROM tag").fetchone() == (0,)


def test_the_orphan_sweep_removes_links_of_a_gone_chat_or_note_only(conn_tags):
    conn = conn_tags
    conn.execute("CREATE TABLE note (id TEXT PRIMARY KEY, user_id TEXT)")
    conn.execute("INSERT INTO chat VALUES ('c-live', 'u1', 'T', 0, '{}')")
    conn.execute("INSERT INTO note VALUES ('n-live', 'u1')")
    _link(conn, 1, "chat", "c-gone", "t")
    _link(conn, 2, "chat", "c-live", "t")
    _link(conn, 3, "note", "n-gone", "t")
    _link(conn, 4, "note", "n-live", "t")
    _link(conn, 5, "note", "c-gone", "t")  # same id, other type: that note is gone too
    _link(conn, 6, "chat", "n-live", "t")  # a chat id that is a live note's id: the chat is gone
    conn.commit()

    retention.clean_comment_orphans(conn)

    assert [r[0] for r in conn.execute("SELECT id FROM resource_tag ORDER BY id")] == ["l2", "l4"]


def test_resource_tag_rows_of_a_deleted_user_go(conn_tags):
    conn = conn_tags
    conn.execute("INSERT INTO \"user\" VALUES ('alive', 'A', 'a@x')")
    _link(conn, 1, "chat", "c1", "t", user="gone")
    _link(conn, 2, "note", "n1", "t", user="alive")
    conn.commit()

    users._delete_user_rows(conn, users._table_columns(conn))

    assert [r[0] for r in conn.execute("SELECT id FROM resource_tag")] == ["l2"]


def test_folder_view_states_of_a_gone_folder_or_user_go(conn):
    conn.execute("CREATE TABLE folder (id TEXT PRIMARY KEY, user_id TEXT)")
    conn.execute(
        "CREATE TABLE folder_view_state (user_id TEXT, folder_id TEXT, state JSON, revision BIGINT, updated_at BIGINT,"
        " PRIMARY KEY (user_id, folder_id))"
    )
    conn.execute("INSERT INTO \"user\" VALUES ('alive', 'A', 'a@x')")
    conn.execute("INSERT INTO folder VALUES ('f-live', 'alive')")
    conn.execute(
        "INSERT INTO folder_view_state VALUES ('alive', 'f-live', '{}', 1, 0), ('alive', 'f-gone', '{}', 1, 0),"
        " ('gone', 'f-live', '{}', 1, 0)"
    )
    conn.commit()

    retention.clean_comment_orphans(conn)
    assert conn.execute("SELECT user_id, folder_id FROM folder_view_state ORDER BY 1, 2").fetchall() == [
        ("alive", "f-live"),
        ("gone", "f-live"),
    ]

    users._delete_user_rows(conn, users._table_columns(conn))
    assert conn.execute("SELECT user_id, folder_id FROM folder_view_state").fetchall() == [("alive", "f-live")]


MESSAGE_COLUMNS = (
    "content",
    "output",
    "files",
    "sources",
    "embeds",
    "meta",
    "data",
    "status_history",
    "error",
    "usage",
)
_IDS = {c: f"{i:08x}-1d2a-4c55-9f0e-2a7d3c1b9e10" for i, c in enumerate(MESSAGE_COLUMNS, start=1)}


@pytest.mark.parametrize("column", MESSAGE_COLUMNS)
def test_a_file_named_in_any_chat_message_column_is_not_dangling(conn, column):
    """0.13.5 stores a chat's messages only in chat_message rows (migration 5e7a2c9d4b13), as JSON columns."""
    from kdkp_seeder.janitor import files

    conn.execute("ALTER TABLE chat_message " + ", ".join(f"ADD COLUMN {c} JSON" for c in MESSAGE_COLUMNS))
    conn.execute("INSERT INTO \"user\" VALUES ('u1', 'U', 'u@x')")
    conn.execute("INSERT INTO chat VALUES ('c1', 'u1', 'T', 0, '{}')")  # the blob no longer names it
    kept, loose = _IDS[column], "99999999-1d2a-4c55-9f0e-2a7d3c1b9e10"
    conn.execute("INSERT INTO file VALUES (%s, 'u1', 'a', 0), (%s, 'u1', 'b', 0)", (kept, loose))
    conn.execute(
        f"INSERT INTO chat_message (id, chat_id, {column}) VALUES ('c1-m1', 'c1', %s)",  # noqa: S608
        ('[{"type": "file", "id": "' + kept + '", "name": "f"}]',),
    )
    conn.commit()

    assert [r[0] for r in files.find_dangling(conn, 0)] == [loose]


# --- review findings (2026-12-04) --------------------------------------------------------------------------------
import urllib.error  # noqa: E402
import uuid  # noqa: E402

from kdkp_seeder.janitor import config, run  # noqa: E402

NUL_META = '{"bad": "\\u0000"}'  # Postgres stores it in a json column but refuses json operators on it


def _http_400(*_a, **_k):
    import io

    raise urllib.error.HTTPError("http://x", 400, "Bad Request", {}, io.BytesIO(b'{"detail":"Something went wrong"}'))


def test_a_note_of_a_deleted_user_counts_as_deleted_when_the_api_answers_400_after_the_delete(
    conn, monkeypatch, capsys
):
    # 0.13.5 deletes the note row, then runs json operators over every chat's meta, which fails on a NUL meta.
    conn.execute("CREATE TABLE note (id TEXT PRIMARY KEY, user_id TEXT, title TEXT)")
    conn.execute("CREATE TABLE knowledge_file (knowledge_id TEXT, file_id TEXT)")
    conn.execute("INSERT INTO chat VALUES ('c-nul', 'u9', 'T', 0, %s)", (NUL_META,))
    conn.execute("INSERT INTO note VALUES ('n1', 'gone', 'Notiz')")
    conn.commit()

    def api(method, path, *a, **k):
        conn.execute("DELETE FROM note WHERE id = 'n1'")
        conn.commit()
        _http_400()

    monkeypatch.setattr(users, "call", api)
    monkeypatch.setattr(users, "seeded_ids", lambda *a, **k: {})

    rc = users.clean_deleted_users(conn)

    assert rc == 0, capsys.readouterr().out
    assert conn.execute("SELECT count(*) FROM note").fetchone() == (0,)
    assert conn.execute("SELECT object_id FROM bebbi_bot_janitor_audit WHERE kind = 'note'").fetchall() == [("n1",)]


def test_a_400_while_the_note_still_exists_is_still_an_error(conn, monkeypatch):
    conn.execute("CREATE TABLE note (id TEXT PRIMARY KEY, user_id TEXT, title TEXT)")
    conn.execute("CREATE TABLE knowledge_file (knowledge_id TEXT, file_id TEXT)")
    conn.execute("INSERT INTO note VALUES ('n1', 'gone', 'Notiz')")
    conn.commit()
    monkeypatch.setattr(users, "call", _http_400)
    monkeypatch.setattr(users, "seeded_ids", lambda *a, **k: {})

    assert users.clean_deleted_users(conn) == 1


NOTE_CHAT_META = '{"internal": true, "type": "note", "note_id": "%s"}'


def _note_chats(conn):
    conn.execute("CREATE TABLE note (id TEXT PRIMARY KEY, user_id TEXT)")
    conn.execute("INSERT INTO note VALUES ('n-live', 'u1')")
    nul = '{"internal": true, "type": "note", "note_id": "n-gone", "bad": "\\u0000"}'
    for cid, meta in (
        ("c-gone", NOTE_CHAT_META % "n-gone"),
        ("c-gone-nul", nul),  # json operators fail on it: found by pattern
        ("c-live", NOTE_CHAT_META % "n-live"),
        ("c-sub", '{"internal": true, "type": "subagent", "parent_chat_id": "x"}'),
        ("c-plain", "{}"),
        ("c-nul-other", NUL_META),
    ):
        conn.execute("INSERT INTO chat VALUES (%s, 'u1', 'T', 0, %s)", (cid, meta))
    conn.commit()


def test_the_internal_chats_of_a_gone_note_are_swept_and_the_rest_stays(conn_tags):
    conn = conn_tags
    _note_chats(conn)
    conn.execute("INSERT INTO tag VALUES ('t', 'u1', 't')")
    conn.execute("INSERT INTO resource_tag VALUES ('l1', 'chat', 'c-gone', 't', 'u1', 0)")
    conn.commit()

    retention.clean_note_chat_orphans(conn)

    assert [r[0] for r in conn.execute("SELECT id FROM chat ORDER BY id")] == [
        "c-live",
        "c-nul-other",
        "c-plain",
        "c-sub",
    ]
    assert conn.execute("SELECT count(*) FROM resource_tag").fetchone() == (0,)
    assert conn.execute("SELECT count(*) FROM tag").fetchone() == (0,)


def test_the_note_chat_sweep_changes_nothing_in_a_dry_run(conn, monkeypatch):
    _note_chats(conn)
    monkeypatch.setattr(config, "DRY_RUN", True)

    retention.clean_note_chat_orphans(conn)

    assert conn.execute("SELECT count(*) FROM chat").fetchone() == (6,)


def test_the_note_chat_sweep_runs_without_a_note_table(conn):
    retention.clean_note_chat_orphans(conn)


def test_the_note_chat_sweep_is_a_janitor_step():
    import inspect

    assert "clean_note_chat_orphans" in inspect.getsource(run.run_steps)


def test_the_sharing_grants_of_a_deleted_users_automation_go_with_it(conn):
    conn.execute("CREATE TABLE automation (id TEXT PRIMARY KEY, user_id TEXT)")
    conn.execute("CREATE TABLE access_grant (id TEXT PRIMARY KEY, resource_type TEXT, resource_id TEXT)")
    conn.execute("INSERT INTO \"user\" VALUES ('alive', 'A', 'a@x')")
    conn.execute("INSERT INTO automation VALUES ('a-gone', 'gone'), ('a-live', 'alive')")
    conn.execute(
        "INSERT INTO access_grant VALUES ('g1', 'automation', 'a-gone'), ('g2', 'automation', 'a-live'),"
        " ('g3', 'note', 'a-gone')"
    )
    conn.commit()

    users._delete_user_rows(conn, users._table_columns(conn))

    assert [r[0] for r in conn.execute("SELECT id FROM access_grant ORDER BY id")] == ["g2", "g3"]


def test_the_orphan_sweep_removes_grants_of_a_gone_automation_only(conn):
    conn.execute("CREATE TABLE automation (id TEXT PRIMARY KEY, user_id TEXT)")
    conn.execute("CREATE TABLE access_grant (id TEXT PRIMARY KEY, resource_type TEXT, resource_id TEXT)")
    conn.execute("INSERT INTO automation VALUES ('a-live', 'u1')")
    conn.execute(
        "INSERT INTO access_grant VALUES ('g1', 'automation', 'a-gone'), ('g2', 'automation', 'a-live'),"
        " ('g3', 'note', 'a-gone')"
    )
    conn.commit()

    retention.clean_comment_orphans(conn)

    assert [r[0] for r in conn.execute("SELECT id FROM access_grant ORDER BY id")] == ["g2", "g3"]


def test_the_run_checks_the_0135_delete_rights_with_a_restricted_role(conn):
    for ddl in (
        "CREATE TABLE resource_tag (id TEXT PRIMARY KEY, resource_type TEXT, resource_id TEXT, tag_id TEXT,"
        " user_id TEXT, created_at BIGINT)",
        "CREATE TABLE folder_view_state (user_id TEXT, folder_id TEXT, state JSON)",
        "CREATE TABLE skill (id TEXT PRIMARY KEY, user_id TEXT)",
    ):
        conn.execute(ddl)
    schema = conn.execute("SELECT current_schema()").fetchone()[0]
    role = "jr_" + uuid.uuid4().hex[:8]
    conn.execute(f"CREATE ROLE {role} LOGIN PASSWORD 'jr'")
    conn.execute(f"GRANT USAGE ON SCHEMA {schema} TO {role}")
    conn.execute(f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO {role}")
    conn.commit()
    import psycopg
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    info = {**conninfo_to_dict(URL), "user": role, "password": "jr", "options": f"-c search_path={schema}"}
    try:
        with psycopg.connect(make_conninfo(**info)) as jr, jr.cursor() as cur:
            missing = run.missing_write_privileges(cur)
            assert ("DELETE", "resource_tag") in missing
            assert ("DELETE", "folder_view_state") in missing
            conn.execute(f"GRANT DELETE ON resource_tag, folder_view_state TO {role}")
            conn.execute(f"GRANT UPDATE ON skill TO {role}")
            conn.commit()
            assert run.missing_write_privileges(cur) == []
    finally:
        conn.rollback()
        conn.execute(f"DROP OWNED BY {role}")
        conn.execute(f"DROP ROLE {role}")
        conn.commit()
