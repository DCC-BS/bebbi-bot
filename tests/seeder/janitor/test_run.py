"""The janitor run: plausibility gate before any step, and one failing step does not skip the others."""

import contextlib
from unittest import mock

from kdkp_seeder.janitor import run


class Cursor:
    def __init__(self, counts, unreadable=(), undeletable=()):
        self.counts, self.last, self.unreadable, self.undeletable = counts, None, unreadable, undeletable
        self.privilege = None

    def fetchall(self):
        assert "has_table_privilege" in self.last
        if "relname = ANY" in self.last:  # the write-right check: only the tables asked about
            return [(t,) for t in self.undeletable if t in self.asked and self.privilege == "DELETE"]
        return [(t,) for t in self.unreadable]

    def execute(self, query, *a):
        self.last = query
        if a and len(a[0]) == 2:
            self.asked, self.privilege = a[0]
        return self

    def fetchone(self):
        if "advisory" in self.last:
            return (True,)
        return (self.counts["user" if '"user"' in self.last else "file"],)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Conn:
    def __init__(self, users=3, files=5, unreadable=(), undeletable=()):
        self.cur = Cursor({"user": users, "file": files}, unreadable, undeletable)
        self.rolled_back = 0
        self.closed = self.broken = False

    def cursor(self):
        return self.cur

    def execute(self, query, *a):
        return self.cur.execute(query)

    def commit(self):
        pass

    def rollback(self):
        self.rolled_back += 1

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_implausible_when_users_or_files_are_missing():
    assert run.implausible(Conn()) == ""
    assert "user" in run.implausible(Conn(users=0))
    assert "file" in run.implausible(Conn(files=0))


def test_implausible_when_the_role_cannot_read_a_table():
    # information_schema hides such a table, so the reference scans would miss what it references.
    assert "cannot read table(s) note" in run.implausible(Conn(unreadable=["note"]))


def test_implausible_when_the_role_cannot_delete_from_a_0130_table():
    # Without the grant every retention batch and the deleted-user transaction would roll back.
    reason = run.implausible(Conn(undeletable=["comment", "auth_session"]))

    assert "GRANT DELETE ON comment, auth_session TO" in reason


@contextlib.contextmanager
def janitor(conn, **steps):
    names = ("enforce_models", "clean_deleted_users", "clean_chats", "clean_comment_orphans")
    names += ("clean_note_chat_orphans", "clean_governance")
    names += ("clean_files",)
    names += ("clean_memories", "clean_vectors", "clean_s3", "report_deleted_user_data", "prune_audit")
    patches = [mock.patch.object(run, n, steps.get(n, mock.Mock(return_value=0))) for n in names]
    patches += [
        mock.patch.object(run, "KEY", "k"),
        mock.patch.object(run.config, "DATABASE_URL", "postgresql://x"),
        mock.patch.object(run, "wait_health", return_value=True),
        mock.patch("psycopg.connect", return_value=conn),
    ]
    with contextlib.ExitStack() as stack:
        entered = [stack.enter_context(p) for p in patches]
        yield dict(zip(names, entered[: len(names)], strict=True))


def test_empty_user_table_stops_the_run_before_any_step():
    with janitor(Conn(users=0)) as m:
        assert run.main() == 1
    assert not any(step.called for step in m.values())


def test_a_failing_model_policy_does_not_skip_the_cleanup():
    conn = Conn()
    with janitor(conn, enforce_models=mock.Mock(side_effect=RuntimeError("HTTP 502"))) as m:
        assert run.main() == 1
    assert m["clean_files"].called and m["clean_s3"].called and m["report_deleted_user_data"].called
    assert conn.rolled_back == 1


def test_a_live_run_without_an_audit_log_deletes_nothing():
    conn = Conn()
    with (
        janitor(conn) as m,
        mock.patch.object(run.config, "DRY_RUN", False),
        mock.patch.object(run, "ensure_audit_table", side_effect=RuntimeError("permission denied for schema")),
    ):
        assert run.main() == 1
    assert not any(step.called for step in m.values())


def test_a_dry_run_does_not_create_the_audit_log():
    with (
        janitor(Conn()) as m,
        mock.patch.object(run.config, "DRY_RUN", True),
        mock.patch.object(run, "ensure_audit_table") as ensure,
    ):
        assert run.main() == 0
    assert not ensure.called and m["clean_files"].called


def test_a_lost_connection_ends_the_run_instead_of_failing_every_step():
    conn = Conn()

    def drop(_conn):
        conn.broken = True
        raise RuntimeError("terminating connection due to idle-in-transaction timeout")

    failing = mock.Mock(side_effect=drop)
    failing.__name__ = "clean_files"
    with janitor(conn, clean_files=failing) as m:
        assert run.main() == 1
    assert not m["clean_memories"].called and not m["prune_audit"].called
    assert conn.rolled_back == 0


def test_a_bad_statement_timeout_stops_before_connecting():
    with mock.patch.object(run.config, "STATEMENT_TIMEOUT", "15 minutes"), janitor(Conn()) as m:
        assert run.main() == 1
    assert not any(step.called for step in m.values())


def test_a_connection_lost_unnoticed_still_ends_the_run_cleanly(capsys):
    import psycopg

    conn = Conn()

    def rollback():
        raise psycopg.OperationalError("server closed the connection unexpectedly")

    conn.rollback = rollback
    failing = mock.Mock(side_effect=RuntimeError("SSL SYSCALL error"))
    failing.__name__ = "clean_chats"
    with janitor(conn, clean_chats=failing) as m:
        assert run.main() == 1
    assert not m["clean_files"].called
    assert "ERROR janitor: database connection lost (OperationalError" in capsys.readouterr().out


def test_a_statement_timeout_outside_the_steps_is_no_lost_connection(capsys):
    import psycopg

    conn = Conn()
    with janitor(conn) as m, mock.patch.object(run, "implausible", side_effect=psycopg.errors.QueryCanceled("timeout")):
        assert run.main() == 1
    assert not any(step.called for step in m.values())
    out = capsys.readouterr().out
    assert "ERROR janitor: QueryCanceled: timeout; nothing is done" in out and "connection lost" not in out
    assert conn.rolled_back == 1


def test_no_connection_is_reported_as_such(capsys):
    import psycopg

    with janitor(Conn()) as m, mock.patch("psycopg.connect", side_effect=psycopg.OperationalError("password failed")):
        assert run.main() == 1
    assert not any(step.called for step in m.values())
    assert (
        "ERROR janitor: cannot connect to the database (OperationalError: password failed)" in capsys.readouterr().out
    )


def test_a_connection_lost_while_creating_the_audit_log_is_reported_as_lost(capsys):
    import psycopg

    conn = Conn()

    def lose(_conn):
        conn.broken = True
        raise psycopg.errors.IdleInTransactionSessionTimeout("terminating connection")

    with (
        janitor(conn),
        mock.patch.object(run.config, "DRY_RUN", False),
        mock.patch.object(run, "ensure_audit_table", lose),
    ):
        assert run.main() == 1
    assert "ERROR janitor: database connection lost (IdleInTransactionSessionTimeout" in capsys.readouterr().out
