"""The reference scans, anti-joins and limits against a real Postgres (see test_audit_pg.py for how to run)."""

import hashlib
import json
import re
import threading
import time

import pytest
from kdkp_seeder.janitor import config, db, files, governance, retention, run, users, vectors

from tests.seeder.janitor.support import DAY, FILE_ID, URL

pytestmark = pytest.mark.skipif(not URL, reason="JANITOR_TEST_DATABASE_URL is not set")

NAME = "a" * 24 + "0123456789abcdef"  # 40 characters, a collection name (sha256-like)
OTHER = "b" * 40
LOOSE = "7d1c2b3a-4e5f-4a6b-8c7d-9e0f1a2b3c4d"  # a file nothing references
KB = "3f1c0a5e-7c4b-4b0e-8b7a-0c2d1e4f5a69"


def _candidates(conn, *names):
    cur = conn.cursor()
    cur.execute("CREATE TEMP TABLE candidate_collection (name text PRIMARY KEY) ON COMMIT DROP")
    cur.executemany("INSERT INTO candidate_collection VALUES (%s)", [(n,) for n in names])
    return cur


@pytest.fixture
def small_pieces(monkeypatch):
    """Pieces of 100 bytes; the overlap is then only what the longest id searched for needs."""
    monkeypatch.setattr(db, "CHUNK_BYTES", 100)
    monkeypatch.setattr(db, "CHUNK_OVERLAP", 0)


def _straddling(token: str, prefix: str = "x") -> str:
    """A value with `token` after 290 times `prefix` and a space: with an ASCII prefix from byte 291 (0-based), across
    the start of the piece at byte 300 (small_pieces), so found only in the piece before it, through the overlap."""
    return prefix * 290 + " " + token + " " + "y" * 300


@pytest.mark.parametrize("prefix", ["x", "ä", "€", "😀"])
def test_a_token_across_a_piece_boundary_still_counts(conn, small_pieces, prefix):
    conn.execute("CREATE TABLE note (id TEXT PRIMARY KEY, data TEXT)")
    # Characters of 1 to 4 bytes before the token: pieces are cut as bytes, at the nearest character boundary.
    conn.execute("INSERT INTO note VALUES ('n1', %s)", (_straddling(NAME, prefix),))
    cur = _candidates(conn, NAME, OTHER)

    db.prune_referenced(cur, "candidate_collection", "name", db.NAME_TOKENS, db.COLLECTION_SKIP_TABLES)

    assert cur.execute("SELECT name FROM candidate_collection").fetchall() == [(OTHER,)]


def test_an_uppercase_file_id_across_a_piece_boundary_keeps_the_file(conn, small_pieces):
    conn.execute("INSERT INTO \"user\" VALUES ('u1', 'U', 'u@x')")
    conn.execute("INSERT INTO file VALUES (%s, 'u1', 'a.pdf', 0), (%s, 'u1', 'b.pdf', 0)", (FILE_ID, LOOSE))
    conn.execute("CREATE TABLE note (id TEXT PRIMARY KEY, data JSON)")
    conn.execute("INSERT INTO note VALUES ('n1', %s)", ('{"x": "' + _straddling(FILE_ID.upper()) + '"}',))
    conn.commit()

    rows = files.find_dangling(conn, min_age_hours=0)

    assert rows == [(LOOSE, 0, "u1")]  # id, created_at, owner: the file name stays in the database


def test_extracted_text_in_file_data_is_no_reference(conn, monkeypatch):
    monkeypatch.setattr(config, "VECTOR_RECHECK_SECONDS", 0)
    conn.execute("ALTER TABLE file ADD COLUMN data JSON, ADD COLUMN meta JSON")
    conn.execute("INSERT INTO \"user\" VALUES ('u1', 'U', 'u@x')")
    # The document's text happens to contain both names; only meta is a reference.
    conn.execute(
        "INSERT INTO file VALUES ('f1', 'u1', 'a.pdf', 0, %s, %s)",
        ('{"content": "' + NAME + " " + OTHER + '"}', '{"collection_name": "' + NAME + '"}'),
    )
    conn.cursor().executemany("INSERT INTO document_chunk VALUES (%s, %s, '{}')", [("1", NAME), ("2", OTHER)])
    conn.commit()

    assert vectors.orphaned_collections(conn) == {OTHER}


def test_rows_without_an_owner_or_file_id_are_not_orphans(conn, monkeypatch):
    monkeypatch.setattr(config, "VECTOR_RECHECK_SECONDS", 0)
    conn.execute("INSERT INTO \"user\" VALUES ('alive', 'A', 'a@x')")
    conn.execute("INSERT INTO file VALUES ('f-live', 'alive', 'a.pdf', 0)")
    conn.execute("INSERT INTO knowledge VALUES (%s, 'alive', 'KB')", (KB,))
    conn.execute("INSERT INTO memory VALUES ('m-null', NULL, 'x'), ('m-gone', 'gone', 'y')")
    conn.cursor().executemany(
        "INSERT INTO document_chunk VALUES (%s, %s, %s)",
        [
            ("1", KB, '{"file_id": null}'),
            ("2", KB, '{"file_id": "f-gone"}'),
            ("3", KB, '{"other": 1}'),
            # The shared knowledge-bases collection: one row per knowledge base, id = the knowledge base's id.
            (KB, db.KNOWLEDGE_BASES_COLLECTION, "{}"),
            ("kb-gone", db.KNOWLEDGE_BASES_COLLECTION, "{}"),
        ],
    )
    conn.commit()

    users.clean_memories(conn)
    vectors.clean_vectors(conn)

    assert conn.execute("SELECT id FROM memory").fetchall() == [("m-null",)]
    assert conn.execute("SELECT id FROM document_chunk ORDER BY id").fetchall() == [("1",), ("3",), (KB,)]


def test_mentions_finds_ids_across_pieces_whatever_their_length(conn, small_pieces):
    from psycopg import sql

    long_id = "model-" + "z" * 294  # 300 characters: longer than any fixed overlap
    conn.execute("CREATE TABLE note (id TEXT PRIMARY KEY, user_id TEXT, data TEXT)")
    conn.execute(
        "INSERT INTO note VALUES ('n1', 'u1', %s), ('n2', 'u2', %s)",
        (_straddling("tool-12345678"), _straddling(long_id)),
    )
    cur = conn.cursor()
    ids = ["tool-12345678", long_id, "prompt-zzzzzzzz"]

    assert db.mentions(cur, ids, "note", "data") == {"tool-12345678", long_id}
    assert db.mentions(cur, ids, "note", "data", sql.SQL("note.user_id = 'u2'")) == {long_id}


def test_a_knowledge_base_of_a_live_owner_protects_what_it_names(conn):
    conn.execute("ALTER TABLE knowledge ADD COLUMN data JSON, ADD COLUMN meta JSON")
    conn.execute("CREATE TABLE knowledge_file (knowledge_id TEXT, file_id TEXT)")
    conn.execute("INSERT INTO \"user\" VALUES ('alive', 'A', 'a@x')")
    conn.execute(
        "INSERT INTO knowledge VALUES ('kb-live', 'alive', 'KB', %s, %s), ('kb-orphan', 'gone', 'KB', %s, NULL)",
        ('{"file_ids": ["' + FILE_ID + '"]}', '{"model": "model-in-meta"}', '{"file_ids": ["' + LOOSE + '"]}'),
    )
    conn.execute("INSERT INTO knowledge_file VALUES ('kb-live', 'linked-file-1')")
    columns = users._table_columns(conn)
    ids = [FILE_ID, LOOSE, "linked-file-1", "model-in-meta"]

    protected = users._kb_protected_ids(conn.cursor(), ids, columns["knowledge"])

    assert protected == {FILE_ID, "linked-file-1", "model-in-meta"}  # every column counts, not only data


def test_governance_rows_of_deleted_knowledge_bases_and_users_are_removed(conn):
    conn.execute("CREATE TABLE bebbi_bot_gov_declaration (knowledge_id TEXT)")
    conn.execute("CREATE TABLE bebbi_bot_gov_user_org (user_id TEXT)")
    conn.execute("CREATE TABLE bebbi_bot_gov_role_request (id TEXT, user_id TEXT)")
    conn.execute("INSERT INTO \"user\" VALUES ('alive', 'A', 'a@x')")
    conn.execute("INSERT INTO knowledge VALUES (%s, 'alive', 'KB')", (KB,))
    conn.execute("INSERT INTO bebbi_bot_gov_declaration VALUES (%s), ('kb-gone'), (NULL)", (KB,))
    conn.execute("INSERT INTO bebbi_bot_gov_user_org VALUES ('alive'), ('gone'), (NULL)")
    conn.execute("INSERT INTO bebbi_bot_gov_role_request VALUES ('r1', 'alive'), ('r2', 'gone')")
    conn.commit()

    governance.governance_cleanup(conn)

    assert conn.execute("SELECT knowledge_id FROM bebbi_bot_gov_declaration ORDER BY 1").fetchall() == [(KB,), (None,)]
    assert conn.execute("SELECT user_id FROM bebbi_bot_gov_user_org ORDER BY 1").fetchall() == [("alive",), (None,)]
    assert conn.execute("SELECT id FROM bebbi_bot_gov_role_request").fetchall() == [("r1",)]


def test_the_report_counts_everything_and_details_the_first_rows(conn, capsys, monkeypatch):
    conn.execute("CREATE TABLE note (id TEXT PRIMARY KEY, user_id TEXT, title TEXT, created_at BIGINT, data TEXT)")
    conn.execute("CREATE TABLE prompt (id TEXT PRIMARY KEY, user_id TEXT, command TEXT, created_at BIGINT)")
    conn.cursor().executemany(
        "INSERT INTO note VALUES (%s, 'gone', %s, %s, '')", [(f"note-{i:04d}", f"N{i}", i) for i in range(25)]
    )
    conn.execute("INSERT INTO prompt VALUES ('prompt-0001', 'gone', '/p', 0)")
    conn.execute("INSERT INTO chat VALUES ('c1', 'alive', 'see note-0000', 0, '{}')")
    conn.commit()
    calls = []
    real = users._references
    monkeypatch.setattr(users, "_references", lambda cur, ids: calls.append(ids) or real(cur, ids))

    users.report_deleted_user_data(conn)

    out = capsys.readouterr().out
    lines = {line.split()[2]: line for line in out.splitlines() if line.startswith("report:   note ")}
    assert "report: note: 25 row(s) of 1 deleted user(s)" in out
    assert len(lines) == users.REPORT_DETAIL_LIMIT
    assert "report:   ... 5 more" in out
    assert lines["note-0000"].endswith("referenced by: chat.title")
    assert lines["note-0001"].endswith("referenced by: nothing")
    assert "report:   prompt prompt-0001 created ? owner gone | not shared | referenced by: nothing" in out
    assert "'N0'" not in out and "/p" not in out  # no title, no command
    assert "note-0019" in lines and "note-0020" not in lines  # the oldest rows
    assert len(calls) == 1 and "prompt-0001" in calls[0] and "note-0000" in calls[0]  # one lookup for all tables


def test_a_timed_out_reference_lookup_still_reports_the_rows(conn, capsys, monkeypatch):
    conn.execute("CREATE TABLE note (id TEXT PRIMARY KEY, user_id TEXT, title TEXT, created_at BIGINT)")
    conn.execute("INSERT INTO note VALUES ('note-0001', 'gone', 'N', 0)")
    conn.commit()

    def cancel(cur, ids):
        cur.execute("SET LOCAL statement_timeout = '1ms'")
        cur.execute("SELECT pg_sleep(1)")

    monkeypatch.setattr(users, "_references", cancel)

    assert users.report_deleted_user_data(conn) == 1

    out = capsys.readouterr().out
    assert "ERROR report: reference lookup stopped (canceling statement due to statement timeout)" in out
    assert "report:   note note-0001 created ? owner gone | not shared | referenced by: ?" in out


def test_resources_a_live_knowledge_base_uses_are_kept(conn):
    conn.execute("ALTER TABLE knowledge ADD COLUMN data JSON")
    conn.execute("CREATE TABLE knowledge_file (knowledge_id TEXT, file_id TEXT)")
    conn.execute("CREATE TABLE note (id TEXT PRIMARY KEY, user_id TEXT, title TEXT)")
    conn.execute("INSERT INTO \"user\" VALUES ('alive', 'A', 'a@x')")
    conn.execute("INSERT INTO knowledge VALUES ('kb-live', 'alive', 'KB', %s)", ('{"notes": ["note-used-1"]}',))
    conn.execute("INSERT INTO note VALUES ('note-used-1', 'gone', 'U'), ('note-free-1', 'gone', 'F')")
    columns = users._table_columns(conn)

    rows, protected = users._orphaned_resources(conn, "note", columns["note"], columns["knowledge"])

    # id, seeder key, owner: the title stays in the database
    assert sorted(rows) == [("note-free-1", "note-free-1", "gone"), ("note-used-1", "note-used-1", "gone")]
    assert protected == {"note-used-1"}


def test_the_vector_step_leaves_no_transaction_open_without_pgvector(conn):
    from psycopg.pq import TransactionStatus

    conn.execute("DROP TABLE document_chunk")
    conn.commit()

    vectors.clean_vectors(conn)

    assert conn.info.transaction_status == TransactionStatus.IDLE


def _chat(conn, chat_id, meta: str, updated: int):
    conn.execute("INSERT INTO chat VALUES (%s, 'u1', %s, %s, %s)", (chat_id, chat_id, updated, meta))


def _internal_child(parent: str) -> str:
    """The meta of an internal chat whose flag and parent id lie far past the first piece (with small_pieces)."""
    return '{"pad": "' + "x" * 1000 + '", "internal": true, "parent_chat_id": "' + parent + '"}'


@pytest.fixture
def chats(conn, retention_on):
    conn.execute("INSERT INTO \"user\" VALUES ('u1', 'U', 'u1@test.local')")
    conn.execute(retention.TEMP_DDL["bebbi_bot_gov_event"].replace("CREATE TEMP TABLE", "CREATE TABLE"))
    return conn


def _notice(conn, now, *chat_ids):
    for chat_id in chat_ids:
        conn.execute(
            "INSERT INTO bebbi_bot_retention_notice SELECT id, user_id, updated_at, %s FROM chat WHERE id = %s",
            (now - 20 * DAY, chat_id),
        )


def test_a_meta_larger_than_one_piece_is_read_in_pieces(chats, small_pieces):
    conn, now = chats, int(time.time())
    old = now - 400 * DAY
    _chat(conn, "parent", "{}", old)
    _chat(conn, "child", _internal_child("parent"), old)
    _chat(conn, "big-visible", '{"pad": "' + "x" * 1000 + '"}', old)
    # An old internal chat of a parent still in use stays with it.
    _chat(conn, "active", "{}", now)
    _chat(conn, "active-child", _internal_child("active"), old)
    conn.commit()

    due = retention.find_notices_due(conn, now)

    assert sorted(c[0] for c in due["u1"].items) == ["big-visible", "parent"]  # internal chats are never listed
    _notice(conn, now, "parent", "big-visible")
    conn.commit()

    retention.delete_expired_chats(conn, now)

    # The child went with its parent; the active parent's child stays.
    assert conn.execute("SELECT id FROM chat ORDER BY id").fetchall() == [("active",), ("active-child",)]


@pytest.mark.slow
def test_a_meta_too_large_for_one_regex_is_read_in_pieces(chats):
    # The same with the real piece size and a meta of 270M characters, flag and parent id at its end: one regex over it
    # needs 1.08 GB and Postgres refuses (invalid memory alloc request size).
    conn, now = chats, int(time.time())
    old = now - 400 * DAY
    _chat(conn, "parent", "{}", old)
    conn.execute(
        "INSERT INTO chat VALUES ('child', 'u1', 'child', %s,"
        """ ('{"pad": "' || repeat('x', 270000000) || '", "internal": true, "parent_chat_id": "parent"}')::json)""",
        (old,),
    )
    conn.commit()
    with pytest.raises(Exception, match="invalid memory alloc request size"):
        conn.execute("SELECT count(*) FROM chat WHERE meta::text ~ '\"internal\": true'")
    conn.rollback()
    _notice(conn, now, "parent")
    conn.commit()

    retention.delete_expired_chats(conn, now)

    assert conn.execute("SELECT id FROM chat").fetchall() == []


def test_the_tags_of_a_meta_too_large_to_read_stay(chats):
    conn, now = chats, int(time.time())
    old = now - 400 * DAY
    big = json.dumps({"tags": ["kept"], "pad": "x" * (retention.TAGS_MAX_BYTES + 1)})
    _chat(conn, "big", big, old)
    _chat(conn, "small", json.dumps({"tags": ["gone"]}), old)
    conn.execute("INSERT INTO tag VALUES ('kept', 'u1', 'Kept'), ('gone', 'u1', 'Gone')")
    _notice(conn, now, "big", "small")
    conn.commit()

    retention.delete_expired_chats(conn, now)

    assert conn.execute("SELECT id FROM chat").fetchall() == []
    assert conn.execute("SELECT id FROM tag").fetchall() == [("kept",)]


def test_session_limits_are_set(conn, monkeypatch):
    monkeypatch.setattr(config, "STATEMENT_TIMEOUT", "7min")

    run.session_limits(conn)

    assert conn.execute("SHOW statement_timeout").fetchone() == ("7min",)
    assert conn.execute("SHOW lock_timeout").fetchone() == ("10s",)
    assert conn.execute("SHOW idle_in_transaction_session_timeout").fetchone() == ("30min",)
    assert conn.execute("SHOW application_name").fetchone() == ("bebbi-janitor",)
    assert conn.execute("SHOW jit").fetchone() == ("off",)


def test_a_run_keeps_its_limits_for_every_step(conn, monkeypatch):
    monkeypatch.setattr(config, "STATEMENT_TIMEOUT", "7min")
    monkeypatch.setattr(run, "implausible", lambda conn: None)
    seen = []

    def steps(conn):
        conn.rollback()  # a step failing before: the limits were committed, not part of its transaction
        seen.extend(conn.execute("SHOW statement_timeout").fetchone() + conn.execute("SHOW jit").fetchone())
        return 0

    monkeypatch.setattr(run, "run_steps", steps)

    assert run._session(conn) == 0
    assert seen == ["7min", "off"]


@pytest.mark.slow
def test_a_value_too_large_for_one_regex_is_scanned(conn):
    # 300M characters: one regex over it needs 1.2 GB and Postgres refuses (invalid memory alloc request size).
    conn.execute("CREATE TABLE note (id TEXT PRIMARY KEY, data TEXT)")
    conn.execute("INSERT INTO note VALUES ('n1', repeat('x ', 150000000) || %s)", (" " + NAME,))
    conn.commit()
    with pytest.raises(Exception, match="invalid memory alloc request size"):
        conn.execute(r"SELECT count(*) FROM note WHERE data ~* '[0-9A-Za-z_-]{32,}'")
    conn.rollback()
    cur = _candidates(conn, NAME, OTHER)

    db.prune_referenced(cur, "candidate_collection", "name", db.NAME_TOKENS, db.COLLECTION_SKIP_TABLES)

    assert cur.execute("SELECT name FROM candidate_collection").fetchall() == [(OTHER,)]


def _uuid_chain(offset: int, segments: int) -> str:
    """`offset` characters, then uuids chained by "-" so that each one's last 8 hex digits start the next: every 28
    characters a uuid-shaped string starts, and a regex scanning from the chain's start takes every other one."""
    digits = "".join(hashlib.sha256(str(i).encode()).hexdigest() for i in range(20))
    take = iter(digits)

    def hexes(n):
        return "".join(next(take) for _ in range(n))

    chain = "-".join([hexes(8), hexes(4), hexes(4), hexes(4), hexes(12)])
    for _ in range(segments):
        chain += "-" + "-".join([hexes(4), hexes(4), hexes(4), hexes(12)])
    return "q" * offset + chain + " " + "z" * 100


def test_a_uuid_in_a_chain_across_a_piece_start_counts(conn, small_pieces):
    # The chain starts at 4: a scan of the whole value finds uuids at 4, 60, 116, 172, 228. The piece starting at 200
    # starts on the uuid-shaped string at 200 (the other half of the chain), which hides the one at 228, and the piece
    # before ends at 236, before it ends. Only the uuid's head (UUID_TOKENS) finds it.
    value = _uuid_chain(4, 10)
    whole = [m.start() for m in re.finditer(db.UUID_RE, value)]
    assert whole[:5] == [4, 60, 116, 172, 228]
    target = value[228:264]
    conn.execute("CREATE TABLE note (id TEXT PRIMARY KEY, data TEXT)")
    conn.execute("INSERT INTO note VALUES ('n1', %s)", (value,))
    cur = conn.cursor()
    cur.execute("CREATE TEMP TABLE candidate_file (id text PRIMARY KEY) ON COMMIT DROP")
    cur.executemany("INSERT INTO candidate_file VALUES (%s)", [(target,), (LOOSE,)])

    db.prune_referenced(cur, "candidate_file", "id", db.UUID_TOKENS, db.FILE_SKIP_TABLES)

    assert cur.execute("SELECT id FROM candidate_file").fetchall() == [(LOOSE,)]


def _meta_across(*members: str) -> str:
    """A meta whose members ('"key": value' JSON text) each start 6 characters before a piece boundary (100, 200, ...
    with small_pieces): found only through the pieces' overlap (retention.MATCH_MAX)."""
    text = "{"
    for i, member in enumerate(members):
        pad = f'"p{i}": "'
        fill = 100 * (i + 1) - 6 - len(text) - len(pad) - len('", ')
        text += pad + "x" * fill + '", '
        assert len(text) == 100 * (i + 1) - 6
        text += member + ", "
    return text + '"end": 1}'


def test_flags_and_parent_ids_across_a_piece_boundary_count(chats, small_pieces):
    conn, now = chats, int(time.time())
    old = now - 400 * DAY
    _chat(conn, "parent", "{}", old)
    _chat(conn, "child", _meta_across('"internal": true', '"parent_chat_id": "parent"'), now)
    # Note chats are internal too, but users see them: listed and deleted like any other chat.
    _chat(conn, "note-big", _meta_across('"internal": true', '"type": "note"'), old)
    _chat(conn, "note-small", '{"internal": true, "type": "note"}', old)
    conn.commit()

    due = retention.find_notices_due(conn, now)

    assert sorted(c[0] for c in due["u1"].items) == ["note-big", "note-small", "parent"]
    _notice(conn, now, "parent", "note-big", "note-small")
    conn.commit()

    retention.delete_expired_chats(conn, now)

    assert conn.execute("SELECT id FROM chat").fetchall() == []  # the child (still in use) went with its parent


def test_an_internal_chat_goes_only_with_a_parent_of_its_own_owner(chats):
    conn, now = chats, int(time.time())
    old = now - 400 * DAY
    conn.execute("INSERT INTO \"user\" VALUES ('u2', 'V', 'u2@test.local')")
    _chat(conn, "parent", "{}", old)
    meta = json.dumps({"internal": True, "parent_chat_id": "parent"})
    # Another user's chat (an import) naming u1's chat as its parent; in use, so it would only go as a child.
    conn.execute("INSERT INTO chat VALUES ('foreign', 'u2', 'F', %s, %s)", (now, meta))
    _chat(conn, "own", meta, now)
    _notice(conn, now, "parent")
    conn.commit()

    retention.delete_expired_chats(conn, now)

    assert conn.execute("SELECT id FROM chat").fetchall() == [("foreign",)]


def test_only_meta_s_own_members_make_a_chat_internal(chats):
    conn, now = chats, int(time.time())
    old = now - 400 * DAY
    # Open WebUI reads meta's own "internal": a nested one, or one inside a string, is no flag.
    _chat(conn, "nested", json.dumps({"x": {"internal": True, "parent_chat_id": "gone"}}), old)
    _chat(conn, "in-text", json.dumps({"title": '"internal": true'}), old)
    _chat(conn, "flagged", json.dumps({"internal": True, "parent_chat_id": "gone"}), old)
    # Postgres stores a \u0000 or a lone surrogate escape but refuses json operators on it: such a meta is searched
    # as text. A valid pair (an emoji as json.dumps writes it) is read the same way.
    _chat(conn, "nul", '{"x": "\\u0000", "internal": true, "parent_chat_id": "gone"}', old)
    _chat(conn, "lone", '{"x": "\\ud800", "internal": true, "parent_chat_id": "gone"}', old)
    _chat(conn, "lone-visible", '{"x": "\\uDC00"}', old)
    _chat(conn, "emoji", json.dumps({"tags": ["\U0001f600"]}), old)
    conn.commit()

    due = retention.find_notices_due(conn, now)

    assert sorted(c[0] for c in due["u1"].items) == ["emoji", "in-text", "lone-visible", "nested"]
    retention.delete_expired_chats(conn, now)  # internal chats whose parent is gone go on their own

    assert [r[0] for r in conn.execute("SELECT id FROM chat ORDER BY id")] == [
        "emoji",
        "in-text",
        "lone-visible",
        "nested",
    ]


def test_a_chat_moved_to_another_parent_while_it_is_locked_stays(chats):
    import psycopg

    conn = chats
    now = int(time.time())
    child_of = {"internal": True, "parent_chat_id": "parent"}
    _chat(conn, "parent", "{}", now - 400 * DAY)
    _chat(conn, "other", "{}", now)
    _chat(conn, "moved", json.dumps(child_of), now)
    _chat(conn, "kept", json.dumps(child_of), now)
    conn.commit()
    schema = conn.execute("SELECT current_schema()").fetchone()[0]
    found = []
    with psycopg.connect(URL) as writer, psycopg.connect(URL, autocommit=True) as watcher:
        writer.execute(f"SET search_path TO {schema}")
        # Open WebUI moves a child (row locked, not committed yet) while the janitor collects the parent's children.
        writer.execute(
            "UPDATE chat SET meta = %s WHERE id = 'moved'", (json.dumps({**child_of, "parent_chat_id": "other"}),)
        )
        janitor = threading.Thread(target=lambda: found.append(retention._children(conn.cursor(), [("parent", "u1")])))
        janitor.start()
        for _ in range(200):
            row = watcher.execute(
                "SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", (conn.info.backend_pid,)
            ).fetchone()
            if row and row[0] == "Lock":
                break
            time.sleep(0.05)
        else:
            pytest.fail("the janitor never waited for the row lock")
        writer.commit()
        janitor.join(10)

    assert [[r[0] for r in rows] for rows in found] == [["kept"]]
