"""Daily Open WebUI housekeeping, run by a Kubernetes CronJob from the seeder image.

Steps in the order main() runs them:
1. Model policy: user-created workspace models may only enable the capabilities and
   builtin tools allowed below, and no default features.
2. Data of deleted users that Open WebUI leaves behind.
3. Chat retention (RETENTION_DAYS, off by default): chats unused for a year are deleted,
   after the owner was warned by email; old feedback rows (chat snapshots) go too.
4. Governance manager (docs/governance.md): reminders to knowledge base owners, the duties
   mail for role requests, a weekly report to DCC, and rows of deleted knowledge bases/users.
5. Dangling files: delete uploaded and generated files that nothing references any
   more (deleted chats, temporary chats, abandoned uploads). Candidates are found in
   Postgres; deletion goes through DELETE /api/v1/files/{id}, which also removes the
   S3 object and the file's vector collection.
6. Memories of deleted users (Open WebUI keeps them when a user is deleted).
7. Orphaned embeddings in pgvector: collections and chunks whose file, user or
   knowledge base is gone, and unreferenced web search / URL collections.
8. Orphaned S3 objects: uploads whose file row is gone.
9. Report of what deleted users still own.
10. Audit log: rows older than AUDIT_RETENTION_DAYS are pruned.

Every deletion is written to the audit log bebbi_bot_janitor_audit (audit.py); a live run that cannot create or
find that table deletes nothing.

DRY_RUN=true (the default) only logs what would change. See seeder/README.md.

Before any step the run checks that the database looks like a live Open WebUI (users and files exist): the steps
read "the owner row is gone" as "safe to delete", so an empty or half-restored table would make everything look
orphaned.
"""

import sys

from kdkp_seeder.janitor import config
from kdkp_seeder.janitor.audit import ensure_audit_table, prune_audit
from kdkp_seeder.janitor.db import pg_conninfo
from kdkp_seeder.janitor.files import clean_files
from kdkp_seeder.janitor.governance import clean_governance
from kdkp_seeder.janitor.models import enforce_models
from kdkp_seeder.janitor.retention import clean_chats, clean_comment_orphans, clean_note_chat_orphans
from kdkp_seeder.janitor.s3 import clean_s3
from kdkp_seeder.janitor.users import clean_deleted_users, clean_memories, report_deleted_user_data
from kdkp_seeder.janitor.vectors import clean_vectors
from kdkp_seeder.owui_api import KEY, wait_health

# Rights beyond SELECT the steps need on tables Open WebUI 0.13 added (README, "Database role"). A missing right
# would roll back every retention batch and the deleted-user transaction, so the run checks them up front.
WRITE_PRIVILEGES = (
    (
        "DELETE",
        (
            "chat_view_state",
            "comment",
            "comment_reaction",
            "notification",
            "auth_session",
            "resource_tag",
            "folder_view_state",
        ),
    ),
    ("UPDATE", ("skill",)),  # SELECT ... FOR UPDATE locks the skill before its comments are deleted
)


def missing_write_privileges(cur) -> list[tuple[str, str]]:
    """(privilege, table) the janitor's role lacks among WRITE_PRIVILEGES; tables an older Open WebUI lacks are skipped."""
    missing = []
    for privilege, tables in WRITE_PRIVILEGES:
        cur.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND c.relname = ANY(%s)"
            " AND NOT has_table_privilege(c.oid, %s) ORDER BY 1",
            (list(tables), privilege),
        )
        missing += [(privilege, r[0]) for r in cur.fetchall()]
    return missing


def implausible(conn) -> str:
    """Return why the database does not look like a live Open WebUI, or "" if it does.

    Also when the janitor's role cannot read every table: the reference scans see only the tables the role may
    read (information_schema hides the others), so a reference held in an unreadable table would count as none.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p')"
            " AND NOT has_table_privilege(c.oid, 'SELECT') ORDER BY 1"
        )
        unreadable = [r[0] for r in cur.fetchall()]
        if unreadable:
            return f"the janitor's role cannot read table(s) {', '.join(unreadable[:10])} (grant SELECT on every table)"
        missing = missing_write_privileges(cur)
        if missing:
            grants = "; ".join(
                f"GRANT {p} ON {', '.join(t for q, t in missing if q == p)} TO <janitor role>"
                for p in dict.fromkeys(p for p, _ in missing)
            )
            return f"the janitor's role lacks rights Open WebUI 0.13 needs ({grants})"
        for table, query in (("user", 'SELECT count(*) FROM "user"'), ("file", "SELECT count(*) FROM file")):
            cur.execute(query)
            row = cur.fetchone()
            if not row or not row[0]:
                return f"table {table} is empty"
    conn.commit()
    return ""


def session_limits(conn) -> None:
    """Name the session and bound every statement, lock wait and idle transaction of the run (config.py).

    An idle transaction over the limit ends the session; main() then stops the run. JIT is off: Postgres compiled
    every reference scan's statement (about 0.1s per column) because it cannot estimate how many pieces a value has,
    and none of the janitor's statements gains from it.
    """
    for name, value in (
        ("application_name", "bebbi-janitor"),
        ("statement_timeout", config.STATEMENT_TIMEOUT),
        ("lock_timeout", config.LOCK_TIMEOUT),
        ("idle_in_transaction_session_timeout", config.IDLE_IN_TRANSACTION_TIMEOUT),
        ("jit", "off"),
    ):
        conn.execute("SELECT set_config(%s, %s, false)", (name, value))
    conn.commit()


def main() -> int:
    if not KEY:
        print("ERROR OWUI_API_KEY is empty (set secrets.openwebuiAdminApiKey)", flush=True)
        return 1
    if not config.DATABASE_URL:
        print("ERROR neither JANITOR_DATABASE_URL nor DATABASE_URL is set", flush=True)
        return 1
    if error := config.statement_timeout_error():
        print(f"ERROR {error}", flush=True)
        return 1
    if not wait_health():
        print("ERROR open-webui not healthy within timeout", flush=True)
        return 1
    import psycopg

    print(f"janitor start{' (dry run, nothing is changed)' if config.DRY_RUN else ''}", flush=True)
    try:
        conn = psycopg.connect(pg_conninfo(config.DATABASE_URL))
    except psycopg.OperationalError as e:
        print(f"ERROR janitor: cannot connect to the database ({type(e).__name__}: {e})", flush=True)
        return 1
    try:
        with conn:
            return _session(conn)
    except ConnectionLost as e:
        # Postgres ended the session (IDLE_IN_TRANSACTION_TIMEOUT, a restart, the network): nothing more can run.
        cause = e.__cause__ or e
        print(
            f"ERROR janitor: database connection lost ({type(cause).__name__}: {cause});"
            " the remaining steps run next time",
            flush=True,
        )
        return 1


class ConnectionLost(Exception):
    """The database connection is gone; raised from the error that showed it (__cause__)."""


def _recover(conn, error: BaseException) -> None:
    """Roll back after `error`. Raises ConnectionLost if the connection is gone with it.

    Only the connection's state tells: a lost session can surface as an OperationalError, an InternalError
    (IdleInTransactionSessionTimeout) or anything a step wraps it in, while a statement or lock timeout is an
    OperationalError on a connection that still works.
    """
    if conn.closed or conn.broken:
        raise ConnectionLost from error
    try:
        conn.rollback()
    except Exception as e:  # the connection went away unnoticed: the rollback is the first to see it
        raise ConnectionLost from e


def _session(conn) -> int:
    """Everything that runs on the janitor's database session, after the checks that need none."""
    try:
        session_limits(conn)
        # One run at a time (a Job started by hand next to the scheduled one would send every mail twice).
        # Held by this session until it ends, across the steps' commits.
        row = conn.execute("SELECT pg_try_advisory_lock(hashtext('bebbi_bot_janitor'))").fetchone()
        conn.commit()
        if not (row and row[0]):
            print("janitor: another run is in progress, nothing done", flush=True)
            return 0
        reason = implausible(conn)
    except Exception as e:
        print(f"ERROR janitor: {type(e).__name__}: {e}; nothing is done", flush=True)
        _recover(conn, e)
        return 1
    if reason:
        print(f"ERROR janitor: {reason}; nothing is deleted (restore or migration in progress?)", flush=True)
        return 1
    if not config.DRY_RUN:
        try:
            ensure_audit_table(conn)
        except Exception as e:
            print(f"ERROR janitor: audit log not available ({type(e).__name__}: {e}); nothing is deleted", flush=True)
            _recover(conn, e)
            return 1
    return run_steps(conn)


def run_steps(conn) -> int:
    """Run every step; one failing step (an Open WebUI 5xx, a schema change) does not skip the others."""
    rc = 0
    # Order matters: chats before files (an expired chat's files are dangling in the
    # same run), files before the rest (their API delete also drops collections and
    # objects), then what is left behind.
    for step in (
        enforce_models,
        clean_deleted_users,
        clean_chats,
        clean_comment_orphans,
        clean_note_chat_orphans,
        clean_governance,
        clean_files,
        clean_memories,
        clean_vectors,
        clean_s3,
        report_deleted_user_data,
        prune_audit,
    ):
        try:
            rc |= step(conn)
        except Exception as e:
            print(f"ERROR {getattr(step, '__name__', repr(step))}: {type(e).__name__}: {e}", flush=True)
            _recover(conn, e)  # later steps cannot run without a connection; main() says so
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
