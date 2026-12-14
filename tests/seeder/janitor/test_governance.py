"""Tests for kdkp_seeder/janitor/governance.py."""

from pathlib import Path

import pytest
from kdkp_seeder.janitor import bebbi_bot_tables, config, governance, mail

from bebbi_bot_governance import (
    mail as gov_mail,
    mail_texts,
)
from tests.seeder.janitor.support import DAY, FINDINGS, NOW, EventConn, FakeSMTP


def test_reminder_mail_lists_knowledge_bases_and_links_the_page(retention_on):
    message = governance.reminder_mail(
        "anna@test.local", "Anna", [("Entscheide", "overdue", NOW - DAY), ("Handbuch", "missing", None)]
    )

    body = message.get_content()
    assert message["To"] == "anna@test.local"
    assert "- Entscheide: Bestätigung überfällig, fällig am 14.01.2027" in body
    assert "- Handbuch: nicht deklariert" in body
    assert "https://chat.test/bebbi-bot/governance/" in body


def test_duties_mail_carries_the_annex_text(retention_on):
    duties = Path("image/site-packages/bebbi_bot_governance/knowledge-admin-duties.md").read_text()
    body = governance.duties_mail("ben@test.local", "Ben", duties).get_content()

    assert "Datenpool-Verbot" in body
    assert "Anonymisieren vor dem Upload" in body
    assert body.startswith("Hallo Ben\n")


def test_a_knowledge_admin_who_confirmed_the_duties_gets_them_with_a_thank_you(retention_on):
    message = governance.duties_mail("anna@test.local", "Anna", "# Pflichten", "granted", "acknowledgement")

    assert message["Subject"] == mail_texts.DUTIES_SUBJECT_ACKNOWLEDGED
    assert mail_texts.DUTIES_STATE["acknowledgement"] in message.get_content()
    assert "Antrag" not in message.get_content()


def test_the_confirmation_mail_links_the_role_page_and_the_duties(retention_on):
    message = governance.ack_mail("anna@test.local", "Anna")

    body = message.get_content()
    assert message["To"] == "anna@test.local"
    assert body.startswith("Hallo Anna\n")
    assert "https://chat.test/bebbi-bot/governance/#/rolle" in body
    assert f"{mail_texts.DOCS_URL}#8.1-pflichten" in body


def test_confirmation_mails_are_recorded_by_result(retention_on, fake_smtp, monkeypatch):
    fake_smtp.refuse = {"gone@test.local"}
    events = []
    fake_event = lambda cur, kind, subject, data=None: events.append((kind, subject))
    monkeypatch.setattr(bebbi_bot_tables, "_gov_event", fake_event)
    monkeypatch.setattr(governance, "_gov_event", fake_event)
    acks = [("u1", "anna@test.local", "Anna"), ("u2", "gone@test.local", "Gone"), ("u3", "", "No Mail")]

    with mail.Mailer("governance") as mailer:
        assert governance._send_governance_mails(EventConn(), mailer, {}, [], None, NOW, acks) == 0

    # The page shows anything but a sent mail as refused; DCC may ask again.
    assert sorted(events) == [("ack_mail", "u1"), ("ack_mail_refused", "u2"), ("ack_mail_refused", "u3")]
    assert fake_smtp.sent == ["anna@test.local"]


def test_granted_roles_missing_from_the_group_are_reported(retention_on):
    findings = FINDINGS | {"granted_missing": ["Ben (ben@test.local): erteilt am 01.10.2026"]}

    body = governance.report_mail("dcc@test.local", findings).get_content()

    assert "Rolle erteilt, aber noch nicht in" in body and "Ben (ben@test.local)" in body


def test_report_mail_shows_only_sections_with_findings(retention_on):
    findings = FINDINGS | {"overdue": ["KB (Anna)"], "members": ["Ben"] * 60}

    body = governance.report_mail("dcc@test.local", findings).get_content()

    assert "Bestätigung überfällig (1)" in body
    assert "Nicht deklariert" not in body
    assert "ohne erteilten Antrag (60)" in body
    assert "und 10 weitere" in body


def test_a_refused_duties_mail_is_tried_again_later_and_reported(retention_on, fake_smtp, monkeypatch):
    fake_smtp.denied = {"ben@test.local"}
    events = []
    fake_event = lambda cur, kind, subject, data=None: events.append((kind, subject, data))
    monkeypatch.setattr(bebbi_bot_tables, "_gov_event", fake_event)
    monkeypatch.setattr(governance, "_gov_event", fake_event)
    requests = [("r1", "u2", "ben@test.local", "Ben", "# Pflichten", "requested", "request")]

    with mail.Mailer("governance") as mailer:
        assert governance._send_governance_mails(EventConn(), mailer, {}, requests, None, NOW) == 1
    assert events == [("duties_mail_refused", "r1", {"to": "u2", "result": "refused"})]
    body = governance.report_mail(
        "dcc@test.local", FINDINGS | {"duties_refused": ["Ben, ben@test.local"]}
    ).get_content()
    assert "Pflichten vom Mailserver abgelehnt (Adresse prüfen) (1)" in body


def test_a_refused_weekly_report_is_an_error(retention_on, fake_smtp, monkeypatch):
    fake_smtp.refuse = {"dcc@test.local"}
    monkeypatch.setattr(config, "BEBBI_BOT_GOVERNANCE_REPORT_TO", "dcc@test.local")
    monkeypatch.setattr(bebbi_bot_tables, "_gov_event", lambda *a: pytest.fail("report recorded as sent"))
    monkeypatch.setattr(governance, "_gov_event", lambda *a: pytest.fail("report recorded as sent"))

    with mail.Mailer("governance") as mailer:
        assert (
            governance._send_governance_mails(EventConn(), mailer, {}, [], FINDINGS | {"overdue": ["KB (Anna)"]}, NOW)
            == 1
        )


def test_governance_refusals_are_recorded_only_when_the_relay_takes_our_sender(retention_on, fake_smtp, monkeypatch):
    fake_smtp.refuse = {"gone@test.local"}
    events = []
    fake_event = lambda cur, kind, subject, data=None: events.append((kind, subject, data))
    monkeypatch.setattr(bebbi_bot_tables, "_gov_event", fake_event)
    monkeypatch.setattr(governance, "_gov_event", fake_event)
    reminders = {"u1": mail.Recipient("gone@test.local", "G", [("k1", "KB", NOW)])}
    requests = [("r1", "u2", "ben@test.local", "Ben", "# Pflichten", "requested", "request")]

    fake_smtp.sender_refused = b"5.1.8 Sender address rejected"
    with mail.Mailer("governance") as mailer:
        assert governance._send_governance_mails(EventConn(), mailer, reminders, [], None, NOW) == 1
    assert events == []  # the relay refuses our sender: the refusal says nothing about the user

    fake_smtp.sender_refused = None
    with mail.Mailer("governance") as mailer:
        assert governance._send_governance_mails(EventConn(), mailer, reminders, requests, None, NOW) == 0
    assert events == [
        ("duties_mail", "r1", {"to": "u2"}),
        ("reminder", "u1", {"knowledge": ["k1"], "result": "undeliverable"}),
    ]


def test_the_report_can_go_to_several_addresses(retention_on, fake_smtp, monkeypatch):
    monkeypatch.setattr(config, "BEBBI_BOT_GOVERNANCE_REPORT_TO", "dcc@test.local, ki@test.local")
    seen = []

    class Relay(FakeSMTP):
        def send_message(self, msg, to_addrs=None):
            seen.append(to_addrs)

    monkeypatch.setattr(mail.smtplib, "SMTP", Relay)
    with mail.Mailer("governance") as mailer:
        message = governance.report_mail(config.BEBBI_BOT_GOVERNANCE_REPORT_TO, FINDINGS | {"overdue": ["KB"]})
        assert mailer.send(message, "weekly report") == mail.SENT
    assert seen == [["dcc@test.local", "ki@test.local"]]


def test_the_duties_mail_is_plain_text():
    duties = "# Hinweise\n\n## 1. Zweck\n\n- **Rechtliche Grundlage:** Text"

    assert gov_mail.plain_text(duties) == "Hinweise\n\n1. Zweck\n\n- Rechtliche Grundlage: Text"


def test_every_governance_mail_is_signed_and_links_the_documentation(retention_on):
    signature = "Liebe Grüsse\nDCC Data Competence Center am Statistischen Amt"
    duties = mail_texts.LINKS["duties_url"]
    mails = {
        "reminder": governance.reminder_mail("a@test.local", "A", [("KB", "missing", None)]),
        "duties": governance.duties_mail("a@test.local", "A", "# Pflichten"),
        "ack": governance.ack_mail("a@test.local", "A"),
        "report": governance.report_mail("dcc@test.local", FINDINGS | {"overdue": ["KB"]}),
    }

    for kind, message in mails.items():
        body = message.get_content()
        assert signature in body, kind
        assert f"Benutzerdokumentation Bebbi Bot: {mail_texts.DOCS_URL}\n" in body, kind
        assert body.count(signature) == 1, kind
    for kind in ("reminder", "duties", "ack"):
        assert duties in mails[kind].get_content(), kind
