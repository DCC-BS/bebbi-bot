"""Governance manager: reminders, duties mails, weekly report to DCC and cleanup (docs/governance.md)."""

import functools
import time
from collections.abc import Callable
from email.message import EmailMessage

from bebbi_bot_governance import (
    mail as gov_mail,
    mail_texts as texts,
    org,
    policy,
)
from kdkp_seeder.janitor import config
from kdkp_seeder.janitor.bebbi_bot_tables import (
    DAY,
    SCHEDULE_SLACK,
    _gov_event,
    _record_event,
    bebbi_bot_schema_version,
)
from kdkp_seeder.janitor.db import column, gone, owner_gone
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

# docs/governance.md. The tables are created by the governance hook in the Open WebUI image
# (image/site-packages/bebbi_bot_governance/store.py); until it ran once, this step does nothing. Every mail is recorded
# as a bebbi_bot_gov_event, which is what keeps the next run from sending it again.
# Deadlines, intervals and limits: bebbi_bot_governance/policy.py.
# Requests that still need the duties mail: anything not withdrawn or rejected. Requests of the kind "recorded" get
# none: DCC recorded a grant from before the page, whose duties went out then.
DUTIES_MAIL_STATUSES = policy.DUTIES_MAIL_STATUSES
# The governance step reads the role request kind (migration 4); with older tables it waits for the Open WebUI image.
# Chat retention needs less (bebbi_bot_tables.BEBBI_BOT_SCHEMA_VERSION) and is not held up by this.
GOVERNANCE_SCHEMA_VERSION = 4


def _governance_dry_run() -> bool:
    return config.DRY_RUN or config.GOVERNANCE_DRY_RUN


def _governance_dry() -> str:
    return config.dry_tag(_governance_dry_run())


def governance_url() -> str:
    return gov_mail.governance_url(config.WEBUI_URL)


def reminder_mail(to: str, name: str, items: list[tuple[str, str, int | None]]) -> EmailMessage:
    """Reminder to one owner; `items` are (knowledge base name, status, next_due_at)."""
    lines = [
        texts.REMINDER_ITEM.format(
            name=one_line(kb, texts.REMINDER_ITEM_UNNAMED),
            status=texts.STATUS_LABEL[status],
            due=texts.REMINDER_ITEM_DUE.format(date=_date(due)) if due else "",
        )
        for kb, status, due in items
    ]
    body = texts.REMINDER_BODY.format(
        name=one_line(name, ""), items="\n".join(lines), url=governance_url(), footer=texts.FOOTER, **texts.LINKS
    )
    return _mail(to, texts.REMINDER_SUBJECT, body)


def duties_mail(to: str, name: str, duties: str, status: str = "requested", kind: str = "request") -> EmailMessage:
    """bebbi_bot_governance/mail.py duties_mail with the janitor's sender and address."""
    return gov_mail.duties_mail(config.MAIL_FROM, config.WEBUI_URL, to, name, duties, status, kind)


def ack_mail(to: str, name: str) -> EmailMessage:
    """bebbi_bot_governance/mail.py ack_mail with the janitor's sender and address."""
    return gov_mail.ack_mail(config.MAIL_FROM, config.WEBUI_URL, to, name)


def _section(title: str, rows: list[str]) -> str:
    if not rows:
        return ""
    shown = rows[: policy.REPORT_LIMIT]
    more = "\n" + texts.REPORT_SECTION_MORE.format(n=len(rows) - len(shown)) if len(rows) > len(shown) else ""
    return f"{title} ({len(rows)})\n" + "\n".join(f"- {r}" for r in shown) + more + "\n\n"


def report_mail(to: str, findings: dict[str, list[str]]) -> EmailMessage:
    names = {"grace": policy.UNDECLARED_GRACE_DAYS, "group": config.KNOWLEDGE_ADMIN_GROUP}
    sections = "".join(_section(title.format(**names), findings[key]) for key, title in texts.REPORT_SECTIONS.items())
    body = texts.REPORT_BODY.format(sections=sections, url=governance_url(), footer=texts.FOOTER, **texts.LINKS)
    return _mail(to, texts.REPORT_SUBJECT, body)


def governance_cleanup(conn) -> None:
    """Declarations of deleted knowledge bases; org units and role requests of deleted users."""
    from psycopg import sql

    with conn.cursor() as cur:
        for table, where in (
            ("bebbi_bot_gov_declaration", gone(column("bebbi_bot_gov_declaration", "knowledge_id"), "knowledge")),
            ("bebbi_bot_gov_user_org", owner_gone("bebbi_bot_gov_user_org")),
            ("bebbi_bot_gov_role_request", owner_gone("bebbi_bot_gov_role_request")),
        ):
            tbl = sql.Identifier(table)
            cur.execute(sql.SQL("SELECT count(*) FROM {} WHERE {}").format(tbl, where))
            row = cur.fetchone()
            if row and row[0]:
                print(f"governance: delete {row[0]} {table} row(s) of deleted owners{_governance_dry()}", flush=True)
                if not _governance_dry_run():
                    cur.execute(sql.SQL("DELETE FROM {} WHERE {}").format(tbl, where))
    conn.commit()


def find_reminders(conn, now: int) -> dict[str, Recipient]:
    """Owners to remind: knowledge bases due within policy.DUE_SOON_DAYS, overdue, or undeclared after the grace
    period, for owners not reminded in the last policy.REMIND_EVERY_DAYS (one mail lists all of theirs; the
    event's subject is the owner who got it). Items are (id, name, next_due_at)."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT k.user_id, coalesce(u.email, ''), coalesce(u.name, ''), k.id, coalesce(k.name, ''), d.next_due_at,"
            " coalesce(o.given_name, '')"
            ' FROM knowledge k JOIN "user" u ON u.id = k.user_id'
            " LEFT JOIN bebbi_bot_gov_declaration d ON d.knowledge_id = k.id"
            " LEFT JOIN bebbi_bot_gov_user_org o ON o.user_id = k.user_id"
            " WHERE ((d.knowledge_id IS NULL AND k.created_at < %(grace)s) OR d.next_due_at <= %(soon)s)"
            " AND NOT EXISTS (SELECT 1 FROM bebbi_bot_gov_event e WHERE e.kind = 'reminder' AND e.subject = k.user_id"
            " AND e.at > %(recent)s)"
            " ORDER BY k.user_id, k.name",
            {
                "grace": now - policy.UNDECLARED_GRACE_DAYS * DAY,
                "soon": now + policy.DUE_SOON_DAYS * DAY,
                "recent": now - policy.REMIND_EVERY_DAYS * DAY + SCHEDULE_SLACK,
            },
        )
        rows = cur.fetchall()
    conn.commit()
    due: dict[str, Recipient] = {}
    for user_id, email, name, kid, kname, next_due, given in rows:
        due.setdefault(user_id, Recipient(email, first_name(name, given), [])).items.append((kid, kname, next_due))
    return due


def find_new_role_requests(conn, now: int) -> list[tuple[str, str, str, str, str, str, str]]:
    """(request id, user id, email, first name, accepted duties text, status, kind) of requests whose duties mail has
    not gone out. One the relay refused for good is tried again after policy.DUTIES_RETRY_DAYS (and listed in the
    report)."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT r.id, r.user_id, coalesce(u.email, ''), coalesce(u.name, ''), r.duties_text, r.status, r.kind,"
            " coalesce(o.given_name, '')"
            ' FROM bebbi_bot_gov_role_request r JOIN "user" u ON u.id = r.user_id'
            " LEFT JOIN bebbi_bot_gov_user_org o ON o.user_id = r.user_id WHERE r.status = ANY(%s)"
            " AND r.kind <> 'recorded'"
            " AND NOT EXISTS (SELECT 1 FROM bebbi_bot_gov_event e WHERE e.subject = r.id AND (e.kind = 'duties_mail'"
            " OR (e.kind = 'duties_mail_refused' AND e.at > %s)))"
            " ORDER BY r.created_at LIMIT %s",
            (list(DUTIES_MAIL_STATUSES), now - policy.DUTIES_RETRY_DAYS * DAY + SCHEDULE_SLACK, config.MAX_NOTICES),
        )
        rows = cur.fetchall()
    conn.commit()
    return [
        (rid, uid, email, first_name(name, given), duties, st, kind)
        for rid, uid, email, name, duties, st, kind, given in rows
    ]


def find_ack_mails(conn) -> list[tuple[str, str, str]]:
    """(user id, email, first name) of knowledge admins DCC asked to mail (event ack_mail_requested) since their last
    mail or refusal, who are still in the group without a granted request. A refused mail is not retried: DCC sees
    the refusal on the page and may ask again."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT u.id, coalesce(u.email, ''), coalesce(u.name, ''), coalesce(o.given_name, '') FROM \"user\" u"
            " LEFT JOIN bebbi_bot_gov_user_org o ON o.user_id = u.id"
            " WHERE EXISTS (SELECT 1 FROM bebbi_bot_gov_event q WHERE q.kind = 'ack_mail_requested' AND q.subject = u.id"
            " AND NOT EXISTS (SELECT 1 FROM bebbi_bot_gov_event m WHERE m.subject = u.id"
            " AND m.kind IN ('ack_mail', 'ack_mail_refused') AND m.at >= q.at))"
            ' AND EXISTS (SELECT 1 FROM group_member gm JOIN "group" g ON g.id = gm.group_id'
            " WHERE gm.user_id = u.id AND g.name = %s)"
            " AND NOT EXISTS (SELECT 1 FROM bebbi_bot_gov_role_request r WHERE r.user_id = u.id AND r.status = 'granted')"
            " ORDER BY u.id LIMIT %s",
            (config.KNOWLEDGE_ADMIN_GROUP, config.MAX_NOTICES),
        )
        rows = cur.fetchall()
    conn.commit()
    return [(uid, email, first_name(name, given)) for uid, email, name, given in rows]


def governance_findings(conn, now: int) -> dict[str, list[str]]:
    """What the weekly report lists, names on one line each. Nothing here changes data."""
    out: dict[str, list[str]] = {}

    def who(name: str, email: str) -> str:
        return f"{one_line(name, texts.REPORT_UNKNOWN_USER)}, {one_line(email, '-')}"

    with conn.cursor() as cur:
        base = (
            "SELECT coalesce(k.name, ''), coalesce(u.name, ''), coalesce(u.email, ''), d.next_due_at FROM knowledge k"
            ' LEFT JOIN "user" u ON u.id = k.user_id LEFT JOIN bebbi_bot_gov_declaration d ON d.knowledge_id = k.id'
        )
        cur.execute(base + " WHERE d.next_due_at <= %s ORDER BY d.next_due_at", (now,))
        out["overdue"] = [
            texts.REPORT_OVERDUE_ITEM.format(name=one_line(k, texts.REPORT_UNNAMED), who=who(n, e), date=_date(due))
            for k, n, e, due in cur.fetchall()
        ]
        cur.execute(
            base + " WHERE d.knowledge_id IS NULL AND k.created_at < %s ORDER BY k.created_at",
            (now - policy.UNDECLARED_GRACE_DAYS * DAY,),
        )
        out["missing"] = [
            texts.REPORT_NAMED_ITEM.format(name=one_line(k, texts.REPORT_UNNAMED), who=who(n, e))
            for k, n, e, _ in cur.fetchall()
        ]
        cur.execute(
            base  # noqa: S608 - constant SQL
            + " WHERE d.personal_data AND EXISTS (SELECT 1 FROM access_grant g WHERE g.resource_type = 'knowledge'"
            " AND g.resource_id = k.id AND g.principal_id = '*') ORDER BY k.name"
        )
        out["pool"] = [
            texts.REPORT_NAMED_ITEM.format(name=one_line(k, texts.REPORT_UNNAMED), who=who(n, e))
            for k, n, e, _ in cur.fetchall()
        ]
        cur.execute(
            "SELECT coalesce(u.name, ''), coalesce(u.email, ''), r.status, r.created_at FROM bebbi_bot_gov_role_request r"
            ' LEFT JOIN "user" u ON u.id = r.user_id WHERE r.status IN (%s, %s) ORDER BY r.created_at',
            ("requested", "approved"),
        )
        out["requests"] = [
            texts.REPORT_REQUEST_ITEM.format(who=who(n, e), status=texts.REPORT_REQUEST_STATUS[st], date=_date(at))
            for n, e, st, at in cur.fetchall()
        ]
        # DISTINCT: Open WebUI group names are not unique (a local group may share the synced name).
        cur.execute(
            "SELECT DISTINCT coalesce(u.name, ''), coalesce(u.email, '') FROM group_member gm"
            ' JOIN "group" g ON g.id = gm.group_id JOIN "user" u ON u.id = gm.user_id WHERE g.name = %s'
            " AND NOT EXISTS (SELECT 1 FROM bebbi_bot_gov_role_request r WHERE r.user_id = gm.user_id AND r.status = 'granted')"
            # Handed the role back on the page: leaves the group with the next login (store.returned_users).
            " AND NOT EXISTS (SELECT 1 FROM bebbi_bot_gov_event e WHERE e.kind = 'role_return' AND e.subject = gm.user_id"
            " AND e.at > %s)"
            " ORDER BY 1",
            (config.KNOWLEDGE_ADMIN_GROUP, now - policy.GRANT_PENDING_DAYS * DAY),
        )
        out["members"] = [who(n, e) for n, e in cur.fetchall()]
        # The other way round: granted here, but never seen in the group although the user has used Bebbi Bot
        # since. The group arrives with the next login, and sessions last up to four weeks, so this is a hint to
        # check, not proof that Entra was missed. Someone who never comes back is not listed.
        cur.execute(
            "SELECT coalesce(u.name, ''), coalesce(u.email, ''), r.updated_at FROM bebbi_bot_gov_role_request r"
            " JOIN \"user\" u ON u.id = r.user_id WHERE r.status = 'granted' AND r.updated_at < %s"
            " AND u.last_active_at > r.updated_at"
            ' AND NOT EXISTS (SELECT 1 FROM group_member gm JOIN "group" g ON g.id = gm.group_id'
            " WHERE gm.user_id = r.user_id AND g.name = %s)"
            " AND NOT EXISTS (SELECT 1 FROM bebbi_bot_gov_event e WHERE e.kind = 'grant_applied' AND e.subject = r.id)"
            " ORDER BY r.updated_at",
            (now - policy.GRANT_CHECK_DAYS * DAY, config.KNOWLEDGE_ADMIN_GROUP),
        )
        out["granted_missing"] = [
            texts.REPORT_GRANTED_MISSING_ITEM.format(who=who(n, e), date=_date(at)) for n, e, at in cur.fetchall()
        ]
        cur.execute(
            "SELECT DISTINCT coalesce(u.name, ''), coalesce(u.email, ''), r.created_at FROM bebbi_bot_gov_role_request r"
            ' JOIN "user" u ON u.id = r.user_id JOIN bebbi_bot_gov_event e ON e.subject = r.id'
            " AND e.kind = 'duties_mail_refused' WHERE r.status = ANY(%s) AND NOT EXISTS (SELECT 1 FROM bebbi_bot_gov_event d"
            " WHERE d.subject = r.id AND d.kind = 'duties_mail') ORDER BY r.created_at",
            (list(DUTIES_MAIL_STATUSES),),
        )
        out["duties_refused"] = [
            texts.REPORT_DUTIES_REFUSED_ITEM.format(who=who(n, e), date=_date(at)) for n, e, at in cur.fetchall()
        ]
    conn.commit()
    return out


def record_applied_grants(conn) -> None:
    """Remember once that a granted role reached the group, so a later removal in Entra is not reported as a
    grant that was never applied."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT r.id FROM bebbi_bot_gov_role_request r WHERE r.status = 'granted'"
            ' AND EXISTS (SELECT 1 FROM group_member gm JOIN "group" g ON g.id = gm.group_id'
            " WHERE gm.user_id = r.user_id AND g.name = %s)"
            " AND NOT EXISTS (SELECT 1 FROM bebbi_bot_gov_event e WHERE e.kind = 'grant_applied' AND e.subject = r.id)",
            (config.KNOWLEDGE_ADMIN_GROUP,),
        )
        for (request_id,) in cur.fetchall():
            _gov_event(cur, "grant_applied", request_id)
    conn.commit()


def _report_due(conn, now: int) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT EXISTS (SELECT 1 FROM bebbi_bot_gov_event WHERE kind = 'weekly_report' AND at > %s)",
            (now - policy.REPORT_EVERY_DAYS * DAY + SCHEDULE_SLACK,),
        )
        row = cur.fetchone()
    conn.commit()
    return not (row and row[0])


def clean_governance(conn) -> int:
    """Governance manager (see above). Returns 1 on errors."""
    version = bebbi_bot_schema_version(conn)
    if version < GOVERNANCE_SCHEMA_VERSION:
        print(
            f"governance: bebbi_bot_ tables at version {version}, need {GOVERNANCE_SCHEMA_VERSION}"
            " (the Open WebUI image migrates them at startup); nothing to do",
            flush=True,
        )
        return 0
    governance_cleanup(conn)
    # Also in the governance dry run (only DRY_RUN skips it): it only notes what the janitor saw, and a role
    # removed in Entra during the dry-run weeks would otherwise be reported as never applied after go-live.
    if not config.DRY_RUN:
        record_applied_grants(conn)
    now = int(time.time())
    reminders = find_reminders(conn, now)
    requests = find_new_role_requests(conn, now)
    acks = find_ack_mails(conn)
    findings = governance_findings(conn, now)
    report = any(findings.values()) and _report_due(conn, now)
    print(
        f"governance: reminders to {len(reminders)} owner(s), {len(requests)} duties mail(s),"
        f" {len(acks)} confirmation mail(s), weekly report {'due' if report else 'not due'}{_governance_dry()}",
        flush=True,
    )
    for user_id, recipient in reminders.items():
        print(
            f"governance: remind user {user_id}: {len(recipient.items)} knowledge base(s){_governance_dry()}",
            flush=True,
        )
    mail_error = mail_config_error()
    if _governance_dry_run():
        if mail_error:
            print(f"governance: {mail_error}; needed before the dry run is switched off", flush=True)
            return 0
        return check_relay("governance")
    if not (reminders or requests or acks or report):
        return 0
    if mail_error:
        print(f"ERROR governance: {mail_error}, reminders and reports cannot be sent", flush=True)
        return 1
    with Mailer("governance") as mailer:
        if not mailer.open():
            return 1
        return _send_governance_mails(conn, mailer, reminders, requests, findings if report else None, now, acks)


def _settle(conn, result: str | None, kind: str, subject: str, data: dict, refusals: list, refused_kind: str) -> int:
    """Record one governance mail by its result; returns 1 on errors.

    Not sent (FAILED): nothing recorded, tried again on the next run. Refused (UNDELIVERABLE, REFUSED):
    recorded with the result, so it is not retried every night, but only through `refusals`
    (_record_refusals); REFUSED as `refused_kind`, which may retry later. No usable address (None): recorded,
    there is nothing to send."""
    if result == FAILED:
        return 1
    if result in (UNDELIVERABLE, REFUSED):
        event = refused_kind if result == REFUSED else kind
        refusals.append(functools.partial(_record_event, conn, event, subject, {**data, "result": result}))
    else:
        _record_event(conn, kind, subject, data)
    return int(result == REFUSED)


def _send_governance_mails(
    conn, mailer: Mailer, reminders: dict[str, Recipient], requests: list, findings, now: int, acks: list | None = None
) -> int:
    """Send and record the mails clean_governance found due; `findings` None: no report. Returns 1 on errors.

    The weekly report must really go out (its address is configuration, not a user's)."""
    rc = 0
    refusals: list[Callable[[], None]] = []
    for user_id, recipient in reminders.items():
        items = [(name or "", org.status(due, now), due) for _, name, due in recipient.items]
        result = None
        if mailable(recipient.email):
            result = mailer.send(reminder_mail(recipient.email, recipient.name, items), f"reminder to {user_id}")
        kids = [kid for kid, _, _ in recipient.items]
        rc |= _settle(conn, result, "reminder", user_id, {"knowledge": kids}, refusals, "reminder")
    for request_id, user_id, email, name, duties, status, kind in requests:
        result = None
        if mailable(email):
            result = mailer.send(duties_mail(email, name, duties, status, kind), f"duties mail to {user_id}")
        rc |= _settle(conn, result, "duties_mail", request_id, {"to": user_id}, refusals, "duties_mail_refused")
    for user_id, email, name in acks or []:
        result = None
        if mailable(email):
            result = mailer.send(ack_mail(email, name), f"confirmation mail to {user_id}")
        # Anything but SENT is a refusal the page shows ("Mail abgelehnt"); FAILED is tried again on the next run.
        kind = "ack_mail" if result == SENT else "ack_mail_refused"
        rc |= _settle(conn, result, kind, user_id, {}, refusals, "ack_mail_refused")
    if findings is not None:
        report_to = config.BEBBI_BOT_GOVERNANCE_REPORT_TO or config.MAIL_FROM
        if mailer.send(report_mail(report_to, findings), "weekly report") == SENT:
            _record_event(conn, "weekly_report", "weekly", {k: len(v) for k, v in findings.items()})
            print(f"governance: weekly report sent to {report_to}", flush=True)
        else:
            print(f"ERROR governance: weekly report to {report_to} not delivered", flush=True)
            rc = 1
    return rc | _record_refusals("governance", mailer, refusals)
