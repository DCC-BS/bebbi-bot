"""Chat retention: notice mails, then deletion of chats unused for RETENTION_DAYS."""

import functools
import json
import time
from collections.abc import Callable
from email.message import EmailMessage
from urllib.parse import quote

from bebbi_bot_governance import mail_texts as texts
from kdkp_seeder.janitor import (
    config,
    db,
)
from kdkp_seeder.janitor.audit import record
from kdkp_seeder.janitor.bebbi_bot_tables import (
    BEBBI_BOT_SCHEMA_VERSION,
    DAY,
    SCHEDULE_SLACK,
    _record_event,
    bebbi_bot_schema_version,
)
from kdkp_seeder.janitor.db import ORPHAN_BATCH, _table_exists, comment_orphans, delete_resource_comments
from kdkp_seeder.janitor.mail import (
    FAILED,
    REFUSED,
    SENT,
    UNDELIVERABLE,
    Mailer,
    Recipient,
    _date,
    _mail,
    _record_refusals,
    check_relay,
    first_name,
    mail_config_error,
    mailable,
    one_line,
)

# DSFA KI-Prototypen V2.2, 7.4 (Bebbi Bot governance manager): chats are deleted
# automatically RETENTION_DAYS after they were last used. Open WebUI sets chat.updated_at on
# every message and rename, so that is "last used"; since 0.13.4 pin and archive keep it, as a
# move into a folder has since 0.12.5. Before deleting, the
# owner gets one email listing the chats, RETENTION_NOTICE_DAYS ahead.
#
# Notices are kept in a table of our own, bebbi_bot_retention_notice (chat id, the chat's
# updated_at when it was noticed, notified_at), never in Open WebUI's chat.meta, which
# users can write through chat import. A chat is deleted only if it has a notice that is
# at least RETENTION_NOTICE_DAYS old and the chat has not been used since (updated_at still
# equals the noticed one); using the chat again voids the notice. A user gets at most one
# notice per NOTICE_INTERVAL_DAYS, so each notice also lists the chats that reach the
# limit in the following interval. A notice lists at most NOTICE_LIST_LIMIT chats and only
# those count as noticed; the rest follow in the next notice. So every deleted chat of a user
# with a usable address was named in a mail. A user without one (no or a malformed email in
# Open WebUI) gets no mail: their chats are marked noticed all the same and go a notice period
# later, like those of an address the relay says does not exist (seeder/README.md "Mail results").
#
# A user whose address the relay refuses for good (not "does not exist") is not noticed, so
# their chats stay; the refusal (event notice_refused) only keeps them out of the next
# NOTICE_INTERVAL_DAYS, so they do not block the queue.
#
# Internal chats (meta.internal: sub-agent, timer and note chats) are hidden from users:
# they are not listed in notices and go with their parent chat, or on their own once they
# and their parent (if any) are past the limit.
#
# Admin API deletes of other users' chats are refused with ENABLE_ADMIN_CHAT_ACCESS=False,
# so chats are deleted by SQL, the rows the chat DELETE route removes (messages, files,
# shared copies, internal children, orphaned tags); their files become dangling and the
# file step deletes them with their S3 object and embeddings.
# NOTICE_INTERVAL_DAYS and NOTICE_LIST_LIMIT: config.py.
NOTICE_TABLE = "bebbi_bot_retention_notice"
# A dry run before the image is rolled out uses session-local copies instead.
TEMP_DDL = {
    NOTICE_TABLE: "CREATE TEMP TABLE bebbi_bot_retention_notice (chat_id TEXT PRIMARY KEY, user_id TEXT NOT NULL,"
    " chat_updated_at BIGINT NOT NULL, notified_at BIGINT NOT NULL)",
    "bebbi_bot_gov_event": "CREATE TEMP TABLE bebbi_bot_gov_event (id TEXT PRIMARY KEY, at BIGINT NOT NULL,"
    " user_id TEXT NOT NULL, kind TEXT NOT NULL, subject TEXT NOT NULL, data TEXT NOT NULL)",
}
# Open WebUI reads three members of chat.meta (models/chats.py at 0.12.5): a chat is internal (sub-agent, timer and
# note chats) if meta's own "internal" is true, a note chat if its "type" is "note", and it belongs to the chat its
# "parent_chat_id" names. The janitor reads them the same way with json operators (internal_sql, parent_id_sql).
# Users can write chat.meta (chat import), and Postgres stores a document with a \u0000 or an unpaired surrogate
# escape (\ud800) but refuses json operators on it, wherever the escape is (_UNREADABLE_RE). Such a meta, and one
# larger than one piece (db.CHUNK_BYTES: Postgres's regex needs 4 bytes per character and refuses more
# than 1 GB), is searched as text instead: patterns over db.text_pieces, so such a chat is noticed and deleted like any
# other. The patterns can also match a member nested deeper; only a meta like that, which Open WebUI's own queries
# refuse or never write, is read less exactly. They are bounded (at most 64 spaces around the colon; a parent id of at
# most 255 characters, longer than any chat id and the largest count Postgres allows) so that a match is never longer
# than MATCH_MAX and the overlap of the pieces holds it whole.
# Note chats are internal too, but users see them in the note editor: they are treated as visible chats (noticed and
# deleted like any other).
# Each query renders meta as text once per chat (CHAT_META: the LATERAL with OFFSET 0; meta is json, so ::text is a
# conversion). A query locking chats checks again on the locked row's own meta (meta="c.meta::text"): CHAT_META is a
# relation of its own, so Postgres would recheck a chat changed meanwhile against the meta it read before.
CHAT_META = "CROSS JOIN LATERAL (SELECT c.meta::text AS m OFFSET 0) cm"
# Bounded repetitions (at most 64 spaces around the colon; a parent id of at most 255 chars) so every match fits
# inside MATCH_MAX and the piece overlap.
_INTERNAL_RE = r'"internal"\s{0,64}:\s{0,64}true'
_NOTE_RE = r'"type"\s{0,64}:\s{0,64}"note"'
_PARENT_RE = r'"parent_chat_id"\s{0,64}:\s{0,64}"([^"]{0,255})"'
# Any surrogate escape counts, also a valid pair (Python's json.dumps writes an emoji as one): telling a pair from a
# lone one takes a parser, and the patterns read such a meta all the same.
_UNREADABLE_RE = r"\\u(0000|d[89a-f])"
MATCH_MAX = 512
# Meta handed to Python to read the chat's tags: a larger one (normal metas are a few hundred bytes) is not parsed, so
# its tags may outlive the chat (seeder/README.md "Chat retention"). Read TAGS_BATCH chats at a time, so at most a few
# MB are in memory whatever MAX_DELETE is.
TAGS_MAX_BYTES = 262_144
TAGS_BATCH = 32


def _pattern(pattern: str) -> str:
    """`pattern` as an E'' literal: its backslashes mean the same whatever standard_conforming_strings is."""
    return "E'" + pattern.replace("\\", "\\\\").replace("'", "''") + "'"


def _json_ok(meta: str) -> str:
    """SQL: the meta text `meta` can be read with json operators (see above)."""
    return f"(octet_length({meta}) <= {db.CHUNK_BYTES} AND {meta} !~* {_pattern(_UNREADABLE_RE)})"


def _search(pattern: str, meta: str) -> str:
    """SQL: the meta text `meta` matches `pattern` in some piece."""
    pieces = db.text_pieces(meta, MATCH_MAX)
    return f"EXISTS (SELECT 1 FROM {pieces} WHERE g.piece ~ {_pattern(pattern)})"  # noqa: S608 - this module's constants


def internal_sql(meta: str = "cm.m", doc: str = "c.meta") -> str:
    """SQL: the chat whose meta is `doc` (json) and `meta` as text (by default CHAT_META's) is internal (sub-agent,
    timer), not a note chat."""
    return (
        f"coalesce(CASE WHEN {_json_ok(meta)} THEN ({doc} -> 'internal')::text = 'true'"
        f" AND ({doc} ->> 'type') IS DISTINCT FROM 'note'"
        f" ELSE {_search(_INTERNAL_RE, meta)} AND NOT {_search(_NOTE_RE, meta)} END, false)"
    )


def parent_id_sql(meta: str = "cm.m", doc: str = "c.meta") -> str:
    """SQL: the parent chat id of the chat whose meta is `doc` (json) and `meta` as text (see internal_sql), or NULL."""
    parent = _pattern(_PARENT_RE)
    return (
        f"(CASE WHEN {_json_ok(meta)} THEN {doc} ->> 'parent_chat_id'"  # noqa: S608 - this module's constants
        f" ELSE (SELECT substring(g.piece from {parent}) FROM {db.text_pieces(meta, MATCH_MAX)}"
        f" WHERE g.piece ~ {parent} ORDER BY g.pos LIMIT 1) END)"
    )


# Rows that point at a chat (0.12.3), deleted explicitly like Chats.delete_chat_by_id does. 0.13.0 added
# chat_view_state (a user's panel layout per chat) and comments on chats (comment, comment_reaction and the
# notifications about them: delete_resource_comments in db.py).
CHAT_CHILD_TABLES = ("chat_message", "chat_file", "shared_chat", "chat_view_state")


def _retention_dry_run() -> bool:
    return config.DRY_RUN or config.RETENTION_DRY_RUN


def _retention_dry() -> str:
    return config.dry_tag(_retention_dry_run())


def retention_config_error() -> str | None:
    """Why the retention step cannot run with this configuration, or None."""
    if config.RETENTION_DAYS <= 0:
        return None
    if config.RETENTION_NOTICE_DAYS < 1:
        return "RETENTION_NOTICE_DAYS must be at least 1: users get the notice before the deletion"
    if config.RETENTION_NOTICE_DAYS + config.NOTICE_INTERVAL_DAYS >= config.RETENTION_DAYS:
        return "RETENTION_NOTICE_DAYS plus the notice interval must be shorter than RETENTION_DAYS"
    return None


def deletion_date(updated_at: int, notified_at: int) -> int:
    """When a chat noticed at `notified_at` is deleted: RETENTION_DAYS after its last use, not before the notice
    period."""
    return int(max(updated_at + config.RETENTION_DAYS * DAY, notified_at + config.RETENTION_NOTICE_DAYS * DAY))


def chat_link(chat_id: str, title: str) -> str:
    """How a notice names a chat: a link that opens it (WEBUI_URL set), else its title. The link keeps the title,
    which may hold personal data, out of the mail."""
    if config.WEBUI_URL:
        return texts.NOTICE_CHAT_URL.format(url=config.WEBUI_URL.rstrip("/"), id=quote(chat_id, safe=""))
    return one_line(title, texts.NOTICE_CHAT_UNTITLED)


def notice_mail(to: str, name: str, chats: list[tuple[str, str, int]], notified_at: int, more: int = 0) -> EmailMessage:
    """The warning to one user; `chats` are (chat id, title, updated_at), every chat this notice covers; `more`
    chats reach the limit too and get a notice of their own later."""
    dated = sorted((deletion_date(updated, notified_at), updated, cid, title) for cid, title, updated in chats)
    lines = [
        texts.NOTICE_CHAT.format(chat=chat_link(cid, title), used=_date(updated), deleted=_date(deleted))
        for deleted, updated, cid, title in dated
    ]
    if more:
        lines.append(texts.NOTICE_MORE.format(more=more))
    count = texts.NOTICE_COUNT_ONE if len(dated) == 1 else texts.NOTICE_COUNT_MANY.format(n=len(dated))
    body = texts.NOTICE_BODY.format(
        name=one_line(name, ""),
        months=round(config.RETENTION_DAYS / 30.4),
        chats="\n".join(lines),
        link=texts.NOTICE_LINK.format(url=config.WEBUI_URL) if config.WEBUI_URL else "",
        footer=texts.FOOTER,
        **texts.LINKS,
    )
    return _mail(to, texts.NOTICE_SUBJECT.format(count=count, first_deletion=_date(dated[0][0])), body)


def _notice_table_ready(conn) -> bool:
    """Whether the notice table can be used: migrated, or in a dry run a temporary copy."""
    version = bebbi_bot_schema_version(conn)
    if version >= BEBBI_BOT_SCHEMA_VERSION:
        return True
    if not _retention_dry_run():
        print(
            f"ERROR retention: bebbi_bot_ tables at version {version}, this janitor needs {BEBBI_BOT_SCHEMA_VERSION};"
            " roll out the Open WebUI image first (it migrates them at startup)",
            flush=True,
        )
        return False
    with conn.cursor() as cur:
        for table, ddl in TEMP_DDL.items():
            if not _table_exists(cur, table):
                cur.execute(ddl)
    conn.commit()
    return True


def find_notices_due(conn, now: int) -> dict[str, Recipient]:
    """Up to MAX_NOTICES users to warn now, oldest chats first: their visible chats reaching the limit within the
    notice period + interval and not yet noticed, unless they were warned in the last interval."""
    with conn.cursor() as cur:
        cur.execute(
            f"WITH due AS (SELECT c.id, c.user_id, c.title, c.updated_at FROM chat c {CHAT_META}"  # noqa: S608 - constant fragments, values are bound
            " LEFT JOIN bebbi_bot_retention_notice n ON n.chat_id = c.id AND n.chat_updated_at = c.updated_at"
            f" WHERE c.updated_at < %(threshold)s AND n.chat_id IS NULL AND NOT {internal_sql()}),"
            " picked AS (SELECT due.user_id, min(due.updated_at) AS oldest FROM due"
            " WHERE NOT EXISTS (SELECT 1 FROM bebbi_bot_retention_notice r WHERE r.user_id = due.user_id"
            " AND r.notified_at > %(recent)s)"
            " AND NOT EXISTS (SELECT 1 FROM bebbi_bot_gov_event e WHERE e.kind = 'notice_refused'"
            " AND e.subject = due.user_id AND e.at > %(recent)s)"
            " GROUP BY due.user_id ORDER BY oldest LIMIT %(max)s)"
            " SELECT due.user_id, coalesce(u.email, ''), coalesce(u.name, ''), due.id, coalesce(due.title, ''),"
            ' due.updated_at FROM due JOIN picked p ON p.user_id = due.user_id JOIN "user" u ON u.id = due.user_id'
            " ORDER BY p.oldest, due.user_id, due.updated_at",
            {
                "threshold": now
                - int((config.RETENTION_DAYS - config.RETENTION_NOTICE_DAYS - config.NOTICE_INTERVAL_DAYS) * DAY),
                "recent": now - config.NOTICE_INTERVAL_DAYS * DAY + SCHEDULE_SLACK,
                "max": config.MAX_NOTICES,
            },
        )
        rows = cur.fetchall()
    conn.commit()
    due: dict[str, Recipient] = {}
    for user_id, email, name, chat_id, title, updated in rows:
        due.setdefault(user_id, Recipient(email, name, [])).items.append((chat_id, title, updated))
    return due


def _mark_noticed(conn, user_id: str, chats: list[tuple[str, str, int | None]], now: int) -> None:
    """Remember the notice for each chat that was not used in the meantime."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO bebbi_bot_retention_notice (chat_id, user_id, chat_updated_at, notified_at)"
            " SELECT c.id, c.user_id, c.updated_at, %s FROM unnest(%s::text[], %s::bigint[]) AS t(id, updated_at)"
            " JOIN chat c ON c.id = t.id AND c.updated_at = t.updated_at AND c.user_id = %s"
            " ON CONFLICT (chat_id) DO UPDATE SET user_id = excluded.user_id,"
            " chat_updated_at = excluded.chat_updated_at, notified_at = excluded.notified_at",
            (now, [c[0] for c in chats], [c[2] for c in chats], user_id),
        )
    conn.commit()


def _send_notice(mailer: Mailer, user_id: str, recipient: Recipient, listed: list, now: int) -> str | None:
    """Mail one user the chats in `listed`; None when they have no usable address."""
    if not mailable(recipient.email):
        print(f"retention: user {user_id} has no usable email address, notice skipped", flush=True)
        return None
    chats = [(cid, title, updated or 0) for cid, title, updated in listed]
    mail = notice_mail(recipient.email, first_name(recipient.name), chats, now, len(recipient.items) - len(listed))
    result = mailer.send(mail, f"notice to user {user_id}")
    if result == SENT:
        print(f"retention: notice to user {user_id}: {len(listed)} chat(s)", flush=True)
    return result


def send_notices(conn, due: dict[str, Recipient], now: int) -> int:
    """Email each user and remember the notice for the chats whose mail went out. Returns 1 on errors."""
    if not due:
        return 0
    print(f"retention: notice to {len(due)} user(s){_retention_dry()}", flush=True)
    if _retention_dry_run():
        for user_id, recipient in due.items():
            print(f"retention: notice to user {user_id}: {len(recipient.items)} chat(s){_retention_dry()}", flush=True)
        return 0
    rc = 0
    refusals: list[Callable[[], None]] = []
    with Mailer("retention") as mailer:
        if not mailer.open():
            return 1  # nothing is marked, so the same users are warned on the next run; deletion goes on
        for user_id, recipient in due.items():
            # Items come oldest first; only the chats the mail names count as noticed.
            listed = recipient.items[: config.NOTICE_LIST_LIMIT]
            result = _send_notice(mailer, user_id, recipient, listed, now)
            if result in (SENT, None):
                # No usable address: the chats expire a notice period later, as for an address that does not exist.
                _mark_noticed(conn, user_id, listed, now)
            elif result == UNDELIVERABLE:
                refusals.append(functools.partial(_mark_noticed, conn, user_id, listed, now))
            elif result == REFUSED:
                refusals.append(functools.partial(_record_event, conn, "notice_refused", user_id))
            if result in (REFUSED, FAILED):
                rc = 1
        return rc | _record_refusals("retention", mailer, refusals)


def _children(cur, visible: list[tuple]) -> list[tuple]:
    """(id, user_id, updated_at) of the internal chats whose parent is one of the chats `visible` ((id, user_id, ...))
    and has their owner, locked against concurrent use.

    Found first without a lock: the parent id is computed in a subquery, so Postgres hashes the parents (in the join
    clause itself it made Postgres compare every internal chat with every parent). Then only those are locked, and
    internal flag, parent and owner are checked again on the locked rows' own meta: a chat moved to another parent
    meanwhile stays.
    """
    parents = ([r[0] for r in visible], [r[1] for r in visible])
    cur.execute(
        f"SELECT x.id FROM (SELECT c.id, {parent_id_sql()} AS parent FROM chat c {CHAT_META}"  # noqa: S608 - constant fragments, values are bound
        f" WHERE {internal_sql()} OFFSET 0) x JOIN unnest(%s::text[]) AS p(id) ON p.id = x.parent",
        (parents[0],),
    )
    found = [r[0] for r in cur.fetchall()]
    if not found:
        return []
    fresh = "c.meta::text"  # the locked row's own meta (see CHAT_META)
    cur.execute(
        "SELECT c.id, c.user_id, c.updated_at FROM chat c"  # noqa: S608 - constant fragments, values are bound
        f" JOIN unnest(%s::text[], %s::text[]) AS p(id, user_id) ON p.id = {parent_id_sql(fresh)}"
        f" AND p.user_id = c.user_id WHERE c.id = ANY(%s) AND {internal_sql(fresh)} FOR UPDATE OF c",
        (*parents, found),
    )
    return cur.fetchall()


def _expired_chats(cur, now: int) -> list[tuple[str, str, int, bool]]:
    """(id, user_id, updated_at, internal) of chats to delete now, locked against concurrent use.

    At most MAX_DELETE visible chats and orphaned internal chats, plus the internal children of the
    visible ones (the chat DELETE route cascades to them; they go with their parent, never alone)."""
    expired = now - int(config.RETENTION_DAYS * DAY)
    cur.execute(
        f"SELECT c.id, c.user_id, c.updated_at FROM chat c {CHAT_META}"  # noqa: S608 - constant fragments, values are bound
        " JOIN bebbi_bot_retention_notice n ON n.chat_id = c.id AND n.chat_updated_at = c.updated_at"
        f" WHERE c.updated_at < %(expired)s AND n.notified_at <= %(noticed)s AND NOT {internal_sql()}"
        " ORDER BY c.updated_at LIMIT %(limit)s FOR UPDATE OF c",
        {"expired": expired, "noticed": now - int(config.RETENTION_NOTICE_DAYS * DAY), "limit": config.MAX_DELETE},
    )
    visible = [(*row, False) for row in cur.fetchall()]
    internal: list[tuple] = []
    if visible:
        internal += _children(cur, visible)
    if len(visible) < config.MAX_DELETE:
        # Internal chats past the limit whose parent chat (of the same owner) no longer exists.
        cur.execute(
            f"SELECT c.id, c.user_id, c.updated_at FROM chat c {CHAT_META}"  # noqa: S608 - constant fragments, values are bound
            # NOT EXISTS with OFFSET 0: one index probe on chat's primary key per internal chat (a join made Postgres
            # hash the whole chat table).
            f" WHERE {internal_sql()} AND c.updated_at < %(expired)s AND NOT EXISTS (SELECT 1 FROM chat p"
            f" WHERE p.id = {parent_id_sql()} AND p.user_id = c.user_id OFFSET 0)"
            " ORDER BY c.updated_at LIMIT %(limit)s FOR UPDATE OF c",
            {"expired": expired, "limit": config.MAX_DELETE - len(visible)},
        )
        internal += cur.fetchall()
    seen = {row[0] for row in visible}
    rows = list(visible)
    for row in internal:
        if row[0] not in seen:
            seen.add(row[0])
            rows.append((*row, True))
    return rows


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _delete_orphan_tags(cur, tags_by_user: dict[str, set[str]], linked: bool = False) -> list[tuple[str, str]]:
    """Tags that no remaining chat of the user carries (the chat DELETE route does the same). Returns the
    (tag id, user id) deleted. `linked`: Open WebUI 0.13.5 keeps tags in `resource_tag`, where chats and notes carry them,
    and `delete_unused_tags` (models/tags.py) deletes a tag no row of it names; before, the chats' own meta did."""
    deleted = []
    for user_id, tag_ids in tags_by_user.items():
        for tag_id in tag_ids:
            if linked:
                cur.execute(
                    "DELETE FROM tag WHERE id = %s AND user_id = %s AND NOT EXISTS"
                    " (SELECT 1 FROM resource_tag r WHERE r.user_id = tag.user_id AND r.tag_id = tag.id)"
                    " RETURNING id",
                    (tag_id, user_id),
                )
                if cur.fetchone():
                    deleted.append((tag_id, user_id))
                continue
            # Raw meta text: the id may be stored escaped (\\u00fc) or as is. A match outside the tag
            # list only keeps a tag that could have gone.
            patterns = sorted({_like(json.dumps(tag_id)), _like(json.dumps(tag_id, ensure_ascii=False))})
            cur.execute(
                "SELECT EXISTS (SELECT 1 FROM chat c WHERE c.user_id = %s AND (c.meta::text LIKE ANY(%s)))",
                (user_id, patterns),
            )
            row = cur.fetchone()
            if not (row and row[0]):
                cur.execute("DELETE FROM tag WHERE id = %s AND user_id = %s", (tag_id, user_id))
                deleted.append((tag_id, user_id))
    return deleted


def _chat_link_tags(cur, ids: list[str]) -> dict[str, set[str]]:
    """{user id: tag ids} that `resource_tag` links to the chats `ids` (0.13.5), read before the links are deleted."""
    tags_by_user: dict[str, set[str]] = {}
    cur.execute(
        "SELECT DISTINCT user_id, tag_id FROM resource_tag WHERE resource_type = 'chat' AND resource_id = ANY(%s)",
        (ids,),
    )
    for user_id, tag_id in cur.fetchall():
        tags_by_user.setdefault(user_id, set()).add(tag_id)
    return tags_by_user


def _chat_tags(cur, rows: list[tuple[str, str, int, bool]]) -> dict[str, set[str]]:
    """{user id: tag ids} the chats in `rows` (see _expired_chats) carry, their metas read TAGS_BATCH at a time."""
    tags_by_user: dict[str, set[str]] = {}
    for start in range(0, len(rows), TAGS_BATCH):
        cur.execute(
            f"SELECT c.user_id, CASE WHEN octet_length(cm.m) <= {TAGS_MAX_BYTES} THEN cm.m END"  # noqa: S608 - constant fragments, values are bound
            f" FROM chat c {CHAT_META} WHERE c.id = ANY(%s)",
            ([r[0] for r in rows[start : start + TAGS_BATCH]],),
        )
        for user_id, meta_json in cur.fetchall():
            tags_by_user.setdefault(user_id, set()).update(_tag_ids(meta_json))
    return tags_by_user


def _tag_ids(meta_json: str | None) -> set[str]:
    try:
        meta = json.loads(meta_json) if meta_json else {}
    except ValueError:
        return set()
    tags = meta.get("tags") if isinstance(meta, dict) else None
    if not isinstance(tags, list):
        return set()
    # A NUL cannot be stored in a tag row (Postgres text), and psycopg refuses it as a parameter.
    return {t for t in tags if isinstance(t, str) and t and "\x00" not in t}


def _delete_chat_rows(cur, rows: list[tuple], audit: list[tuple[str, str, str]]) -> None:
    """Delete the chats in `rows` ((id, user_id, ...), locked by the caller) with what the chat DELETE route removes,
    and write `audit` ((chat id, user id, reason)). The caller commits."""
    from psycopg import sql

    ids = [r[0] for r in rows]
    # 0.13.5 moved a chat's tags from meta.tags into resource_tag rows (migration b7d4f1a2c960); the chat DELETE
    # route removes the links and then the tags nothing else uses (models/tags.py delete_resource_tags).
    linked = _table_exists(cur, "resource_tag")
    tags_by_user = _chat_link_tags(cur, ids) if linked else _chat_tags(cur, rows)
    if _table_exists(cur, "automation_run"):
        cur.execute("UPDATE automation_run SET chat_id = NULL WHERE chat_id = ANY(%s)", (ids,))
    for table in CHAT_CHILD_TABLES:
        if _table_exists(cur, table):
            cur.execute(sql.SQL("DELETE FROM {} WHERE chat_id = ANY(%s)").format(sql.Identifier(table)), (ids,))
    delete_resource_comments(cur, "chat", ids)
    if linked:
        cur.execute("DELETE FROM resource_tag WHERE resource_type = 'chat' AND resource_id = ANY(%s)", (ids,))
    cur.execute("DELETE FROM chat WHERE id = ANY(%s)", (ids,))
    if _table_exists(cur, NOTICE_TABLE):
        cur.execute(sql.SQL("DELETE FROM {} WHERE chat_id = ANY(%s)").format(sql.Identifier(NOTICE_TABLE)), (ids,))
    record(cur, "retention", "chat", audit, "")
    if _table_exists(cur, "tag"):
        record(
            cur,
            "retention",
            "tag",
            _delete_orphan_tags(cur, tags_by_user, linked),
            "no remaining chat or note carries it",
        )


_NOTE_ID_RE = r'"note_id"\s{0,64}:\s{0,64}"([^"]{0,255})"'


def note_chat_sql(meta: str = "cm.m", doc: str = "c.meta") -> str:
    """SQL: the chat whose meta is `doc` (json) and `meta` as text (see internal_sql) is the internal chat of a note."""
    return (
        f"coalesce(CASE WHEN {_json_ok(meta)} THEN ({doc} -> 'internal')::text = 'true'"
        f" AND ({doc} ->> 'type') = 'note'"
        f" ELSE {_search(_INTERNAL_RE, meta)} AND {_search(_NOTE_RE, meta)} END, false)"
    )


def note_id_sql(meta: str = "cm.m", doc: str = "c.meta") -> str:
    """SQL: the note id of the chat whose meta is `doc` (json) and `meta` as text (see internal_sql), or NULL."""
    pattern = _pattern(_NOTE_ID_RE)
    return (
        f"(CASE WHEN {_json_ok(meta)} THEN {doc} ->> 'note_id'"  # noqa: S608 - this module's constants
        f" ELSE (SELECT substring(g.piece from {pattern}) FROM {db.text_pieces(meta, MATCH_MAX)}"
        f" WHERE g.piece ~ {pattern} ORDER BY g.pos LIMIT 1) END)"
    )


def clean_note_chat_orphans(conn) -> int:
    """Delete the internal chats of notes that no longer exist (0.13.5 `DELETE /api/v1/notes/{id}/delete` deletes
    them after the note; when that fails, e.g. on a chat whose meta holds a NUL, they stay). At most MAX_DELETE per
    run, the chats' own tags, files and comments go as for any deleted chat. Returns 0."""
    with conn.cursor() as cur:
        if not (_table_exists(cur, "note") and _table_exists(cur, "chat")):
            conn.rollback()
            return 0
        cur.execute(
            f"SELECT c.id, c.user_id, c.updated_at FROM chat c {CHAT_META}"  # noqa: S608 - constant fragments, values are bound
            f" WHERE {note_chat_sql()} AND {note_id_sql()} IS NOT NULL AND NOT EXISTS"
            f" (SELECT 1 FROM note n WHERE n.id = {note_id_sql()} OFFSET 0)"
            " ORDER BY c.updated_at LIMIT %s FOR UPDATE OF c",
            (config.MAX_DELETE,),
        )
        rows = cur.fetchall()
        if not rows:
            conn.rollback()
            return 0
        print(
            f"retention: {len(rows)} internal chat(s) of deleted notes to delete{config.dry_tag(config.DRY_RUN)}",
            flush=True,
        )
        if config.DRY_RUN:
            conn.rollback()
            return 0
        _delete_chat_rows(cur, rows, [(r[0], r[1], "internal chat of a note that no longer exists") for r in rows])
    conn.commit()
    return 0


def delete_expired_chats(conn, now: int) -> None:
    """Delete chats past the limit whose notice is old enough and still valid, oldest first."""

    with conn.cursor() as cur:
        rows = _expired_chats(cur, now)
        visible = [r for r in rows if not r[3]]
        print(
            f"retention: {len(visible)} chat(s) and {len(rows) - len(visible)} internal chat(s) to delete"
            f"{_retention_dry() if rows else ''}",
            flush=True,
        )
        for chat_id, user_id, updated, _ in visible:
            print(
                f"retention: delete chat {chat_id} of user {user_id}, last used {_date(updated)}{_retention_dry()}",
                flush=True,
            )
        if not rows or _retention_dry_run():
            conn.rollback()
            return
        _delete_chat_rows(cur, rows, _audit_rows(rows))
    conn.commit()


def _audit_rows(rows: list[tuple[str, str, int, bool]]) -> list[tuple[str, str, str]]:
    """(chat id, user id, reason) for the audit log of the chats in `rows` (see _expired_chats). Pure."""
    return [
        (
            chat_id,
            user_id,
            f"internal chat, unused since {_date(updated)}"
            if internal
            else f"unused since {_date(updated)}, noticed {config.RETENTION_NOTICE_DAYS:g}+ days ago",
        )
        for chat_id, user_id, updated, internal in rows
    ]


def delete_stale_notices(conn) -> None:
    """Notices of chats that no longer exist (deleted by their owner)."""
    if _retention_dry_run():
        return
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM bebbi_bot_retention_notice n WHERE NOT EXISTS (SELECT 1 FROM chat c WHERE c.id = n.chat_id)"
        )
    conn.commit()


def clean_comment_orphans(conn) -> int:
    """Comments, reactions, inbox notifications and chat view states of a chat, skill or automation that is gone.

    Open WebUI 0.13 deletes them with the parent (models/comments.py delete_resource_comments), and the janitor's
    SQL deletions do the same, so this only picks up what a deletion left behind (a restore, an earlier janitor, a
    failed cascade). At most MAX_DELETE rows per table and run, in batches. Returns 0.
    """
    from psycopg import sql

    with conn.cursor() as cur:
        plan = comment_orphans(cur)
    conn.commit()
    for table, key, cond in plan:
        left, total = config.MAX_DELETE, 0
        while left > 0:
            batch = min(ORPHAN_BATCH, left)
            with conn.cursor() as cur:
                tbl = sql.Identifier(table)
                if config.DRY_RUN:
                    cur.execute(
                        sql.SQL("SELECT count(*) FROM (SELECT 1 FROM {} t WHERE {} LIMIT %s) s").format(tbl, cond),
                        (left,),
                    )
                    row = cur.fetchone()
                    total = row[0] if row else 0
                    conn.rollback()
                    break
                cur.execute(
                    sql.SQL(
                        "DELETE FROM {tbl} WHERE ctid IN (SELECT t.ctid FROM {tbl} t WHERE {where} LIMIT %s)"
                        " RETURNING {key}, {owner}"
                    ).format(
                        tbl=tbl,
                        where=cond,
                        key=sql.Identifier(key),
                        owner=sql.Literal("") if table == "access_grant" else sql.Identifier("user_id"),
                    ),
                    (batch,),
                )
                rows = cur.fetchall()
                record(cur, "retention", table, rows, "its chat, skill or automation no longer exists")
            conn.commit()
            total += len(rows)
            left -= batch
            if len(rows) < batch:
                break
        if total:
            print(
                f"retention: {'would delete' if config.DRY_RUN else 'deleted'} {total} orphaned {table} row(s)",
                flush=True,
            )
    return 0


def delete_old_feedback(conn, now: int) -> None:
    """Feedback rows hold a snapshot of the rated chat; they expire like chats."""
    cutoff = now - int(config.RETENTION_DAYS * DAY)
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM feedback WHERE updated_at < %s", (cutoff,))
        row = cur.fetchone()
        count = row[0] if row else 0
        print(
            f"retention: {count} feedback row(s) older than {config.RETENTION_DAYS:g} days{_retention_dry() if count else ''}",
            flush=True,
        )
        if count and not _retention_dry_run():
            cur.execute("DELETE FROM feedback WHERE updated_at < %s RETURNING id, user_id", (cutoff,))
            record(cur, "retention", "feedback", cur.fetchall(), f"older than {config.RETENTION_DAYS:g} days")
    conn.commit()


def clean_chats(conn) -> int:
    """Chat retention (see above). Returns 1 on errors."""
    if config.RETENTION_DAYS <= 0:
        print("retention: off (RETENTION_DAYS)", flush=True)
        return 0
    error = retention_config_error()
    if error:
        print(f"ERROR retention: {error}", flush=True)
        return 1
    mail_error = mail_config_error()
    if mail_error and not _retention_dry_run():
        print(f"ERROR retention: {mail_error}, users could not be warned", flush=True)
        return 1
    rc = 0
    if mail_error:
        print(f"retention: {mail_error}; needed before the dry run is switched off", flush=True)
    elif _retention_dry_run():
        rc = check_relay("retention")
    if not _notice_table_ready(conn):
        return 1
    now = int(time.time())
    rc |= send_notices(conn, find_notices_due(conn, now), now)
    delete_expired_chats(conn, now)
    delete_stale_notices(conn)
    delete_old_feedback(conn, now)
    return rc
