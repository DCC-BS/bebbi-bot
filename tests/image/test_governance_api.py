"""API of the governance manager against SQLite; Open WebUI's login check is replaced by a header."""

import asyncio
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from bebbi_bot_governance import api, mail, policy, store
from tests.image.governance_db import insert, make_sessions

P = api.PREFIX
USERS = {
    "anna": SimpleNamespace(id="anna", name="Anna", email="anna@bs.ch", role="user"),
    "ben": SimpleNamespace(id="ben", name="Ben", email="ben@bs.ch", role="user"),
    "dcc": SimpleNamespace(id="dcc", name="DCC", email="dcc@bs.ch", role="admin"),
}
FORM = {
    "scope": ["Präsidialdepartement", "Statistisches Amt"],
    "purpose": "Entscheide",
    "contact": "anna@bs.ch",
    "personal_data": False,
    "dsfa_ref": "",
    "swa_done": True,
    "head_approval": "Max Leiter",
}
BEN_ENTRA_ID = "0f6e2a4c-1b3d-4e5f-8a9b-0c1d2e3f4a5b"
REVIEW = {"still_needed": True, "personal_data_reviewed": True, "documents_reviewed": True, "sharing_reviewed": True}


async def fake_user(request):
    name = request.headers.get("x-test-user")
    if name not in USERS:
        raise api.Refused(401, "Nicht angemeldet")
    return USERS[name]


class FakeMail(mail.DirectMail):
    """Sending switched on; keeps the mails instead of talking to a relay, or fails with `error`."""

    def __init__(self, error: str | None = None) -> None:
        super().__init__({
            "DCC_SMTP_HOST": "relay",
            "DCC_MAIL_FROM": "Bebbi Bot <dcc@bs.ch>",
            "WEBUI_URL": "https://chat",
        })
        self.dry_run = False
        self.error = error
        self.sent = []

    def send(self, mail):
        if self.error is None:
            self.sent.append(mail)
        return self.error


@pytest.fixture
def client(request):
    """The API with the page's own sending from the test's parameter (indirect), off by default. A dict parameter sets
    `direct_mail` and `group_writer` (self-service role grant) by name."""
    param = getattr(request, "param", None)
    options = param if isinstance(param, dict) else {"direct_mail": param}
    loop = asyncio.new_event_loop()
    _engine, sessions = loop.run_until_complete(make_sessions())

    async def seed():
        async with sessions() as s:
            for u in USERS.values():
                await insert(s, "user", id=u.id, name=u.name, email=u.email, role=u.role)
            await insert(s, "knowledge", id="kb1", user_id="anna", name="Entscheide", description="", created_at=1)
            await insert(s, "knowledge", id="kb2", user_id="ben", name="Bens", description="", created_at=1)
            await insert(s, "group", id="grp", user_id="dcc", name="KA")
            await insert(s, "group_member", id="m1", group_id="grp", user_id="anna")
            await store.save_org(
                s, "anna", "Präsidialdepartement", "Statistisches Amt\\Data Competence Center", "Anna", "Muster"
            )
            await store.save_org(s, "ben", "Finanzdepartement", "Steuerverwaltung", entra_id=BEN_ENTRA_ID)

    loop.run_until_complete(seed())
    loop.close()
    duties = {"version": "v1", "markdown": "# Pflichten"}
    app = Starlette(routes=api.Api(fake_user, sessions, duties, "KA", **options).routes())
    with TestClient(app) as c:
        c.db_url = str(_engine.url).replace("+aiosqlite", "")
        yield c


def _set_status(client, request_id: str, status: str, note: str = "") -> None:
    """A role request as an earlier version of the page left it (e.g. "approved" by the head of the Dienststelle)."""
    from sqlalchemy import create_engine, text

    engine = create_engine(client.db_url)
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE bebbi_bot_gov_role_request SET status = :status, note = :note WHERE id = :id"),
            {"status": status, "note": note, "id": request_id},
        )
    engine.dispose()


def call(client, user, method, path, body=None):
    if body is None and method in ("POST", "PUT"):
        body = {}  # the API takes JSON only
    return client.request(method, P + path, json=body, headers={"x-test-user": user} if user else {})


def test_every_route_needs_a_login(client):
    for method, path in (
        ("GET", "/me"),
        ("GET", "/directory"),
        ("PUT", "/knowledge/kb1/declaration"),
        ("GET", "/admin"),
        ("GET", "/knowledge-admins"),
    ):
        assert call(client, None, method, path).status_code == 401


def test_me_lists_the_scopes_a_user_may_choose(client):
    me = call(client, "anna", "GET", "/me").json()

    assert me["is_knowledge_admin"] is True
    assert [o["label"] for o in me["scope_options"]] == [
        "Kanton Basel-Stadt",
        "Präsidialdepartement",
        "Präsidialdepartement \\ Statistisches Amt",
        "Präsidialdepartement \\ Statistisches Amt \\ Data Competence Center",
    ]
    assert me["duties_version"] == "v1"
    assert (me["given_name"], me["surname"]) == ("Anna", "Muster")


def test_me_counts_what_waits_on_the_user(client):
    # anna owns kb1 (not declared); dcc is admin and sees open role requests.
    call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"})

    anna = call(client, "anna", "GET", "/me").json()
    dcc = call(client, "dcc", "GET", "/me").json()

    assert (anna["owned_knowledge"], anna["open_knowledge"], anna["open_requests"]) == (1, 1, 0)
    assert dcc["open_requests"] == 1
    assert anna["directory_count"] == 0  # nothing declared yet
    call(client, "anna", "PUT", "/knowledge/kb1/declaration", FORM)
    anna = call(client, "anna", "GET", "/me").json()
    assert (anna["open_knowledge"], anna["directory_count"]) == (0, 1)


def test_an_admin_who_owns_the_knowledge_base_still_gives_the_yearly_review(client, monkeypatch):
    # Only someone else's declaration is a correction; the owner's own renewal needs the review, admin or not.
    monkeypatch.setitem(USERS, "anna", SimpleNamespace(id="anna", name="Anna", email="anna@bs.ch", role="admin"))
    call(client, "anna", "PUT", "/knowledge/kb1/declaration", FORM)

    assert call(client, "anna", "PUT", "/knowledge/kb1/declaration", FORM).status_code == 400
    assert call(client, "anna", "PUT", "/knowledge/kb1/declaration", FORM | {"review": REVIEW}).status_code == 200


def test_owner_declares_and_the_directory_respects_the_scope(client):
    r = call(client, "anna", "PUT", "/knowledge/kb1/declaration", FORM)

    assert r.status_code == 200, r.text
    assert r.json()["item"]["status"] == "ok"
    assert [e["id"] for e in call(client, "anna", "GET", "/directory").json()["entries"]] == ["kb1"]
    assert call(client, "ben", "GET", "/directory").json()["entries"] == []


def test_another_users_knowledge_base_is_not_found(client):
    assert call(client, "anna", "PUT", "/knowledge/kb2/declaration", FORM).status_code == 404


def test_owner_cannot_choose_a_scope_outside_their_org_unit(client):
    r = call(client, "ben", "PUT", "/knowledge/kb2/declaration", FORM)

    assert r.status_code == 400
    assert "Sichtbarkeit" in r.json()["detail"]


def test_a_second_submission_is_a_renewal_and_needs_the_review(client):
    call(client, "anna", "PUT", "/knowledge/kb1/declaration", FORM)

    assert call(client, "anna", "PUT", "/knowledge/kb1/declaration", FORM).status_code == 400
    assert call(client, "anna", "PUT", "/knowledge/kb1/declaration", FORM | {"review": REVIEW}).status_code == 200


def test_dcc_corrects_a_declaration_without_confirming_it_for_the_owner(client):
    call(client, "anna", "PUT", "/knowledge/kb1/declaration", FORM)
    before = call(client, "anna", "GET", "/knowledge/kb1").json()["item"]["declaration"]

    r = call(client, "dcc", "PUT", "/knowledge/kb1/declaration", FORM | {"purpose": "Korrigiert"})

    assert r.status_code == 200  # no review needed: it is not DCC's to give
    after = r.json()["item"]["declaration"]
    assert after["purpose"] == "Korrigiert"
    assert (after["confirmed_at"], after["confirmed_by"], after["next_due_at"]) == (
        before["confirmed_at"],
        "anna",
        before["next_due_at"],
    )


def test_admin_sees_everything_and_users_do_not(client):
    assert call(client, "anna", "GET", "/admin").status_code == 403
    admin = call(client, "dcc", "GET", "/admin").json()

    assert {k["id"] for k in admin["knowledge"]} == {"kb1", "kb2"}
    assert admin["knowledge_admins"] == [
        {
            "id": "anna",
            "name": "Anna",
            "email": "anna@bs.ch",
            "org": ["Präsidialdepartement", "Statistisches Amt", "Data Competence Center"],
            "knowledge": 1,
            "granted_request": False,
            "granted_kind": None,
            "ack_mail": None,
            "return_pending": False,
        }
    ]


def test_knowledge_admins_see_the_other_knowledge_admins(client):
    assert call(client, "ben", "GET", "/knowledge-admins").status_code == 403

    assert call(client, "anna", "GET", "/knowledge-admins").json() == {"admins": []}  # only herself in the group
    assert call(client, "dcc", "GET", "/knowledge-admins").json() == {
        "admins": [
            {
                "id": "anna",
                "name": "Anna",
                "email": "anna@bs.ch",
                "org": ["Präsidialdepartement", "Statistisches Amt", "Data Competence Center"],
            }
        ]
    }


def test_role_request_needs_the_current_duties(client):
    assert call(client, "ben", "POST", "/role-requests", {"accept": False, "duties_version": "v1"}).status_code == 400
    assert call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "old"}).status_code == 409
    assert call(client, "anna", "POST", "/role-requests", {"accept": True, "duties_version": "v1"}).status_code == 409


def test_an_admin_cannot_request_the_role(client):
    response = call(client, "dcc", "POST", "/role-requests", {"accept": True, "duties_version": "v1"})

    assert response.status_code == 409
    assert "Admin" in response.json()["detail"]


def test_role_request_flow(client):
    rid = call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"}).json()["request"][
        "id"
    ]
    assert call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"}).status_code == 409
    assert (
        call(
            client, "ben", "POST", f"/admin/role-requests/{rid}", {"action": "grant", "status": "requested"}
        ).status_code
        == 403
    )
    # The head of the Dienststelle no longer confirms: DCC grants the request as it comes in.
    assert (
        call(
            client, "dcc", "POST", f"/admin/role-requests/{rid}", {"action": "approve", "status": "requested"}
        ).status_code
        == 400
    )
    r = call(
        client,
        "dcc",
        "POST",
        f"/admin/role-requests/{rid}",
        {"action": "grant", "status": "requested", "note": "AD-Antrag 42"},
    )
    assert (r.json()["request"]["status"], r.json()["request"]["note"]) == ("granted", "AD-Antrag 42")
    assert r.json()["request"]["kind"] == "request"


def test_a_request_approved_under_the_old_flow_is_still_granted(client):
    rid = call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"}).json()["request"][
        "id"
    ]
    _set_status(client, rid, "approved")

    r = call(client, "dcc", "POST", f"/admin/role-requests/{rid}", {"action": "grant", "status": "approved"})

    assert r.json()["request"]["status"] == "granted"


def test_a_user_withdraws_only_their_own_open_request(client):
    rid = call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"}).json()["request"][
        "id"
    ]

    assert call(client, "anna", "POST", f"/role-requests/{rid}/withdraw").status_code == 404
    assert call(client, "ben", "POST", f"/role-requests/{rid}/withdraw").json()["request"]["status"] == "withdrawn"
    assert call(client, "ben", "POST", f"/role-requests/{rid}/withdraw").status_code == 409


def test_oversized_and_broken_bodies_are_refused(client):
    big = FORM | {"purpose": "x" * 70_000}
    assert call(client, "anna", "PUT", "/knowledge/kb1/declaration", big).status_code == 413
    r = client.put(
        P + "/knowledge/kb1/declaration",
        content=b"{",
        headers={"x-test-user": "anna", "content-type": "application/json"},
    )
    assert r.status_code == 400


def test_only_json_is_accepted_so_form_posts_from_other_pages_need_a_preflight(client):
    r = client.post(
        P + "/admin/role-requests/x",
        content=b'{"action": "grant", "status": "approved"}',
        headers={"x-test-user": "dcc", "content-type": "text/plain"},
    )

    assert r.status_code == 415


def test_detail_offers_the_owners_scopes_also_to_an_admin(client):
    detail = call(client, "dcc", "GET", "/knowledge/kb2").json()

    assert detail["item"]["id"] == "kb2"
    assert [o["label"] for o in detail["scope_options"]] == [
        "Kanton Basel-Stadt",
        "Finanzdepartement",
        "Finanzdepartement \\ Steuerverwaltung",
    ]
    assert call(client, "anna", "GET", "/knowledge/kb2").status_code == 404


def test_requests_say_whether_a_grant_still_waits_for_the_next_login(client):
    rid = call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"}).json()["request"][
        "id"
    ]
    assert call(client, "ben", "GET", "/me").json()["requests"][0]["grant_pending"] is False
    call(client, "dcc", "POST", f"/admin/role-requests/{rid}", {"action": "grant", "status": "requested"})

    assert call(client, "ben", "GET", "/me").json()["requests"][0]["grant_pending"] is True
    assert [r["grant_pending"] for r in call(client, "dcc", "GET", "/admin").json()["requests"]] == [True]


def test_note_lengths_count_what_is_stored(client):
    rid = call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"}).json()["request"][
        "id"
    ]
    r = call(
        client,
        "dcc",
        "POST",
        f"/admin/role-requests/{rid}",
        {"action": "grant", "status": "requested", "note": "x" * 1000 + "\n"},
    )

    assert r.status_code == 200 and len(r.json()["request"]["note"]) == 1000


def test_a_granted_request_is_not_requested_again(client):
    rid = call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"}).json()["request"][
        "id"
    ]
    call(client, "dcc", "POST", f"/admin/role-requests/{rid}", {"action": "grant", "status": "requested"})

    r = call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"})

    assert r.status_code == 409
    assert "nächsten Anmeldung" in r.json()["detail"]


def test_without_the_group_long_after_a_grant_the_role_can_be_requested_again(client, monkeypatch):
    rid = call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"}).json()["request"][
        "id"
    ]
    call(client, "dcc", "POST", f"/admin/role-requests/{rid}", {"action": "grant", "status": "requested"})
    later = store.time.time() + policy.GRANT_PENDING_DAYS * policy.DAY + 1
    monkeypatch.setattr(store.time, "time", lambda: later)  # the role was revoked in Entra meanwhile

    r = call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"})

    assert (r.status_code, r.json()["request"]["status"]) == (200, "requested")


def test_notes_added_at_a_later_step_keep_the_limit_together(client):
    rid = call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"}).json()["request"][
        "id"
    ]
    # A note from the old approval step, then DCC's note at the grant.
    _set_status(client, rid, "approved", note="x" * 900)

    r = call(
        client,
        "dcc",
        "POST",
        f"/admin/role-requests/{rid}",
        {"action": "grant", "status": "approved", "note": "y" * 200},
    )

    assert r.status_code == 400 and "bisherigen Notiz" in r.json()["detail"]


def test_a_decision_on_a_stale_view_is_refused_even_if_the_action_fits_the_new_status(client):
    rid = call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"}).json()["request"][
        "id"
    ]
    # Admin B grants while admin A still sees "approved" (a request from the old flow).
    _set_status(client, rid, "approved")
    call(client, "dcc", "POST", f"/admin/role-requests/{rid}", {"action": "grant", "status": "approved"})

    r = call(client, "dcc", "POST", f"/admin/role-requests/{rid}", {"action": "reject", "status": "approved"})

    assert r.status_code == 409
    assert call(client, "ben", "GET", "/me").json()["requests"][0]["status"] == "granted"
    assert call(client, "dcc", "POST", f"/admin/role-requests/{rid}", {"action": "reject"}).status_code == 409


def test_a_knowledge_admin_without_a_request_confirms_the_duties(client):
    # Ben is not in the group: nothing to confirm, he requests the role.
    assert (
        call(client, "ben", "POST", "/role-acknowledgement", {"accept": True, "duties_version": "v1"}).status_code
        == 409
    )
    assert (
        call(client, "anna", "POST", "/role-acknowledgement", {"accept": True, "duties_version": "old"}).status_code
        == 409
    )

    r = call(client, "anna", "POST", "/role-acknowledgement", {"accept": True, "duties_version": "v1"})

    request = r.json()["request"]
    assert (request["status"], request["kind"], request["decided_by"]) == ("granted", "acknowledgement", "anna")
    assert request["grant_pending"] is False  # she has the role already
    assert (
        call(client, "anna", "POST", "/role-acknowledgement", {"accept": True, "duties_version": "v1"}).status_code
        == 409
    )
    admin = call(client, "dcc", "GET", "/admin").json()["knowledge_admins"][0]
    assert (admin["granted_request"], admin["granted_kind"]) == (True, "acknowledgement")


def test_dcc_records_an_earlier_grant_of_a_knowledge_admin(client):
    assert call(client, "anna", "POST", "/admin/knowledge-admins/anna", {"action": "record"}).status_code == 403
    assert call(client, "dcc", "POST", "/admin/knowledge-admins/ben", {"action": "record"}).status_code == 404
    assert call(client, "dcc", "POST", "/admin/knowledge-admins/anna", {"action": "promote"}).status_code == 400

    r = call(client, "dcc", "POST", "/admin/knowledge-admins/anna", {"action": "record", "note": "Antrag 2025"})

    admin = r.json()["knowledge_admins"][0]
    assert (admin["granted_request"], admin["granted_kind"]) == (True, "recorded")
    request = r.json()["requests"][0]
    assert (request["status"], request["decided_by"], request["note"]) == ("granted", "dcc", "Antrag 2025")
    assert call(client, "dcc", "POST", "/admin/knowledge-admins/anna", {"action": "record"}).status_code == 409
    assert call(client, "dcc", "POST", "/admin/knowledge-admins/anna", {"action": "mail"}).status_code == 409


def test_dcc_asks_the_janitor_to_mail_a_knowledge_admin_once_at_a_time(client):
    r = call(client, "dcc", "POST", "/admin/knowledge-admins/anna", {"action": "mail"})

    ack = r.json()["knowledge_admins"][0]["ack_mail"]
    assert (ack["state"], ack["sent_at"]) == ("pending", None)
    again = call(client, "dcc", "POST", "/admin/knowledge-admins/anna", {"action": "mail"})
    assert again.status_code == 409 and "nächsten nächtlichen Lauf" in again.json()["detail"]


def test_the_contact_takes_canton_addresses_only(client):
    for contact in ("Anna", "anna@gmail.com", "Anna Muster <anna@bs.ch>", "", "a@bs.ch.example.com"):
        r = call(client, "anna", "PUT", "/knowledge/kb1/declaration", FORM | {"contact": contact})
        assert r.status_code == 400 and r.json()["detail"].startswith("Kontakt"), contact

    r = call(
        client, "anna", "PUT", "/knowledge/kb1/declaration", FORM | {"contact": "Anna@BS.ch; x@dsb.bs.ch anna@bs.ch"}
    )

    assert r.json()["item"]["declaration"]["contact"] == "anna@bs.ch, x@dsb.bs.ch"
    entry = call(client, "anna", "GET", "/directory").json()["entries"][0]
    assert entry["contacts"] == ["anna@bs.ch", "x@dsb.bs.ch"]


def test_every_declaration_is_in_the_directory(client):
    call(client, "anna", "PUT", "/knowledge/kb1/declaration", FORM | {"listed": False, "access_info": "Mail"})

    assert [e["id"] for e in call(client, "anna", "GET", "/directory").json()["entries"]] == ["kb1"]
    assert "access_info" not in call(client, "anna", "GET", "/directory").json()["entries"][0]


def test_a_nul_character_is_a_bad_request_not_a_database_error(client):
    r = call(client, "anna", "PUT", "/knowledge/kb1/declaration", FORM | {"purpose": "a\x00b"})

    assert r.status_code == 400


def test_a_non_string_action_is_a_bad_request(client):
    rid = call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"}).json()["request"][
        "id"
    ]

    assert call(client, "dcc", "POST", f"/admin/role-requests/{rid}", {"action": ["grant"]}).status_code == 400


def test_duties_file_ships_and_its_version_follows_the_text():
    duties = api.load_duties()

    assert "Datenpool-Verbot" in duties["markdown"]
    assert len(duties["version"]) == 12


def _fake_open_webui(monkeypatch, current=None, verified=None):
    import sys
    from types import ModuleType

    class HTTPException(Exception):
        def __init__(self, status_code, detail=""):
            self.status_code, self.detail = status_code, detail

    fastapi = ModuleType("fastapi")
    fastapi.HTTPException, fastapi.Response, fastapi.BackgroundTasks = HTTPException, object, object
    security = ModuleType("fastapi.security")
    security.HTTPAuthorizationCredentials = lambda **kw: kw
    auth = ModuleType("open_webui.utils.auth")

    async def get_current_user(*_a):
        if current:
            raise HTTPException(current)
        return SimpleNamespace(role="pending" if verified else "user")

    def get_verified_user(user):
        if user.role == "pending":
            raise HTTPException(verified)
        return user

    auth.get_current_user, auth.get_verified_user = get_current_user, get_verified_user
    for name, module in (("fastapi", fastapi), ("fastapi.security", security), ("open_webui.utils.auth", auth)):
        monkeypatch.setitem(sys.modules, name, module)


@pytest.mark.parametrize(
    ("current", "verified", "status"),
    [(401, None, 401), (403, None, 403), (None, 401, 403)],
)
def test_only_a_missing_or_expired_login_asks_to_sign_in_again(monkeypatch, current, verified, status):
    # A pending account or an API key that is not allowed here would loop through "sign in again".
    _fake_open_webui(monkeypatch, current, verified)
    request = SimpleNamespace(headers={})

    with pytest.raises(api.Refused) as refused:
        asyncio.run(api.open_webui_user(request))

    assert refused.value.status == status


def _events(client, kind: str) -> list[tuple[str, str]]:
    from sqlalchemy import create_engine, text

    engine = create_engine(client.db_url)
    with engine.begin() as connection:
        rows = connection.execute(
            text("SELECT user_id, subject FROM bebbi_bot_gov_event WHERE kind = :kind"), {"kind": kind}
        ).all()
    engine.dispose()
    return [(r[0], r[1]) for r in rows]


SENDING = FakeMail()


@pytest.mark.parametrize("client", [SENDING], indirect=True)
def test_the_duties_mail_goes_out_with_the_request(client):
    SENDING.sent.clear()
    rid = call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"}).json()["request"][
        "id"
    ]

    [sent] = SENDING.sent
    assert sent["To"] == "ben@bs.ch"
    assert "Hallo Ben" in sent.get_content()
    assert f"https://chat{policy.UI_PATH}/" in sent.get_content()
    # Recorded as the janitor records it, so its next run does not send it again.
    assert _events(client, "duties_mail") == [("ben", rid)]


@pytest.mark.parametrize("client", [SENDING], indirect=True)
def test_the_acknowledgement_mail_goes_out_right_away(client):
    SENDING.sent.clear()
    r = call(client, "anna", "POST", "/role-acknowledgement", {"accept": True, "duties_version": "v1"})

    assert r.status_code == 200
    [sent] = SENDING.sent
    assert sent["To"] == "anna@bs.ch"
    assert "Hallo Anna" in sent.get_content()
    assert _events(client, "duties_mail") == [("anna", r.json()["request"]["id"])]


@pytest.mark.parametrize("client", [SENDING], indirect=True)
def test_the_confirmation_mail_dcc_asks_for_goes_out_right_away(client):
    SENDING.sent.clear()
    view = call(client, "dcc", "POST", "/admin/knowledge-admins/anna", {"action": "mail"}).json()

    [sent] = SENDING.sent
    assert sent["To"] == "anna@bs.ch"
    assert "#/rolle" in sent.get_content()
    [admin] = [m for m in view["knowledge_admins"] if m["id"] == "anna"]
    assert admin["ack_mail"]["state"] == "sent"
    assert _events(client, "ack_mail") == [("dcc", "anna")]


@pytest.mark.parametrize("client", [FakeMail(error="SMTPServerDisconnected: gone")], indirect=True)
def test_a_mail_the_relay_does_not_take_is_left_to_the_janitor(client):
    view = call(client, "dcc", "POST", "/admin/knowledge-admins/anna", {"action": "mail"}).json()
    call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"})

    [admin] = [m for m in view["knowledge_admins"] if m["id"] == "anna"]
    assert admin["ack_mail"]["state"] == "pending"
    assert _events(client, "ack_mail") == []
    assert _events(client, "duties_mail") == []


def test_without_sending_the_janitor_sends(client):
    view = call(client, "dcc", "POST", "/admin/knowledge-admins/anna", {"action": "mail"}).json()

    [admin] = [m for m in view["knowledge_admins"] if m["id"] == "anna"]
    assert admin["ack_mail"]["state"] == "pending"


def test_sending_is_off_in_the_dry_run_and_without_a_relay():
    relay = {"DCC_SMTP_HOST": "relay", "DCC_MAIL_FROM": "dcc@bs.ch"}
    assert not mail.DirectMail(relay).enabled  # dry run unless switched off
    assert mail.DirectMail(relay | {"BEBBI_BOT_GOVERNANCE_DRY_RUN": "false"}).enabled
    assert not mail.DirectMail({"DCC_MAIL_FROM": "dcc@bs.ch", "BEBBI_BOT_GOVERNANCE_DRY_RUN": "false"}).enabled
    assert not mail.DirectMail({"DCC_SMTP_HOST": "relay", "BEBBI_BOT_GOVERNANCE_DRY_RUN": "false"}).enabled


def test_relay_settings_are_the_dcc_names_only():
    on = {"DCC_SMTP_HOST": "relay", "DCC_MAIL_FROM": "dcc@bs.ch", "BEBBI_BOT_GOVERNANCE_DRY_RUN": "false"}
    pod = mail.DirectMail(on | {"DCC_SMTP_PORT": "587"})
    assert (pod.host, pod.port, pod.require_tls, pod.enabled) == ("relay", 587, True, True)
    assert not mail.DirectMail(on | {"DCC_SMTP_REQUIRE_TLS": "false"}).require_tls
    assert not mail.DirectMail(on | {"DCC_SMTP_PORT": "abc"}).enabled
    janitor = mail.DirectMail({"SMTP_HOST": "old", "MAIL_FROM": "dcc@bs.ch", "BEBBI_BOT_GOVERNANCE_DRY_RUN": "false"})
    assert (janitor.host, janitor.sender, janitor.enabled) == ("", "", False)


class FakeGroupWriter:
    """Records whom the page adds to and removes from the Entra group, or fails with `error`."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.added = []
        self.removed = []

    async def add_member(self, object_id: str) -> None:
        if self.error is not None:
            raise self.error
        self.added.append(object_id)

    async def remove_member(self, object_id: str) -> None:
        if self.error is not None:
            raise self.error
        self.removed.append(object_id)


GROUP_WRITER = FakeGroupWriter()


@pytest.mark.parametrize("client", [{"group_writer": GROUP_WRITER, "direct_mail": SENDING}], indirect=True)
def test_self_service_adds_the_user_to_the_group_and_grants_the_request(client):
    GROUP_WRITER.added.clear()
    SENDING.sent.clear()
    assert call(client, "ben", "GET", "/me").json()["self_service"] is True

    r = call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"})

    request = r.json()["request"]
    assert (request["status"], request["decided_by"], request["grant_pending"]) == ("granted", "self-service", True)
    assert GROUP_WRITER.added == [BEN_ENTRA_ID]
    assert _events(client, "role_granted") == [("self-service", request["id"])]
    [sent] = SENDING.sent
    assert "wurde Dir erteilt" in sent.get_content()
    # Granted: a second request waits for the next login instead of adding again.
    assert call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"}).status_code == 409
    assert GROUP_WRITER.added == [BEN_ENTRA_ID]


@pytest.mark.parametrize("client", [{"group_writer": FakeGroupWriter()}], indirect=True)
def test_without_an_entra_object_id_the_request_waits_for_dcc(client):
    # Anna's org row has no object id (her last login was before it was stored).
    from sqlalchemy import create_engine, text

    engine = create_engine(client.db_url)
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM group_member WHERE user_id = 'anna'"))
    engine.dispose()

    r = call(client, "anna", "POST", "/role-requests", {"accept": True, "duties_version": "v1"})

    assert r.json()["request"]["status"] == "requested"


@pytest.mark.parametrize(
    "client", [{"group_writer": FakeGroupWriter(error=api.entra.EntraError("HTTP 403 denied"))}], indirect=True
)
def test_when_entra_refuses_the_request_waits_for_dcc(client):
    r = call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"})

    request = r.json()["request"]
    assert request["status"] == "requested"
    assert _events(client, "grant_failed") == [("self-service", request["id"])]


def test_without_self_service_the_page_says_dcc_grants(client):
    assert call(client, "ben", "GET", "/me").json()["self_service"] is False


def _sql(client, statement: str, **params) -> None:
    from sqlalchemy import create_engine, text

    engine = create_engine(client.db_url)
    with engine.begin() as connection:
        connection.execute(text(statement), params)
    engine.dispose()


def _ben_is_a_knowledge_admin_without_knowledge(client) -> dict:
    """Ben requests the role (self-service), logs in again (in the group) and deletes his knowledge base."""
    request = call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"}).json()["request"]
    _sql(client, "INSERT INTO group_member (id, group_id, user_id) VALUES ('m2', 'grp', 'ben')")
    _sql(client, "DELETE FROM knowledge WHERE user_id = 'ben'")
    return request


RETURN_WRITER = FakeGroupWriter()


@pytest.mark.parametrize("client", [{"group_writer": RETURN_WRITER}], indirect=True)
def test_a_knowledge_admin_without_knowledge_hands_the_role_back(client):
    RETURN_WRITER.added.clear()
    RETURN_WRITER.removed.clear()
    granted = _ben_is_a_knowledge_admin_without_knowledge(client)

    r = call(client, "ben", "POST", "/role-return")

    assert r.status_code == 200
    me = r.json()
    assert RETURN_WRITER.removed == [BEN_ENTRA_ID]
    assert (me["is_knowledge_admin"], me["return_pending"]) == (True, True)  # in the group until the next login
    assert [(q["id"], q["status"], q["grant_pending"]) for q in me["requests"]] == [(granted["id"], "returned", False)]
    assert _events(client, "role_return") == [("ben", "ben")]
    # Until the next login: no second hand-back, no new request, no acknowledgement.
    for path, body in (
        ("/role-return", {}),
        ("/role-requests", {"accept": True, "duties_version": "v1"}),
        ("/role-acknowledgement", {"accept": True, "duties_version": "v1"}),
    ):
        refused = call(client, "ben", "POST", path, body)
        assert (refused.status_code, refused.json()["detail"]) == (409, api.RETURN_PENDING), path
    [ben] = [m for m in call(client, "dcc", "GET", "/admin").json()["knowledge_admins"] if m["id"] == "ben"]
    assert ben["return_pending"] is True

    # Next login: out of the group, and the role can be requested again.
    _sql(client, "DELETE FROM group_member WHERE user_id = 'ben'")
    assert call(client, "ben", "GET", "/me").json()["return_pending"] is False
    again = call(client, "ben", "POST", "/role-requests", {"accept": True, "duties_version": "v1"})
    assert again.json()["request"]["status"] == "granted"
    _sql(client, "INSERT INTO group_member (id, group_id, user_id) VALUES ('m3', 'grp', 'ben')")
    assert call(client, "ben", "GET", "/me").json()["return_pending"] is False  # granted after the hand-back


@pytest.mark.parametrize("client", [{"group_writer": FakeGroupWriter()}], indirect=True)
def test_the_role_is_handed_back_only_without_own_knowledge(client):
    # Anna is in the group and owns kb1.
    r = call(client, "anna", "POST", "/role-return")

    assert r.status_code == 409
    assert "Lösche ihn zuerst" in r.json()["detail"]
    assert call(client, "anna", "GET", "/me").json()["return_pending"] is False


@pytest.mark.parametrize(
    "client", [{"group_writer": FakeGroupWriter(error=api.entra.EntraError("HTTP 403 denied"))}], indirect=True
)
def test_when_entra_refuses_the_role_stays(client):
    _sql(client, "INSERT INTO group_member (id, group_id, user_id) VALUES ('m2', 'grp', 'ben')")
    _sql(client, "DELETE FROM knowledge WHERE user_id = 'ben'")

    r = call(client, "ben", "POST", "/role-return")

    assert r.status_code == 502
    assert _events(client, "return_failed") == [("ben", "ben")]
    assert call(client, "ben", "GET", "/me").json()["return_pending"] is False


def test_without_self_service_dcc_removes_the_role(client):
    _sql(client, "INSERT INTO group_member (id, group_id, user_id) VALUES ('m2', 'grp', 'ben')")
    _sql(client, "DELETE FROM knowledge WHERE user_id = 'ben'")

    r = call(client, "ben", "POST", "/role-return")

    assert (r.status_code, "DCC" in r.json()["detail"]) == (409, True)


@pytest.mark.parametrize("client", [{"group_writer": FakeGroupWriter()}], indirect=True)
def test_only_a_knowledge_admin_hands_the_role_back(client):
    _sql(client, "DELETE FROM knowledge WHERE user_id = 'ben'")

    r = call(client, "ben", "POST", "/role-return")

    assert (r.status_code, r.json()["detail"]) == (409, "Du hast die Rolle Wissensspeicher-Admin nicht.")
