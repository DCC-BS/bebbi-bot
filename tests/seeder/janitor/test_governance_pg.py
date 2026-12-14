"""The governance step's SQL against a real Postgres. Skipped unless JANITOR_TEST_DATABASE_URL names a throwaway
database (see test_audit_pg.py for the container). The bebbi_bot_ tables come from the Open WebUI image's
migrations, as on a stage.
"""

import time
import uuid

import pytest
from kdkp_seeder.janitor import config, governance

from bebbi_bot_governance import store
from tests.seeder.janitor.conftest import pg_schema_conn
from tests.seeder.janitor.support import URL

pytestmark = pytest.mark.skipif(not URL, reason="JANITOR_TEST_DATABASE_URL is not set")

# The columns of Open WebUI 0.12.3 the step uses.
SCHEMA = (
    'CREATE TABLE "user" (id TEXT PRIMARY KEY, name TEXT, email TEXT, last_active_at BIGINT)',
    "CREATE TABLE knowledge (id TEXT PRIMARY KEY, user_id TEXT, name TEXT, created_at BIGINT)",
    'CREATE TABLE "group" (id TEXT PRIMARY KEY, name TEXT)',
    "CREATE TABLE group_member (id TEXT PRIMARY KEY, group_id TEXT, user_id TEXT)",
    "CREATE TABLE access_grant (id TEXT PRIMARY KEY, resource_type TEXT, resource_id TEXT, principal_type TEXT,"
    " principal_id TEXT, permission TEXT)",
)
NOW = int(time.time())


@pytest.fixture
def conn(monkeypatch):
    ddl = (*SCHEMA, *(stmt.replace(":now", str(NOW)) for steps in store.MIGRATIONS for stmt in steps))
    with pg_schema_conn(ddl) as c:
        monkeypatch.setattr(config, "KNOWLEDGE_ADMIN_GROUP", "KA")
        yield c


def _user(conn, uid: str, name: str, given: str = "", member: bool = False) -> None:
    conn.execute(
        'INSERT INTO "user" (id, name, email, last_active_at) VALUES (%s, %s, %s, 0)', (uid, name, f"{uid}@bs.ch")
    )
    if given:
        conn.execute(
            "INSERT INTO bebbi_bot_gov_user_org (user_id, company, department, updated_at, given_name, surname)"
            " VALUES (%s, 'PD', 'StatA', 0, %s, '')",
            (uid, given),
        )
    if member:
        conn.execute("INSERT INTO group_member (id, group_id, user_id) VALUES (%s, 'ka', %s)", ("m-" + uid, uid))


def _event(conn, kind: str, subject: str, at: int) -> None:
    conn.execute(
        "INSERT INTO bebbi_bot_gov_event (id, at, user_id, kind, subject, data) VALUES (%s, %s, 'dcc', %s, %s, '{}')",
        (str(uuid.uuid4()), at, kind, subject),
    )


def _request(conn, rid: str, uid: str, status: str, kind: str) -> None:
    conn.execute(
        "INSERT INTO bebbi_bot_gov_role_request (id, user_id, status, duties_version, duties_text, head_name, note,"
        " decided_by, created_at, updated_at, kind) VALUES (%s, %s, %s, 'v1', '# Pflichten', '', '', '', %s, %s, %s)",
        (rid, uid, status, NOW, NOW, kind),
    )


def test_confirmation_mails_go_to_members_dcc_asked_about_once_per_request(conn):
    conn.execute("""INSERT INTO "group" (id, name) VALUES ('ka', 'KA')""")
    _user(conn, "anna", "Muster, Anna", given="Anna", member=True)  # asked: mail
    _user(conn, "ben", "Beispiel, Ben", member=True)  # asked, mailed since: none
    _user(conn, "cleo", "Cleo", member=True)  # asked, refused, asked again: mail
    _user(conn, "dora", "Dora", member=True)  # asked, but confirmed meanwhile: none
    _user(conn, "eva", "Eva")  # asked, but no longer in the group: none
    _user(conn, "finn", "Finn", member=True)  # never asked: none
    for uid in ("anna", "ben", "cleo", "dora", "eva"):
        _event(conn, "ack_mail_requested", uid, NOW - 100)
    _event(conn, "ack_mail", "ben", NOW - 50)
    _event(conn, "ack_mail_refused", "cleo", NOW - 50)
    _event(conn, "ack_mail_requested", "cleo", NOW - 10)
    _request(conn, "r-dora", "dora", "granted", "acknowledgement")
    conn.commit()

    assert governance.find_ack_mails(conn) == [("anna", "anna@bs.ch", "Anna"), ("cleo", "cleo@bs.ch", "Cleo")]


def test_recorded_grants_get_no_duties_mail_and_names_are_first_names(conn):
    _user(conn, "anna", "Muster, Anna")
    _user(conn, "ben", "Beispiel, Ben", given="Benjamin")
    _user(conn, "cleo", "Cleo")
    _request(conn, "r-anna", "anna", "requested", "request")
    _request(conn, "r-ben", "ben", "granted", "acknowledgement")
    _request(conn, "r-cleo", "cleo", "granted", "recorded")
    conn.commit()

    rows = governance.find_new_role_requests(conn, NOW)

    assert sorted((r[0], r[3], r[5], r[6]) for r in rows) == [
        ("r-anna", "Anna", "requested", "request"),
        ("r-ben", "Benjamin", "granted", "acknowledgement"),
    ]


def test_reminders_greet_owners_by_first_name(conn):
    _user(conn, "anna", "Muster, Anna", given="Anna-Lena")
    _user(conn, "ben", "Beispiel, Ben")
    conn.execute(
        "INSERT INTO knowledge (id, user_id, name, created_at) VALUES ('k1', 'anna', 'KB', 0), ('k2', 'ben', 'KB', 0)"
    )
    conn.commit()

    due = governance.find_reminders(conn, NOW)

    assert {uid: r.name for uid, r in due.items()} == {"anna": "Anna-Lena", "ben": "Ben"}


def test_members_who_handed_the_role_back_are_not_reported_until_they_leave_the_group(conn):
    conn.execute("""INSERT INTO "group" (id, name) VALUES ('ka', 'KA')""")
    _user(conn, "anna", "Anna", member=True)  # in the group without a granted request: reported
    _user(conn, "ben", "Ben", member=True)  # handed the role back, waits for his next login: not reported
    _user(conn, "cleo", "Cleo", member=True)  # handed it back long ago, still in the group: reported
    _request(conn, "r-ben", "ben", "returned", "request")
    _event(conn, "role_return", "ben", NOW - 100)
    _event(conn, "role_return", "cleo", NOW - (store.policy.GRANT_PENDING_DAYS + 1) * 86400)
    conn.commit()

    assert governance.governance_findings(conn, NOW)["members"] == ["Anna, anna@bs.ch", "Cleo, cleo@bs.ch"]
