"""Postgres helpers shared by the janitor steps."""

from typing import Any

from kdkp_seeder.janitor.scan import (
    BOOKKEEPING_TABLES,
    CHUNK_BYTES,
    CHUNK_OVERLAP,
    COLLECTION_SKIP_TABLES,
    CONTENT_COLUMNS,
    FILE_SKIP_TABLES,
    KNOWLEDGE_BASES_COLLECTION,
    NAME_TOKENS,
    OWN_TABLE_PREFIX,
    TEXT_TYPES,
    UUID_RE,
    UUID_TOKENS,
    VECTOR_TABLE,
    ScanTimer,
    Tokens,
    _boundary,
    _text_columns,
    column,
    mentions,
    pieces,
    prune_referenced,
    text_pieces,
)
from kdkp_seeder.pg import pg_conninfo

__all__ = [
    "BOOKKEEPING_TABLES",
    "CHUNK_BYTES",
    "CHUNK_OVERLAP",
    "COLLECTION_SKIP_TABLES",
    "CONTENT_COLUMNS",
    "FILE_SKIP_TABLES",
    "KNOWLEDGE_BASES_COLLECTION",
    "NAME_TOKENS",
    "ORPHAN_BATCH",
    "OWN_TABLE_PREFIX",
    "TEXT_TYPES",
    "UUID_RE",
    "UUID_TOKENS",
    "VECTOR_TABLE",
    "ScanTimer",
    "Tokens",
    "_boundary",
    "_ids",
    "_table_exists",
    "_text_columns",
    "column",
    "comment_orphans",
    "delete_resource_comments",
    "gone",
    "mentions",
    "owner_exists",
    "owner_gone",
    "pg_conninfo",
    "pieces",
    "prune_referenced",
    "text_pieces",
]

ORPHAN_BATCH = 1000


def _table_exists(cur, table: str) -> bool:
    cur.execute("SELECT to_regclass(%s) IS NOT NULL", (table,))
    row = cur.fetchone()
    return bool(row and row[0])


def delete_resource_comments(cur, resource_type: str, ids: list[str]) -> None:
    """Delete the comments, comment reactions and inbox notifications of resources deleted by SQL."""
    if not ids:
        return
    if _table_exists(cur, "notification"):
        cur.execute("DELETE FROM notification WHERE resource_type = %s AND resource_id = ANY(%s)", (resource_type, ids))
    if _table_exists(cur, "comment"):
        if _table_exists(cur, "comment_reaction"):
            cur.execute(
                "DELETE FROM comment_reaction WHERE comment_id IN"
                " (SELECT id FROM comment WHERE resource_type = %s AND resource_id = ANY(%s))",
                (resource_type, ids),
            )
        cur.execute("DELETE FROM comment WHERE resource_type = %s AND resource_id = ANY(%s)", (resource_type, ids))


def _missing_parent(alias: str, ref_col: str, parent: str):
    from psycopg import sql

    return sql.SQL("NOT EXISTS (SELECT 1 FROM {parent} x WHERE x.id = {ref})").format(
        parent=sql.Identifier(parent), ref=column(alias, ref_col)
    )


def _resource_orphaned(alias: str, type_col: str, ref_col: str, kind: str, parent: str):
    from psycopg import sql

    return sql.SQL("({tcol} = {kind} AND {missing})").format(
        tcol=column(alias, type_col),
        kind=sql.Literal(kind),
        missing=_missing_parent(alias, ref_col, parent),
    )


def _orphans_0135(cur) -> list[tuple[str, str, Any]]:
    """The 0.13.5 tables (see comment_orphans): folder_view_state and resource_tag."""
    from psycopg import sql

    out: list[tuple[str, str, Any]] = []
    # 0.13.5: Automations.delete removes the automation's grants; a deletion that stopped before leaves them.
    if _table_exists(cur, "access_grant") and _table_exists(cur, "automation"):
        out.append((
            "access_grant",
            "id",
            _resource_orphaned("t", "resource_type", "resource_id", "automation", "automation"),
        ))
    # 0.13.5 (migration d2f86c0b41ae): a user's working view of a folder; the folder DELETE route removes it.
    if _table_exists(cur, "folder_view_state") and _table_exists(cur, "folder"):
        out.append(("folder_view_state", "folder_id", _missing_parent("t", "folder_id", "folder")))
    # 0.13.5 (migration b7d4f1a2c960): a chat's or note's tags are rows of resource_tag; deleting the resource
    # removes them (models/tags.py delete_resource_tags).
    if _table_exists(cur, "resource_tag"):
        tagged = [k for k in ("chat", "note") if _table_exists(cur, k)]
        if tagged:
            out.append((
                "resource_tag",
                "id",
                sql.SQL(" OR ").join(_resource_orphaned("t", "resource_type", "resource_id", k, k) for k in tagged),
            ))
    return out


def comment_orphans(cur) -> list[tuple[str, str, Any]]:
    """(table, key, SQL condition on alias t) for each 0.13 table that exists, in deletion order."""
    from psycopg import sql

    exists = {t: _table_exists(cur, t) for t in ("comment", "comment_reaction", "notification", "chat_view_state")}
    parents = [k for k in ("chat", "skill") if _table_exists(cur, k)]

    def comment_cond(alias: str):
        return sql.SQL(" OR ").join(_resource_orphaned(alias, "resource_type", "resource_id", k, k) for k in parents)

    out: list[tuple[str, str, Any]] = []
    if exists["comment"] and parents:
        if exists["comment_reaction"]:
            out.append((
                "comment_reaction",
                "id",
                sql.SQL("EXISTS (SELECT 1 FROM comment t2 WHERE t2.id = t.comment_id AND ({}))").format(
                    comment_cond("t2")
                ),
            ))
        out.append(("comment", "id", comment_cond("t")))
    if exists["comment_reaction"] and exists["comment"]:
        out.append(("comment_reaction", "id", _missing_parent("t", "comment_id", "comment")))
    if exists["notification"]:
        kinds = [_resource_orphaned("t", "resource_type", "resource_id", k, k) for k in parents]
        if _table_exists(cur, "automation"):
            kinds.append(_resource_orphaned("t", "resource_type", "resource_id", "automation", "automation"))
        if _table_exists(cur, "automation_run"):
            kinds.append(_resource_orphaned("t", "object_type", "object_id", "automation_run", "automation_run"))
        if kinds:
            out.append(("notification", "id", sql.SQL(" OR ").join(kinds)))
    if exists["chat_view_state"] and _table_exists(cur, "chat"):
        out.append(("chat_view_state", "chat_id", _missing_parent("t", "chat_id", "chat")))
    out += _orphans_0135(cur)
    return out


def _ids(cur, query: str) -> set[str]:
    cur.execute(query)
    return {r[0] for r in cur.fetchall()}


def gone(ref, parent: str, parent_column: str = "id"):
    """SQL condition: `ref` (SQL naming a column or expression) is set and no row of `parent` has it."""
    from psycopg import sql

    return sql.SQL(
        "{ref} IS NOT NULL AND NOT EXISTS (SELECT 1 FROM {parent} parent WHERE parent.{key} = {ref})"
    ).format(ref=ref, parent=sql.Identifier(parent), key=sql.Identifier(parent_column))


def owner_gone(table: str, owner_column: str = "user_id"):
    """SQL condition: the row's owner (a user id) no longer exists; a NULL owner never counts (see gone)."""
    return gone(column(table, owner_column), "user")


def owner_exists(table: str, owner_column: str = "user_id"):
    """SQL condition: the row's owner (a user id) exists."""
    from psycopg import sql

    return sql.SQL('EXISTS (SELECT 1 FROM "user" parent WHERE parent.id = {})').format(column(table, owner_column))
