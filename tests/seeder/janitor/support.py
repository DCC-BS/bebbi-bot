"""Helpers shared by the janitor tests."""

import contextlib
import os
from typing import ClassVar

from kdkp_seeder.janitor import (
    mail,
)

FILE_ID = "0b6c6f1e-1d2a-4c55-9f0e-2a7d3c1b9e10"


# --- Chat retention -------------------------------------------------------------
DAY = 86400


NOW = 1_800_000_000  # 2027-01-15


class FakeSMTP:
    sent: ClassVar[list[str]] = []
    refuse: ClassVar[set[str]] = set()
    busy: ClassVar[set[str]] = set()
    denied: ClassVar[set[str]] = set()  # relay policy, says nothing about the address
    sender_refused: ClassVar[bytes | None] = None  # the relay refuses the sender at RCPT (Postfix delayed reject)
    drop: ClassVar[set[str]] = set()  # the connection drops after DATA for these
    per_connection: ClassVar[int | None] = None  # the relay closes the session after this many messages
    connections: ClassVar[int] = 0
    bodies: ClassVar[list[str]] = []
    hello: ClassVar[bool] = False

    def __init__(self, host, port, timeout):
        self.host, self.port = host, port
        self.count = 0
        FakeSMTP.connections += 1

    @classmethod
    def reset(cls):
        cls.sent, cls.refuse, cls.busy, cls.denied, cls.drop, cls.bodies = [], set(), set(), set(), set(), []
        cls.per_connection, cls.connections, cls.sender_refused, cls.hello = None, 0, None, False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ehlo(self):
        pass

    def has_extn(self, name):
        return False

    def ehlo_or_helo_if_needed(self):
        FakeSMTP.hello = True

    # The probe at the first connection: MAIL FROM, RCPT TO the report address, RSET.
    def mail(self, sender):
        return (250, b"2.1.0 Ok")

    def rcpt(self, recipient):
        if self.sender_refused:
            return (550, self.sender_refused)
        return (250, b"2.1.5 Ok")

    def rset(self):
        return (250, b"2.0.0 Ok")

    def quit(self):
        pass

    def noop(self):
        if self.per_connection is not None and self.count >= self.per_connection:
            raise mail.smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
        return (250, b"2.0.0 Ok")

    def send_message(self, msg, to_addrs=None):
        assert to_addrs == [msg["To"]]
        self.count += 1
        if self.sender_refused:
            raise mail.smtplib.SMTPRecipientsRefused({msg["To"]: (550, self.sender_refused)})
        if msg["To"] in self.drop:
            FakeSMTP.sent.append(msg["To"])
            raise mail.smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
        if msg["To"] in self.denied:
            raise mail.smtplib.SMTPRecipientsRefused({msg["To"]: (554, b"5.7.1 Relay access denied")})
        if msg["To"] in self.refuse:
            raise mail.smtplib.SMTPRecipientsRefused({msg["To"]: (550, b"5.1.1 no such user")})
        if msg["To"] in self.busy:
            raise mail.smtplib.SMTPRecipientsRefused({msg["To"]: (450, b"mailbox busy")})
        FakeSMTP.sent.append(msg["To"])
        FakeSMTP.bodies.append(msg.get_content())


class EventConn:
    """A connection whose writes only go to _gov_event (patched by the test)."""

    def cursor(self):
        return contextlib.nullcontext(None)

    def commit(self):
        pass


# --- Governance manager -----------------------------------------------------------
FINDINGS = {
    key: [] for key in ("overdue", "missing", "pool", "requests", "members", "granted_missing", "duties_refused")
}


# --- Real Postgres (test_*_pg.py) ---------------------------------------------------
# A throwaway database, see test_audit_pg.py; the pg tests are skipped without it.
URL = os.environ.get("JANITOR_TEST_DATABASE_URL", "")
# The columns of Open WebUI 0.12.3 the steps use.
SCHEMA = (
    'CREATE TABLE "user" (id TEXT PRIMARY KEY, name TEXT, email TEXT)',
    "CREATE TABLE file (id TEXT PRIMARY KEY, user_id TEXT, filename TEXT, created_at BIGINT)",
    "CREATE TABLE knowledge (id TEXT PRIMARY KEY, user_id TEXT, name TEXT)",
    "CREATE TABLE memory (id TEXT PRIMARY KEY, user_id TEXT, content TEXT)",
    "CREATE TABLE api_key (id TEXT PRIMARY KEY, user_id TEXT, key TEXT)",
    "CREATE TABLE chat (id TEXT PRIMARY KEY, user_id TEXT, title TEXT, updated_at BIGINT, meta JSON)",
    "CREATE TABLE chat_message (id TEXT PRIMARY KEY, chat_id TEXT)",
    "CREATE TABLE tag (id TEXT, user_id TEXT, name TEXT, PRIMARY KEY (id, user_id))",
    "CREATE TABLE feedback (id TEXT PRIMARY KEY, user_id TEXT, updated_at BIGINT)",
    "CREATE TABLE bebbi_bot_retention_notice (chat_id TEXT PRIMARY KEY, user_id TEXT NOT NULL,"
    " chat_updated_at BIGINT NOT NULL, notified_at BIGINT NOT NULL)",
    "CREATE TABLE document_chunk (id TEXT PRIMARY KEY, collection_name TEXT, vmetadata JSONB)",
)
