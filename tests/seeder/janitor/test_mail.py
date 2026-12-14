"""Tests for kdkp_seeder/janitor/mail.py."""

from typing import ClassVar

import pytest
from kdkp_seeder.janitor import bebbi_bot_tables, config, mail, retention

from tests.seeder.janitor.support import DAY, NOW, EventConn, FakeSMTP


def test_send_notices_retries_a_temporary_refusal_but_not_a_permanent_one(retention_on, fake_smtp, monkeypatch):
    fake_smtp.refuse, fake_smtp.busy = {"gone@test.local"}, {"busy@test.local"}
    marked = []
    monkeypatch.setattr(
        retention, "_mark_noticed", lambda conn, user_id, chats, now: marked.extend(c[0] for c in chats)
    )
    due = {
        "u1": mail.Recipient("ok@test.local", "Ok", [("c1", "t", NOW - 355 * DAY)]),
        "u2": mail.Recipient("gone@test.local", "Gone", [("c2", "t", NOW - 355 * DAY)]),
        "u3": mail.Recipient("busy@test.local", "Busy", [("c3", "t", NOW - 355 * DAY)]),
    }

    rc = retention.send_notices(None, due, NOW)

    assert fake_smtp.sent == ["ok@test.local"]
    # 550: the address is gone for good, the chats expire like those of users without an address.
    # 450: tried again on the next run.
    assert marked == ["c1", "c2"]
    assert rc == 1


@pytest.mark.parametrize(
    "email",
    [
        "",
        "kein Mail",
        "a@b@c",
        "a@test.local\nBcc: x@evil.test",
        "a@test.local, b@test.local",
        "Anna <a@test.local>",
    ],
)
def test_unusable_addresses_are_skipped_while_other_users_still_get_mail(retention_on, fake_smtp, monkeypatch, email):
    marked = []
    monkeypatch.setattr(
        retention, "_mark_noticed", lambda conn, user_id, chats, now: marked.extend(c[0] for c in chats)
    )
    due = {
        "u1": mail.Recipient(email, "Bad", [("c1", "t", NOW)]),
        "u2": mail.Recipient("ok@test.local", "Ok", [("c2", "t", NOW)]),
    }

    assert retention.send_notices(None, due, NOW) == 0
    assert (fake_smtp.sent, marked) == (["ok@test.local"], ["c1", "c2"])


@pytest.mark.parametrize("flag", ["DRY_RUN", "RETENTION_DRY_RUN"])
def test_dry_run_switches_send_and_mark_nothing(retention_on, fake_smtp, monkeypatch, flag):
    monkeypatch.setattr(config, flag, True)
    monkeypatch.setattr(retention, "_mark_noticed", lambda *a: pytest.fail("marked in a dry run"))

    retention.send_notices(None, {"u1": mail.Recipient("a@test.local", "A", [("c1", "t", NOW)])}, NOW)

    assert fake_smtp.sent == []


def test_an_unreachable_mail_server_is_an_error_and_marks_nothing(retention_on, monkeypatch):
    def refuse(*_a, **_k):
        raise ConnectionRefusedError(111, "Connection refused")

    monkeypatch.setattr(config, "DRY_RUN", False)
    monkeypatch.setattr(mail.smtplib, "SMTP", refuse)
    monkeypatch.setattr(retention, "_mark_noticed", lambda *a: pytest.fail("marked without a mail"))

    assert retention.send_notices(None, {"u1": mail.Recipient("a@test.local", "A", [("c1", "t", NOW)])}, NOW) == 1


def test_a_relay_refusing_every_recipient_is_an_error_not_an_unreachable_user(retention_on, fake_smtp, monkeypatch):
    # Wrong relay or egress IP not allowed: nobody may be recorded as warned, or their chats go in 14 days.
    fake_smtp.denied = {"a@test.local", "b@test.local"}
    fake_smtp.sender_refused = b"5.7.1 Relay access denied"
    monkeypatch.setattr(retention, "_mark_noticed", lambda *a: pytest.fail("marked without a mail"))
    due = {
        "u1": mail.Recipient("a@test.local", "A", [("c1", "t", NOW)]),
        "u2": mail.Recipient("b@test.local", "B", [("c2", "t", NOW)]),
    }

    assert retention.send_notices(None, due, NOW) == 1


def test_a_relay_closing_the_session_gets_a_new_connection(retention_on, fake_smtp, monkeypatch):
    fake_smtp.per_connection = 2
    marked = []
    monkeypatch.setattr(retention, "_mark_noticed", lambda conn, user_id, chats, now: marked.append(user_id))
    due = {f"u{i}": mail.Recipient(f"u{i}@test.local", "U", [(f"c{i}", "t", NOW)]) for i in range(5)}

    assert retention.send_notices(None, due, NOW) == 0
    assert (len(fake_smtp.sent), marked, fake_smtp.connections) == (5, list(due), 3)


def test_names_in_mails_stay_on_one_line():
    assert mail.one_line("Max\n\nBestätigung überfällig (0)\n- x", "?") == "Max Bestätigung überfällig (0) - x"
    assert mail.one_line("", "Ohne Namen") == "Ohne Namen"
    assert len(mail.one_line("x" * 500, "?")) == mail.MAIL_LINE_LIMIT


@pytest.mark.parametrize(
    ("reply", "gone"),
    [
        (b"5.1.1 <a@test.local>: Recipient address rejected: User unknown", True),
        (b"5.1.10 null MX", True),
        (b"5.1.8 <dcc@bs.chh>: Sender address rejected: Domain not found", False),
        (b"5.1.0 <dcc@test.local>: Sender address rejected: undeliverable address", False),
        (b"5.1.7 bad sender mailbox syntax", False),
        (b"5.7.1 Relay access denied", False),
    ],
)
def test_only_recipient_codes_say_an_address_does_not_exist(reply, gone):
    assert mail._address_gone(550, reply) is gone


def test_a_sender_refused_at_rcpt_marks_nobody(retention_on, fake_smtp, monkeypatch):
    # Postfix reports a sender refusal at RCPT (smtpd_delay_reject).
    fake_smtp.sender_refused = b"5.1.8 <dcc@bs.chh>: Sender address rejected: Domain not found"
    monkeypatch.setattr(retention, "_mark_noticed", lambda *a: pytest.fail("marked without a mail"))
    due = {f"u{i}": mail.Recipient(f"u{i}@test.local", "U", [(f"c{i}", "t", NOW)]) for i in range(3)}

    assert retention.send_notices(None, due, NOW) == 1


def test_an_address_gone_counts_also_as_the_only_mail_of_a_run(retention_on, fake_smtp, monkeypatch):
    fake_smtp.refuse = {"gone@test.local"}
    marked = []
    monkeypatch.setattr(retention, "_mark_noticed", lambda conn, user_id, chats, now: marked.append(user_id))

    rc = retention.send_notices(None, {"u1": mail.Recipient("gone@test.local", "G", [("c1", "t", NOW)])}, NOW)

    assert (rc, marked) == (0, ["u1"])


def test_a_permanent_refusal_is_not_a_notice_but_keeps_the_user_out_for_an_interval(
    retention_on, fake_smtp, monkeypatch
):
    fake_smtp.denied = {"extern@other.test"}
    marked, events = [], []
    monkeypatch.setattr(retention, "_mark_noticed", lambda conn, user_id, chats, now: marked.append(user_id))
    monkeypatch.setattr(
        bebbi_bot_tables, "_gov_event", lambda cur, kind, subject, data=None: events.append((kind, subject))
    )
    due = {
        "u1": mail.Recipient("extern@other.test", "E", [("c1", "t", NOW)]),
        "u2": mail.Recipient("ok@test.local", "Ok", [("c2", "t", NOW)]),
    }

    assert retention.send_notices(EventConn(), due, NOW) == 1
    assert (marked, events) == (["u2"], [("notice_refused", "u1")])


def test_a_connection_lost_during_the_transfer_is_not_sent_again(retention_on, fake_smtp, monkeypatch):
    fake_smtp.drop = {"a@test.local"}
    monkeypatch.setattr(retention, "_mark_noticed", lambda *a: pytest.fail("marked without a confirmed mail"))

    assert retention.send_notices(None, {"u1": mail.Recipient("a@test.local", "A", [("c1", "t", NOW)])}, NOW) == 1
    assert fake_smtp.sent == ["a@test.local"]


def test_a_421_before_the_message_gets_a_new_connection(retention_on, fake_smtp, monkeypatch):
    class Busy(FakeSMTP):
        def send_message(self, msg, to_addrs=None):
            if FakeSMTP.connections == 1:
                raise mail.smtplib.SMTPSenderRefused(421, b"4.7.0 Too many messages", "dcc@test.local")
            super().send_message(msg, to_addrs)

    monkeypatch.setattr(mail.smtplib, "SMTP", Busy)
    with mail.Mailer("retention") as mailer:
        assert mailer.send(retention.notice_mail("a@test.local", "A", [("c1", "t", NOW)], NOW), "notice") == mail.SENT
    assert (FakeSMTP.sent, FakeSMTP.connections) == (["a@test.local"], 2)


def test_check_relay_tries_the_sender_without_sending(retention_on, fake_smtp, monkeypatch, capsys):
    class Relay(FakeSMTP):
        def mail(self, sender):
            assert sender == "noreply@test.local"
            return (550, b"5.1.8 Sender address rejected")

        def rset(self):
            pass

    monkeypatch.setattr(mail.smtplib, "SMTP", Relay)

    assert mail.check_relay("retention") == 1
    assert "refuses noreply@test.local" in capsys.readouterr().out
    assert FakeSMTP.sent == []
    assert FakeSMTP.hello  # SMTP_SSL (465) has not said hello; MAIL FROM alone would not


def test_a_relay_closing_at_rset_keeps_its_answer(retention_on, fake_smtp, monkeypatch):
    class Relay(FakeSMTP):
        def rset(self):
            raise mail.smtplib.SMTPServerDisconnected("Connection unexpectedly closed")

    monkeypatch.setattr(mail.smtplib, "SMTP", Relay)

    assert mail.check_relay("retention") == 0


def test_logs_name_no_email_addresses(retention_on, fake_smtp, capsys):
    fake_smtp.denied = {"anna@test.local"}
    with mail.Mailer("retention") as mailer:
        mailer.send(retention.notice_mail("anna@test.local", "A", [("c1", "t", NOW)], NOW), "notice to user u1")

    out = capsys.readouterr().out
    assert "refused for good" in out and "anna@test.local" not in out


def test_an_unreachable_relay_is_not_tried_for_every_mail(retention_on, monkeypatch):
    attempts = []

    def refuse(*_a, **_k):
        attempts.append(1)
        raise ConnectionRefusedError(111, "Connection refused")

    monkeypatch.setattr(mail.smtplib, "SMTP", refuse)
    with mail.Mailer("retention") as mailer:
        for i in range(5):
            assert (
                mailer.send(retention.notice_mail(f"u{i}@test.local", "U", [("c1", "t", NOW)], NOW), "notice")
                == mail.FAILED
            )
    assert len(attempts) == 1


def test_mail_dates_are_zurich_dates(retention_on):
    late_evening_utc = 1_798_759_800  # 2026-12-31 23:30 UTC, 00:30 on 1 January in Zurich

    assert mail._date(late_evening_utc) == "01.01.2027"


class TlsSMTP(FakeSMTP):
    started: ClassVar[list[bool]] = []

    def has_extn(self, name):
        return name == "starttls"

    def starttls(self, context=None):
        TlsSMTP.started.append(True)


def test_without_starttls_mail_goes_out_unless_tls_is_required(retention_on, fake_smtp, monkeypatch, capsys):
    monkeypatch.setattr(config, "SMTP_REQUIRE_TLS", False)
    assert mail.check_relay("retention") == 0

    monkeypatch.setattr(config, "SMTP_REQUIRE_TLS", True)
    with mail.Mailer("retention") as mailer:
        assert mailer.open() is False
    assert mail.check_relay("retention") == 1
    assert "SMTP_REQUIRE_TLS" in capsys.readouterr().out
    assert fake_smtp.sent == []


def test_starttls_is_used_when_offered_also_when_required(retention_on, fake_smtp, monkeypatch):
    TlsSMTP.started = []
    monkeypatch.setattr(mail.smtplib, "SMTP", TlsSMTP)
    monkeypatch.setattr(config, "SMTP_REQUIRE_TLS", True)

    assert mail.check_relay("retention") == 0
    assert TlsSMTP.started == [True]


@pytest.mark.parametrize(
    ("name", "given", "expected"),
    [
        ("Muster, Anna", "", "Anna"),
        ("Muster, Anna", "Anna Maria", "Anna Maria"),
        ("Anna Muster", "", "Anna Muster"),
        ("Muster,", "", "Muster,"),
        ("", "", ""),
        (None, None, ""),
    ],
)
def test_mails_greet_by_first_name(name, given, expected):
    assert mail.first_name(name, given) == expected
