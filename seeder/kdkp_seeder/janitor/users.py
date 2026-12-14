"""What Open WebUI leaves behind of deleted users: memories, owned resources, rows, and the report."""

import time
import urllib.error
import urllib.parse

from kdkp_seeder.content import CONTENT_ROOT, declared_ids
from kdkp_seeder.janitor import config
from kdkp_seeder.janitor.audit import record, record_now
from kdkp_seeder.janitor.config import (
    _dry,
    capped_tag as _capped,
)
from kdkp_seeder.janitor.db import (
    COLLECTION_SKIP_TABLES,
    OWN_TABLE_PREFIX,
    ScanTimer,
    _text_columns,
    delete_resource_comments,
    mentions,
    owner_exists,
    owner_gone,
)
from kdkp_seeder.janitor.files import delete_file_api
from kdkp_seeder.owui_api import call


def clean_memories(conn) -> int:
    """Delete memory rows of users that no longer exist (user deletion leaves them). Returns 0."""
    from psycopg import sql

    gone = owner_gone("memory")
    with conn.cursor() as cur:
        cur.execute(sql.SQL("SELECT count(*) FROM memory WHERE {}").format(gone))
        row = cur.fetchone()
        count = row[0] if row else 0
        print(f"memories: {count} row(s) of deleted users{_dry() if count else ''}{_capped(count)}", flush=True)
        if count and not config.DRY_RUN:
            cur.execute(
                sql.SQL(
                    "DELETE FROM memory WHERE ctid IN (SELECT ctid FROM memory WHERE {} LIMIT %s) RETURNING id, user_id"
                ).format(gone),
                (config.MAX_DELETE,),
            )
            record(cur, "memories", "memory", cur.fetchall(), "owner deleted")
    conn.commit()
    return 0


# Open WebUI's user deletion removes chats, group memberships, API key and login
# only. The rest is deleted here, shared or not, with these exceptions (reported):
# - groups and functions (global admin plugins; deleting one can break every chat);
# - anything a knowledge base of an existing user references (e.g. its files);
# - anything the seeder declares in content/, so seeded resources survive even if
#   the admin owning the seeder's API key is deleted;
# - messages in other users' channels, and link rows (knowledge_file.user_id is
#   whoever added the file, not the owner of the knowledge base).
# Through the API where an admin may delete, so Open WebUI also drops sharing
# grants, embeddings and child rows. Order matters: knowledge bases before files.
DELETED_USER_API = (
    ("channel", "DELETE", "/api/v1/channels/{id}/delete"),
    ("calendar", "DELETE", "/api/v1/calendars/{id}/delete"),
    ("model", "POST", "/api/v1/models/model/delete"),
    ("prompt", "DELETE", "/api/v1/prompts/id/{id}/delete"),
    ("tool", "DELETE", "/api/v1/tools/id/{id}/delete"),
    ("skill", "DELETE", "/api/v1/skills/id/{id}/delete"),
    ("note", "DELETE", "/api/v1/notes/{id}/delete"),
    ("folder", "DELETE", "/api/v1/folders/{id}?delete_contents=true"),
    ("knowledge", "DELETE", "/api/v1/knowledge/{id}/delete"),
    ("file", "DELETE", "/api/v1/files/{id}"),
)
# No admin delete endpoint (automations: owner only) or plain per-user rows.
DELETED_USER_SQL = (
    "automation",
    "folder_view_state",  # 0.13.5: working views of folders; the folder DELETE removes those of all users
    "resource_tag",  # 0.13.5: tags of chats and notes; the chat and note deletions remove them, a leftover goes here
    "tag",
    "oauth_session",
    "api_key",
    "pinned_note",
    "feedback",
    "shared_chat",
    "group_member",
    "channel_member",
    "calendar_event_attendee",
    "message_reaction",
    # 0.13.0 sessions (models/auth_sessions.py): Users.delete_user_by_id leaves them; they expire on their own
    # and are swept when the next one is created, but a deleted user's row has no use in the meantime.
    "auth_session",
)


_DECLARED_TO_TABLE = {
    "models": "model",
    "functions": "function",
    "tools": "tool",
    "skills": "skill",
    "prompts": "prompt",
}


def seeded_ids(content_root: str = CONTENT_ROOT) -> dict[str, set[str]]:
    """Ids (prompts: commands) of everything the seeder declares, per table."""
    declared = declared_ids(content_root)
    ids: dict[str, set[str]] = {"model": set(declared.get("models", ()))}
    for kind, table in _DECLARED_TO_TABLE.items():
        if kind == "models":
            continue
        rids = declared.get(kind, ())
        if not rids:
            continue
        if table == "prompt":
            # Prompt commands are stored as sent: "/email" from the seeder, maybe "email" elsewhere.
            ids[table] = {v for rid in rids for v in (rid, rid.lstrip("/"))}
        else:
            ids[table] = set(rids)
    return ids


def _kb_protected_ids(cur, ids: list[str], knowledge_columns: set[str]) -> set[str]:
    """Ids referenced by a knowledge base whose owner still exists. `knowledge_columns`: the knowledge table's columns.

    Every column but the owner is searched, whatever its type (each is read as text), so a reference in a column of a
    type the reference scans skip still protects.
    """
    from psycopg import sql

    if not ids:
        return set()
    cur.execute(
        sql.SQL(
            "SELECT kf.file_id FROM knowledge_file kf JOIN knowledge ON knowledge.id = kf.knowledge_id"
            " WHERE kf.file_id = ANY(%s) AND {}"
        ).format(owner_exists("knowledge")),
        (ids,),
    )
    protected = {r[0] for r in cur.fetchall()}
    long_ids = [i for i in ids if len(i) >= 8]
    for column in sorted(knowledge_columns - {"user_id"}):
        protected |= mentions(cur, long_ids, "knowledge", column, owner_exists("knowledge"))
    return protected


def _table_columns(conn) -> dict[str, set[str]]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT table_name, array_agg(column_name::text) FROM information_schema.columns"
            " WHERE table_schema = current_schema() GROUP BY table_name"
        )
        columns = {t: set(c) for t, c in cur.fetchall()}
    conn.commit()
    return columns


def _orphaned_resources(
    conn, table: str, cols: set[str], knowledge_columns: set[str]
) -> tuple[list[tuple[str, str, str, str]], set[str]]:
    """(id, label, seeder key, owner) of `table` rows owned by deleted users, and the ids a knowledge base uses."""
    from psycopg import sql

    label = next((c for c in LABEL_COLUMNS if c in cols), "id")
    key = "command" if table == "prompt" else "id"
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT id, {}::text, {}::text, user_id FROM {} WHERE {}").format(
                sql.Identifier(label), sql.Identifier(key), sql.Identifier(table), owner_gone(table)
            )
        )
        rows = cur.fetchall()
        protected = _kb_protected_ids(cur, [r[0] for r in rows], knowledge_columns) if rows else set()
    conn.commit()
    return rows, protected


def _delete_skill_sql(conn, rid: str, owner: str = "") -> None:
    """Delete a skill the way models/skills.py does: grants, history, row. Skill files live in skill.data."""
    with conn.cursor() as cur:
        # Lock the skill first, as delete_resource_comments does upstream, so a comment cannot be added meanwhile.
        cur.execute("SELECT id FROM skill WHERE id = %s FOR UPDATE", (rid,))
        delete_resource_comments(cur, "skill", [rid])
        cur.execute("DELETE FROM access_grant WHERE resource_type = 'skill' AND resource_id = %s", (rid,))
        cur.execute("DELETE FROM skill_history WHERE skill_id = %s", (rid,))
        cur.execute("DELETE FROM skill WHERE id = %s", (rid,))
        record(cur, "deleted_users", "skill", [(rid, owner)], "owner deleted; by SQL")
    conn.commit()


# Deleted through the API, which removes the row before it does more (internal chats, contents) and can fail after.
PARTIAL_DELETE_TABLES = frozenset({"note", "folder"})


def _row_gone(conn, table: str, rid: str) -> bool:
    from psycopg import sql

    with conn.cursor() as cur:
        cur.execute(sql.SQL("SELECT 1 FROM {} WHERE id = %s").format(sql.Identifier(table)), (rid,))
        gone = cur.fetchone() is None
    conn.commit()
    return gone


def _delete_resource(conn, table: str, method: str, path: str, rid: str, owner: str = "") -> int:
    """Delete one resource through the API and write it to the audit log. Returns 1 on errors."""
    reason = "owner deleted"
    if table == "file":
        return delete_file_api(
            conn, rid, owner, "deleted_users", reason, partial_suffix="; storage left to later steps"
        )
    try:
        if method == "POST":
            call(method, path, {"id": rid}).close()
        else:
            call(method, path.format(id=urllib.parse.quote(rid, safe=""))).close()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return 0  # Gone with its parent (e.g. a nested folder).
        detail = e.read().decode(errors="replace")
        if table == "skill" and e.code in (401, 403):
            # Since 0.12 only an owner, a write grant or an admin with BYPASS_ADMIN_ACCESS_CONTROL
            # may delete a skill (routers/skills.py: delete_skill_by_id); UAT runs with it off.
            # The owner is gone, so delete what the endpoint would: grants, versions, the row.
            _delete_skill_sql(conn, rid, owner)
            print(f"deleted users: skill {rid} deleted by SQL ({e.code} from the API)", flush=True)
            return 0
        if table in PARTIAL_DELETE_TABLES and e.code == 400 and _row_gone(conn, table, rid):
            # 0.13.5 deletes the row first and then looks for its internal chats with json operators over every
            # chat's meta (routers/notes.py, models/chats.py get_internal_chat_ids_by_note_id), which Postgres
            # refuses when one meta holds a \u0000: the answer is 400 although the resource is gone. What the
            # request did not reach (the note's internal chats) is swept by retention.clean_note_chat_orphans.
            record_now(conn, "deleted_users", table, [(rid, owner)], reason + "; the API answered 400 after the delete")
            print(f"deleted users: {table} {rid} is gone although the API answered 400", flush=True)
            return 0
        print(f"ERROR deleted users: {table} {rid}: {e.code} {detail}", flush=True)
        return 1
    record_now(conn, "deleted_users", table, [(rid, owner)], reason)
    return 0


def _delete_user_rows(conn, columns: dict[str, set[str]]) -> None:
    """Plain per-user rows without an admin delete endpoint, by SQL."""
    from psycopg import sql

    with conn.cursor() as cur:
        for table in DELETED_USER_SQL:
            if "user_id" not in columns.get(table, set()):
                continue
            where = owner_gone(table)
            cur.execute(sql.SQL("SELECT count(*) FROM {} WHERE {}").format(sql.Identifier(table), where))
            row = cur.fetchone()
            if not row or not row[0]:
                continue
            print(f"deleted users: delete {row[0]} {table} row(s){_dry()}{_capped(row[0])}", flush=True)
            if config.DRY_RUN:
                continue
            # ctid: the rows of any table, whatever its key, at most MAX_DELETE per table and run
            some = sql.SQL("SELECT ctid FROM {} WHERE {} LIMIT {}").format(
                sql.Identifier(table), where, sql.Literal(config.MAX_DELETE)
            )
            if table == "automation" and "notification" in columns:
                # As Automations.delete and delete_by_automation do (models/automations.py, 0.13.0): the inbox
                # entries about the automation and about its runs go with them.
                cur.execute(
                    sql.SQL(
                        "DELETE FROM notification WHERE resource_type = 'automation'"
                        " AND resource_id IN (SELECT id FROM automation WHERE ctid IN ({}))"
                    ).format(some)
                )
                if "automation_run" in columns:
                    cur.execute(
                        sql.SQL(
                            "DELETE FROM notification WHERE object_type = 'automation_run' AND object_id IN"
                            " (SELECT id FROM automation_run WHERE automation_id IN"
                            " (SELECT id FROM automation WHERE ctid IN ({})))"
                        ).format(some)
                    )
            if table == "automation" and "access_grant" in columns:
                # As Automations.delete does (models/automations.py, 0.13.5): its sharing grants go with it.
                cur.execute(
                    sql.SQL(
                        "DELETE FROM access_grant WHERE resource_type = 'automation'"
                        " AND resource_id IN (SELECT id FROM automation WHERE ctid IN ({}))"
                    ).format(some)
                )
            if table == "automation" and "automation_run" in columns:
                cur.execute(
                    sql.SQL(
                        "DELETE FROM automation_run WHERE automation_id IN (SELECT id FROM automation WHERE ctid IN ({}))"
                    ).format(some)
                )
            # Rows without an id column (none in 0.12.3) are logged with an empty id.
            key = sql.SQL("id::text") if "id" in columns[table] else sql.SQL("''")
            cur.execute(
                sql.SQL("DELETE FROM {} WHERE ctid IN ({}) RETURNING {}, user_id").format(
                    sql.Identifier(table), some, key
                )
            )
            record(cur, "deleted_users", table, cur.fetchall(), "owner deleted")
    conn.commit()


def clean_deleted_users(conn) -> int:
    """Delete what deleted users left behind (see above). Returns 1 on errors."""
    seeded = seeded_ids()
    columns = _table_columns(conn)
    rc = 0
    budget = config.MAX_DELETE
    for table, method, path in DELETED_USER_API:
        cols = columns.get(table, set())
        if not {"id", "user_id"} <= cols:
            continue
        rows, protected = _orphaned_resources(conn, table, cols, columns.get("knowledge", set()))
        for rid, name, seed_key, owner in rows:
            reason = (
                "declared by the seeder"
                if seed_key in seeded.get(table, ())
                else "used by a knowledge base"
                if rid in protected
                else None
            )
            if reason:
                print(f"deleted users: keep {table} {rid} {name!r} ({reason})", flush=True)
                continue
            if budget <= 0:
                break
            budget -= 1
            print(f"deleted users: delete {table} {rid} {name!r}{_dry()}", flush=True)
            if not config.DRY_RUN:
                rc |= _delete_resource(conn, table, method, path, rid, owner)
        if budget <= 0:
            print("deleted users: MAX_DELETE reached, continuing next run", flush=True)
            break
    _delete_user_rows(conn, columns)  # also when the budget ran out: plain rows have their own limit per table
    return rc


# --- Report: data of deleted users ------------------------------------------------
# Open WebUI's user deletion removes chats, group memberships, API key and login
# only. Everything else the user owned stays, and some of it may be shared with or
# used by others, so for now it is only reported, with enough detail to decide.
REPORT_DETAIL_LIMIT = 20
LABEL_COLUMNS = ("name", "title", "filename", "command")
# Top-level resources: details include sharing and where else they are referenced.
# Other tables with a user_id are links or memberships and are only counted.
RESOURCE_TABLES = frozenset({
    "automation",
    "calendar",
    "channel",
    "file",
    "folder",
    "function",
    "group",
    "knowledge",
    "model",
    "note",
    "prompt",
    "skill",
    "tool",
})
# For these, user_id is the member or actor rather than the owner.
MEMBERSHIP_TABLES = frozenset({"group_member", "channel_member", "calendar_event_attendee", "message_reaction"})
# Version history (0.12: model, tool, function, skill; prompt before): user_id is whoever saved
# the version, the history belongs to the resource. Deleting a resource deletes its history
# (models/*.py: delete_*_by_id), so rows left here are versions a deleted user saved on a
# resource that lives on, reported but kept as the audit trail of that resource.
HISTORY_TABLES = frozenset({"model_history", "tool_history", "function_history", "skill_history", "prompt_history"})


def _epoch_date(value) -> str:
    """Open WebUI mixes seconds and nanoseconds in created_at; normalize to a date."""
    if not isinstance(value, (int, float)) or value <= 0:
        return "?"
    while value > 1e11:
        value /= 1000
    return time.strftime("%Y-%m-%d", time.gmtime(value))


def summarize_grants(grants) -> str:
    """'public read, 2 group(s) (write), 1 user(s)' for (principal_type, principal_id, permission) rows. Pure."""
    if not grants:
        return "not shared"
    parts = []
    public = sorted({perm for ptype, pid, perm in grants if pid == "*"})
    if public:
        parts.append("public " + "/".join(public))
    for kind in ("group", "user"):
        rows = [perm for ptype, pid, perm in grants if ptype == kind and pid != "*"]
        if rows:
            write = " (write)" if "write" in rows else ""
            parts.append(f"{len(rows)} {kind}(s){write}")
    return ", ".join(parts) or "not shared"


def _references(cur, ids: list[str]) -> dict[str, set[str]]:
    """Where else each id appears: {id: {"table.column", ...}} across all text and JSON columns."""
    refs: dict[str, set[str]] = {i: set() for i in ids}
    ids = [i for i in ids if len(i) >= 8]  # short ids would match everywhere
    if not ids:
        return refs
    timer = ScanTimer("report", "reference lookup")
    for table, column in _text_columns(cur, COLLECTION_SKIP_TABLES | {"access_grant"}):
        with timer.column(table, column):
            hits = mentions(cur, ids, table, column)
        for hit in hits:
            refs[hit].add(f"{table}.{column}")
    timer.log()
    return refs


def report_deleted_user_data(conn) -> int:
    """Log what deleted users still own, with sharing and references for resources. Returns 1 on errors.

    The references of the resources shown are looked up in one scan of the database for all tables together. When
    that scan hits the statement timeout, the rows are logged without their references.
    """
    from psycopg import errors, sql

    columns = _table_columns(conn)
    tables = sorted(
        t for t, c in columns.items() if "user_id" in c and t != "memory" and not t.startswith(OWN_TABLE_PREFIX)
    )
    # (table, count, owners, shown rows) per table with rows of deleted users
    found: list[tuple[str, int, int, list]] = []
    with conn.cursor() as cur:
        for table in tables:
            cols = columns[table]
            gone = owner_gone(table)
            cur.execute(
                sql.SQL("SELECT count(*), count(DISTINCT user_id) FROM {} WHERE {}").format(sql.Identifier(table), gone)
            )
            row = cur.fetchone()
            count, owners = (row[0], row[1]) if row else (0, 0)
            if not count:
                continue
            shown = []
            if table in RESOURCE_TABLES:
                label = next((c for c in LABEL_COLUMNS if c in cols), None)
                fields = [
                    sql.SQL("{}::text").format(sql.Identifier("id")) if "id" in cols else sql.SQL("NULL"),
                    sql.SQL("{}::text").format(sql.Identifier(label)) if label else sql.SQL("NULL"),
                    sql.Identifier("created_at") if "created_at" in cols else sql.SQL("NULL"),
                    sql.Identifier("user_id"),
                ]
                cur.execute(
                    sql.SQL("SELECT {} FROM {} WHERE {} ORDER BY 3 LIMIT {}").format(
                        sql.SQL(", ").join(fields), sql.Identifier(table), gone, sql.Literal(REPORT_DETAIL_LIMIT)
                    )
                )
                shown = cur.fetchall()
            found.append((table, count, owners, shown))
        ids = sorted({r[0] for _, _, _, shown in found for r in shown if r[0]})
        grants: dict[str, list] = {}
        if "access_grant" in columns and ids:
            cur.execute(
                "SELECT resource_id, principal_type, principal_id, permission FROM access_grant"
                " WHERE resource_id = ANY(%s)",
                (ids,),
            )
            for rid, *grant in cur.fetchall():
                grants.setdefault(rid, []).append(tuple(grant))
        rc = 0
        refs: dict[str, set[str]] | None
        try:
            refs = _references(cur, ids)
        except errors.QueryCanceled as e:
            print(f"ERROR report: reference lookup stopped ({e}); rows listed without references", flush=True)
            conn.rollback()
            refs, rc = None, 1
    conn.commit()
    _print_report(found, grants, refs)
    return rc


def _print_report(found: list[tuple[str, int, int, list]], grants: dict[str, list], refs: dict[str, set[str]] | None):
    """Log the report (see report_deleted_user_data); `refs` None: the reference lookup did not finish."""
    if found:
        print("report: data of deleted users still in the database", flush=True)
    for table, count, owners, shown in found:
        kind = "membership" if table in MEMBERSHIP_TABLES else "version" if table in HISTORY_TABLES else "row"
        print(f"report: {table}: {count} {kind}(s) of {owners} deleted user(s)", flush=True)
        for rid, name, created, owner in shown:
            # Own row (id, a path containing the id) is not a reference; a child folder is.
            if refs is None:
                referenced = "?"
            else:
                where = sorted(
                    r for r in refs.get(rid, ()) if not r.startswith(f"{table}.") or r == f"{table}.parent_id"
                )
                referenced = ", ".join(where) or "nothing"
            print(
                f"report:   {table} {rid} {name!r} created {_epoch_date(created)} owner {owner}"
                f" | {summarize_grants(grants.get(rid))}"
                f" | referenced by: {referenced}",
                flush=True,
            )
        if table in RESOURCE_TABLES and count > len(shown):
            print(f"report:   ... {count - len(shown)} more", flush=True)
