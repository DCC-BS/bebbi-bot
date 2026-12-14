"""Tests for the mail after a Deep Research delivery (dr_mail.py) and its call from the delivery route.

Open WebUI's ``Users`` is stubbed into sys.modules and smtplib.SMTP is replaced by a recorder, so nothing leaves the
test.
"""

import asyncio
import smtplib
import sys
import types
from types import SimpleNamespace
from typing import ClassVar

import pytest

import dr_mail

CHAT = "0b6f3c1e-2a4d-4a8e-9f00-123456789abc"


class FakeSMTP:
    instances: ClassVar[list["FakeSMTP"]] = []
    starttls_offered = True
    fail_with: ClassVar[Exception | None] = None

    def __init__(self, host, port, timeout=None, **kw):
        self.host, self.port = host, port
        self.sent: list = []
        self.tls = False
        self.quit_called = False
        FakeSMTP.instances.append(self)

    def ehlo(self):
        return 250, b"ok"

    def has_extn(self, name):
        return name == "starttls" and FakeSMTP.starttls_offered

    def starttls(self, context=None):
        self.tls = True

    def send_message(self, mail):
        if FakeSMTP.fail_with:
            raise FakeSMTP.fail_with
        self.sent.append(mail)

    def quit(self):
        self.quit_called = True


@pytest.fixture
def env(monkeypatch):
    FakeSMTP.instances = []
    FakeSMTP.starttls_offered = True
    FakeSMTP.fail_with = None
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    for k, v in {
        "DCC_DEEP_RESEARCH_MAIL": "true",
        "DCC_SMTP_HOST": "relay.example",
        "DCC_SMTP_PORT": "25",
        "DCC_MAIL_FROM": "Bebbi Bot <dcc@example.org>",
        "WEBUI_URL": "https://chat.example/",
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("DCC_SMTP_REQUIRE_TLS", raising=False)

    users = {"alice": SimpleNamespace(email="alice@example.org", name="Muster, Alice")}

    class Users:
        @staticmethod
        async def get_user_by_id(user_id):
            return users.get(user_id)

    for name in ("open_webui", "open_webui.models"):
        monkeypatch.setitem(sys.modules, name, sys.modules.get(name) or types.ModuleType(name))
    mod = types.ModuleType("open_webui.models.users")
    mod.Users = Users
    monkeypatch.setitem(sys.modules, "open_webui.models.users", mod)
    return users


def notify(user="alice", chat=CHAT):
    return asyncio.run(dr_mail.notify(user, chat, "job1"))


def sent():
    return [m for s in FakeSMTP.instances for m in s.sent]


def test_sends_link_to_the_chat_without_report_text(env):
    assert notify() == "sent"
    [mail] = sent()
    assert mail["To"] == "alice@example.org"
    assert mail["Subject"] == dr_mail.SUBJECT
    body = mail.get_content()
    assert body.startswith("Hallo Alice\n")
    assert f"https://chat.example/c/{CHAT}" in body
    smtp = FakeSMTP.instances[0]
    assert (smtp.host, smtp.port, smtp.tls, smtp.quit_called) == ("relay.example", 25, True, True)


def test_off_by_default(env, monkeypatch):
    monkeypatch.delenv("DCC_DEEP_RESEARCH_MAIL")
    assert notify() == "off"
    assert dr_mail.schedule("alice", CHAT, "job1") is None
    assert FakeSMTP.instances == []


@pytest.mark.parametrize(
    ("var", "value"),
    [("DCC_SMTP_HOST", ""), ("DCC_SMTP_PORT", "abc"), ("DCC_MAIL_FROM", "nobody"), ("WEBUI_URL", "")],
)
def test_incomplete_configuration_skips(env, monkeypatch, var, value):
    monkeypatch.setenv(var, value)
    assert notify().startswith("skipped:")
    assert FakeSMTP.instances == []


def test_user_without_usable_address_is_skipped(env):
    env["bob"] = SimpleNamespace(email="bob@example.org\nBcc: x@example.org", name="Bob")
    assert notify("bob") == "skipped: no address"
    assert notify("ghost") == "skipped: no address"
    assert FakeSMTP.instances == []


def test_unexpected_chat_id_is_skipped(env):
    assert notify(chat="../admin") == "skipped: chat id"


def test_relay_without_starttls_is_refused_while_tls_is_required(env, monkeypatch):
    FakeSMTP.starttls_offered = False
    assert notify() == "failed: SMTPNotSupportedError"
    monkeypatch.setenv("DCC_SMTP_REQUIRE_TLS", "false")
    assert notify() == "sent"


def test_relay_failure_is_reported_not_raised(env):
    FakeSMTP.fail_with = smtplib.SMTPRecipientsRefused({"alice@example.org": (550, b"5.1.1 unknown")})
    assert notify() == "failed: SMTPRecipientsRefused"
    FakeSMTP.fail_with = ConnectionRefusedError()
    assert notify() == "failed: ConnectionRefusedError"


@pytest.mark.parametrize(
    ("name", "greeting"), [("Muster, Alice", "Alice"), ("Alice Muster", "Alice Muster"), ("", "Bebbi Bot-Nutzer:in")]
)
def test_first_name(name, greeting):
    assert dr_mail.first_name(name) == greeting


def test_schedule_runs_in_the_background(env):
    async def main():
        task = dr_mail.schedule("alice", CHAT, "job1")
        assert task is not None and not task.done()  # the caller is not held up
        await task

    asyncio.run(main())
    assert len(sent()) == 1
