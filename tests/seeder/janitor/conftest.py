"""Fixtures shared by the janitor tests."""

import contextlib
import uuid

import pytest
from kdkp_seeder.janitor import audit, config, mail

from tests.seeder.janitor.support import SCHEMA, URL, FakeSMTP


@pytest.fixture
def retention_on(monkeypatch):
    monkeypatch.setattr(config, "RETENTION_DAYS", 365.0)
    monkeypatch.setattr(config, "RETENTION_NOTICE_DAYS", 14.0)
    monkeypatch.setattr(config, "RETENTION_DRY_RUN", False)
    monkeypatch.setattr(config, "SMTP_HOST", "smtp.test")
    monkeypatch.setattr(config, "SMTP_PORT", 25)
    monkeypatch.setattr(config, "MAIL_FROM", "Bebbi Bot <noreply@test.local>")
    monkeypatch.setattr(config, "WEBUI_URL", "https://chat.test")


@pytest.fixture
def fake_smtp(monkeypatch):
    FakeSMTP.reset()
    monkeypatch.setattr(config, "DRY_RUN", False)
    monkeypatch.setattr(mail.smtplib, "SMTP", FakeSMTP)
    return FakeSMTP


@contextlib.contextmanager
def pg_schema_conn(ddl_statements):
    """Connect to a throwaway schema in support.URL and drop it afterwards."""
    import psycopg

    if not URL:
        pytest.skip("JANITOR_TEST_DATABASE_URL is not set")

    schema = "t_" + uuid.uuid4().hex[:12]
    with psycopg.connect(URL) as c:
        c.execute(f"CREATE SCHEMA {schema}")
        c.execute(f"SET search_path TO {schema}")
        for ddl in ddl_statements:
            c.execute(ddl)
        c.commit()
        try:
            yield c
        finally:
            c.rollback()
            c.execute(f"DROP SCHEMA {schema} CASCADE")
            c.commit()


@pytest.fixture
def conn(monkeypatch):
    """A connection to a schema of its own in the test database (support.URL), dropped afterwards. Skips the test
    without one, so a test that asks for `conn` never connects to whatever libpq's defaults reach."""
    with pg_schema_conn(SCHEMA) as c:
        monkeypatch.setattr(config, "DRY_RUN", False)
        monkeypatch.setattr(config, "MAX_DELETE", 1000)
        audit.ensure_audit_table(c)
        yield c
