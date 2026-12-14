"""Tests for kdkp_seeder/janitor/retention.py."""

import json

import pytest
from kdkp_seeder.janitor import config, mail, retention

from tests.seeder.janitor.support import DAY, NOW


def test_a_chat_is_deleted_a_year_after_its_last_use_when_the_notice_came_early_enough(retention_on):
    updated = NOW - 350 * DAY

    assert retention.deletion_date(updated, notified_at=NOW) == updated + 365 * DAY


def test_a_chat_is_never_deleted_sooner_than_the_notice_period_after_the_notice(retention_on):
    # First run after the rollout: the chat is two years old, the user learns of it today.
    assert retention.deletion_date(NOW - 730 * DAY, notified_at=NOW) == NOW + 14 * DAY


def test_notice_mail_lists_each_chat_with_its_deletion_date(retention_on):
    chats = [("c-budget", "Budget 2026", NOW - 350 * DAY), ("c-offerte", "Offerte", NOW - 400 * DAY)]

    message = retention.notice_mail("anna@test.local", "Anna Muster", chats, notified_at=NOW)

    body = message.get_content()
    assert message["To"] == "anna@test.local"
    assert message["From"] == "Bebbi Bot <noreply@test.local>"
    assert "2 Chats" in message["Subject"]
    # The subject names the earliest deletion: the old chat goes after the notice period.
    assert "29.01.2027" in message["Subject"]
    assert "Hallo Anna Muster\n" in body
    # Links, not titles: a title may hold personal data.
    assert "https://chat.test/c/c-budget" in body and "https://chat.test/c/c-offerte" in body
    assert "Budget 2026" not in body and "Offerte" not in body
    assert "30.01.2027" in body  # last use of "Budget 2026" plus a year
    assert "exportiere ihn" in body and "keine Garantie" in body and "Backup" in body
    assert "beginnt die Frist von vorne" not in body
    assert "#wichtige-hinweise-f%C3%BCr-die-nutzung-von-bebbi-bot-chatbots" in body
    assert "#9.5-keine-ablage-und-l%C3%B6schfristen" in body
    assert "Liebe Grüsse\nDCC Data Competence Center am Statistischen Amt" in body


def test_notice_mail_says_that_more_chats_get_their_own_notice(retention_on):
    body = retention.notice_mail("a@test.local", "A", [("c1", "Chat", NOW - 360 * DAY)], NOW, more=5).get_content()

    assert "- und 5 weitere Chats, die ebenfalls gelöscht werden: Sie folgen in einer eigenen Nachricht" in body


def test_without_webui_url_a_notice_names_chats_by_title(retention_on, monkeypatch):
    monkeypatch.setattr(config, "WEBUI_URL", "")
    chats = [("c1", "x\ny" + "z" * 500, NOW), ("c2", "", NOW)]

    body = retention.notice_mail("a@test.local", "A", chats, notified_at=NOW).get_content()

    line = next(ln for ln in body.splitlines() if ln.startswith("- x"))
    assert len(line) < 200  # shortened, on one line
    assert "- Neuer Chat (" in body


def test_a_chat_id_cannot_break_out_of_its_link(retention_on):
    body = retention.notice_mail("a@test.local", "A", [("a b/../?x", "T", NOW)], notified_at=NOW).get_content()

    assert "https://chat.test/c/a%20b%2F..%2F%3Fx (" in body


def test_only_the_chats_a_notice_names_count_as_noticed(retention_on, fake_smtp, monkeypatch):
    marked = []
    monkeypatch.setattr(
        retention, "_mark_noticed", lambda conn, user_id, chats, now: marked.extend(c[0] for c in chats)
    )
    items = [(f"c{i}", f"Chat {i}", NOW - (400 - i) * DAY) for i in range(config.NOTICE_LIST_LIMIT + 5)]

    assert retention.send_notices(None, {"u1": mail.Recipient("a@test.local", "A", items)}, NOW) == 0
    assert marked == [c[0] for c in items[: config.NOTICE_LIST_LIMIT]]
    assert f"/c/c{config.NOTICE_LIST_LIMIT} " not in fake_smtp.bodies[0]
    assert f"/c/c{config.NOTICE_LIST_LIMIT - 1} " in fake_smtp.bodies[0]


def test_retention_is_off_by_default_and_needs_no_mail_settings(monkeypatch):
    monkeypatch.setattr(config, "RETENTION_DAYS", 0.0)
    monkeypatch.setattr(config, "SMTP_HOST", "")

    assert retention.retention_config_error() is None


@pytest.mark.parametrize(("notice_days", "needle"), [(400.0, "NOTICE"), (0.0, "at least 1")])
def test_invalid_notice_period_is_a_config_error(retention_on, monkeypatch, notice_days, needle):
    monkeypatch.setattr(config, "RETENTION_NOTICE_DAYS", notice_days)

    assert needle in retention.retention_config_error()


@pytest.mark.parametrize(("field", "needle"), [("SMTP_HOST", "SMTP_HOST"), ("MAIL_FROM", "MAIL_FROM")])
def test_live_retention_refuses_to_run_without_a_way_to_warn_users(retention_on, monkeypatch, field, needle, capsys):
    monkeypatch.setattr(config, field, "")
    monkeypatch.setattr(config, "DRY_RUN", False)

    assert retention.clean_chats(conn=None) == 1  # before any database access
    assert needle in capsys.readouterr().out


def test_retention_dry_run_needs_no_mail_settings_yet(retention_on, monkeypatch):
    # The rollout starts with the dry run, before the SMTP secrets are in place.
    monkeypatch.setattr(config, "SMTP_HOST", "")
    monkeypatch.setattr(config, "DRY_RUN", False)
    monkeypatch.setattr(config, "RETENTION_DRY_RUN", True)
    steps = []
    monkeypatch.setattr(retention, "_notice_table_ready", lambda conn: steps.append("ready") or True)
    monkeypatch.setattr(retention, "delete_stale_notices", lambda conn: steps.append("stale"))
    monkeypatch.setattr(retention, "find_notices_due", lambda conn, now: {})
    monkeypatch.setattr(retention, "delete_expired_chats", lambda conn, now: steps.append("delete"))
    monkeypatch.setattr(retention, "delete_old_feedback", lambda conn, now: steps.append("feedback"))

    assert retention.clean_chats(conn=None) == 0
    assert steps == ["ready", "delete", "stale", "feedback"]


def test_mails_carry_a_date_header(retention_on):
    message = retention.notice_mail("a@test.local", "A", [("c1", "Budget", NOW - 350 * DAY)], notified_at=NOW)

    assert message["Date"]
    assert message["Message-ID"].endswith("@test.local>")


@pytest.mark.parametrize("epoch", [10**20, -(10**20)])
def test_an_impossible_chat_date_does_not_stop_the_mails(retention_on, epoch):
    body = retention.notice_mail("a@test.local", "A", [("c1", "Import", epoch)], notified_at=NOW).get_content()

    assert "https://chat.test/c/c1" in body


def test_tags_that_postgres_cannot_store_are_ignored():
    meta = json.dumps({"tags": ["budget", "a\u0000b", "", 3]})  # JSON escapes the NUL as \u0000

    assert retention._tag_ids(meta) == {"budget"}


def test_a_single_chat_gets_a_singular_subject(retention_on):
    message = retention.notice_mail("a@test.local", "A", [("c1", "Budget", NOW - 350 * DAY)], notified_at=NOW)

    assert message["Subject"].startswith("Bebbi Bot: 1 Chat wird ab dem")


def test_retention_audit_gives_the_reason_without_content(retention_on):
    rows = [("c1", "u1", 1_700_000_000, False), ("c2", "u1", 1_700_000_000, True)]

    assert retention._audit_rows(rows) == [
        ("c1", "u1", "unused since 14.11.2023, noticed 14+ days ago"),
        ("c2", "u1", "internal chat, unused since 14.11.2023"),
    ]


def test_live_retention_waits_for_the_image_to_migrate_the_tables(retention_on, monkeypatch, capsys):
    monkeypatch.setattr(config, "DRY_RUN", False)
    monkeypatch.setattr(retention, "bebbi_bot_schema_version", lambda conn: 0)

    assert retention._notice_table_ready(conn=None) is False
    assert "roll out the Open WebUI image first" in capsys.readouterr().out
