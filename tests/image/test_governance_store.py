"""Store of the governance manager against SQLite (the SQL is kept portable to Postgres)."""

import pytest

from bebbi_bot_governance import policy, store
from tests.image.governance_db import insert, make_sessions, sync_engine

DCC = ["Präsidialdepartement", "Statistisches Amt", "Data Competence Center"]
FORM = {
    "scope": DCC[:2],
    "purpose": "Entscheide",
    "contact": "anna@bs.ch",
    "access_info": "",
    "personal_data": False,
    "dsfa_ref": "",
    "dsfa_submitted": False,
    "swa_done": True,
    "head_approval": "Max Leiter",
    "listed": True,
}


@pytest.fixture
async def db():
    engine, sessions = await make_sessions()
    async with sessions() as s:
        await insert(s, "user", id="anna", name="Anna", email="anna@bs.ch", role="user")
        await insert(s, "user", id="ben", name="Ben", email="ben@bs.ch", role="user")
        await insert(s, "knowledge", id="kb1", user_id="anna", name="Entscheide", description="d", created_at=1)
        await insert(s, "knowledge", id="kb2", user_id="anna", name="Handbuch", description="", created_at=1)
        await insert(s, "knowledge", id="kb3", user_id="ben", name="Bens", description="", created_at=1)
        for i in range(3):
            await insert(s, "knowledge_file", id=f"kf{i}", knowledge_id="kb1", file_id=f"f{i}", user_id="anna")
        await insert(
            s,
            "access_grant",
            id="g1",
            resource_type="knowledge",
            resource_id="kb1",
            principal_type="user",
            principal_id="*",
            permission="read",
            created_at=1,
        )
        await insert(s, "group", id="grp", user_id="admin", name="KA")
        await insert(s, "group_member", id="m1", group_id="grp", user_id="anna")
        yield s
    await engine.dispose()


def _version(engine) -> int:
    with engine.connect() as connection:
        return connection.execute(store.text("SELECT max(version) FROM bebbi_bot_schema_version")).scalar()


def _tables(engine) -> set[str]:
    with engine.connect() as connection:
        rows = connection.execute(store.text("SELECT name FROM sqlite_master WHERE type = 'table'")).all()
    return {r[0] for r in rows}


def test_a_fresh_database_is_migrated_to_the_current_version(tmp_path):
    engine = sync_engine(tmp_path / "db.sqlite")
    with engine.begin() as connection:
        assert store.migrate(connection) == (0, store.SCHEMA_VERSION)

    assert _version(engine) == store.SCHEMA_VERSION
    assert {"bebbi_bot_gov_declaration", "bebbi_bot_gov_role_request", "bebbi_bot_retention_notice"} <= _tables(engine)


def test_migrating_again_changes_nothing(tmp_path):
    engine = sync_engine(tmp_path / "db.sqlite")
    with engine.begin() as connection:
        store.migrate(connection)
    with engine.begin() as connection:
        assert store.migrate(connection) == (store.SCHEMA_VERSION, store.SCHEMA_VERSION)


def test_tables_created_before_versioning_are_adopted(tmp_path):
    engine = sync_engine(tmp_path / "db.sqlite")
    with engine.begin() as connection:
        connection.execute(store.text(store.MIGRATIONS[0][0]))
        connection.execute(store.text("INSERT INTO bebbi_bot_gov_user_org VALUES ('anna', 'PD', 'StatA', 1)"))
        store.migrate(connection)

    with engine.connect() as connection:
        assert connection.execute(store.text("SELECT count(*) FROM bebbi_bot_gov_user_org")).scalar() == 1


def test_a_new_step_runs_once_on_a_database_at_the_previous_version(tmp_path, monkeypatch):
    engine = sync_engine(tmp_path / "db.sqlite")
    with engine.begin() as connection:
        store.migrate(connection)
    step = ("ALTER TABLE bebbi_bot_gov_declaration ADD COLUMN review_note TEXT NOT NULL DEFAULT ''",)
    monkeypatch.setattr(store, "MIGRATIONS", (*store.MIGRATIONS, step))
    monkeypatch.setattr(store, "SCHEMA_VERSION", len(store.MIGRATIONS))

    with engine.begin() as connection:
        assert store.migrate(connection) == (store.SCHEMA_VERSION - 1, store.SCHEMA_VERSION)
    with engine.begin() as connection:  # a second ALTER would fail: the step must not run again
        assert store.migrate(connection) == (store.SCHEMA_VERSION, store.SCHEMA_VERSION)
    assert _version(engine) == store.SCHEMA_VERSION


def test_a_database_newer_than_the_code_is_left_alone(tmp_path):
    engine = sync_engine(tmp_path / "db.sqlite")
    with engine.begin() as connection:
        store.migrate(connection)
        connection.execute(store.text("UPDATE bebbi_bot_schema_version SET version = 99"))
    with engine.begin() as connection:
        assert store.migrate(connection) == (99, 99)


async def test_org_is_stored_and_updated(db):
    await store.save_org(db, "anna", "Präsidialdepartement", "Statistisches Amt\\Data Competence Center")
    await store.save_org(db, "anna", "Präsidialdepartement", "Statistisches Amt\\Data Competence Center")

    assert await store.org_of(db, "anna") == DCC
    assert await store.org_of(db, "nobody") == []


async def test_names_are_stored_with_the_org_unit(db):
    await store.save_org(db, "anna", "Präsidialdepartement", "Statistisches Amt", "Anna", "Muster")

    assert (await store.user_org_profile(db, "anna"))[1:] == ("Anna", "Muster")
    assert (await store.user_org_profile(db, "nobody"))[1:] == ("", "")


async def test_the_entra_object_id_is_kept_when_a_login_does_not_bring_one(db):
    oid = "0f6e2a4c-1b3d-4e5f-8a9b-0c1d2e3f4a5b"
    assert await store.entra_id(db, "anna") == ""
    await store.save_org(db, "anna", "Präsidialdepartement", "Statistisches Amt", entra_id=oid)
    await store.save_org(db, "anna", "Präsidialdepartement", "Statistisches Amt")

    assert await store.entra_id(db, "anna") == oid


def test_migration_2_keeps_one_open_request_per_user(tmp_path, monkeypatch):
    engine = sync_engine(tmp_path / "db.sqlite")
    monkeypatch.setattr(store, "MIGRATIONS", store.MIGRATIONS[:1])
    monkeypatch.setattr(store, "SCHEMA_VERSION", 1)
    with engine.begin() as connection:
        store.migrate(connection)
        for rid, user, status, created in (
            ("r1", "ben", "requested", 1),
            ("r2", "ben", "approved", 2),
            ("r3", "ben", "requested", 3),
            ("r4", "cleo", "requested", 5),
            ("r5", "cleo", "requested", 4),
        ):
            connection.execute(
                store.text(
                    "INSERT INTO bebbi_bot_gov_role_request VALUES (:id, :user, :status, 'v1', '', '', '', '', :at, :at)"
                ),
                {"id": rid, "user": user, "status": status, "at": created},
            )
    monkeypatch.undo()

    with engine.begin() as connection:
        assert store.migrate(connection) == (1, store.SCHEMA_VERSION)
        rows = dict(connection.execute(store.text("SELECT id, status FROM bebbi_bot_gov_role_request")).all())
        withdrawn = connection.execute(
            store.text("SELECT subject, user_id, kind FROM bebbi_bot_gov_event ORDER BY subject")
        ).all()
        by = dict(connection.execute(store.text("SELECT id, decided_by FROM bebbi_bot_gov_role_request")).all())
    # Ben keeps the approved one, Cleo the older of two; each withdrawal is logged.
    assert rows == {"r1": "withdrawn", "r2": "approved", "r3": "withdrawn", "r4": "withdrawn", "r5": "requested"}
    assert [tuple(w) for w in withdrawn] == [(r, "migration", "role_withdrawn") for r in ("r1", "r3", "r4")]
    assert (by["r1"], by["r2"]) == ("migration", "")


async def test_a_second_open_request_is_refused_by_the_database(db):
    assert await store.create_role_request(db, "ben", "v1", "# Pflichten")
    assert await store.create_role_request(db, "ben", "v1", "# Pflichten") is None
    assert len(await store.role_requests(db, "ben")) == 1


async def test_a_note_is_not_added_past_the_limit_of_the_row_as_it_is_now(db):
    rid = await store.create_role_request(db, "ben", "v1", "# Pflichten")
    # Another admin's note landed after this admin read the request.
    await store.update_role_request(db, rid, "approved", "admin", ("requested",), head_name="M", note="x" * 900)

    assert not await store.update_role_request(
        db, rid, "granted", "dcc", ("approved",), note="y" * 200, note_limit=1000
    )
    assert (await store.role_request(db, rid))["status"] == "approved"


async def test_shares_count_each_user_or_group_once_and_not_the_public_grant(db):
    for gid, principal_type, principal, permission in (
        ("g2", "user", "ben", "read"),
        ("g3", "user", "ben", "write"),
        ("g4", "group", "grp", "read"),
    ):
        await insert(
            db,
            "access_grant",
            id=gid,
            resource_type="knowledge",
            resource_id="kb1",
            principal_type=principal_type,
            principal_id=principal,
            permission=permission,
            created_at=1,
        )

    row = await store.knowledge(db, "kb1")

    assert (row["grants"], row["public"]) == (2, True)


async def test_knowledge_list_counts_documents_and_shares(db):
    rows = {r["id"]: r for r in await store.knowledge_list(db, "anna")}

    assert set(rows) == {"kb1", "kb2"}
    assert rows["kb1"]["documents"] == 3
    assert rows["kb1"]["grants"] == 0  # public only: no user or group shared with
    assert rows["kb1"]["public"] is True
    assert rows["kb1"]["status"] == "missing"
    assert len(await store.knowledge_list(db)) == 3


async def test_declaration_sets_the_yearly_due_date_and_logs_an_event(db):
    await store.save_declaration(db, "kb1", FORM, "anna", renewal=False)

    row = await store.knowledge(db, "kb1")
    d = row["declaration"]
    assert d["scope"] == DCC[:2]
    assert d["next_due_at"] - d["confirmed_at"] == policy.CONFIRMATION_DAYS * policy.DAY
    assert row["status"] == "ok"
    events = (await db.execute(store.text("SELECT kind, subject FROM bebbi_bot_gov_event"))).all()
    assert events == [("declaration", "kb1")]


async def test_a_renewal_overwrites_and_logs_a_confirmation(db):
    await store.save_declaration(db, "kb1", FORM, "anna", renewal=False)
    await store.save_declaration(db, "kb1", FORM | {"purpose": "Neu"}, "anna", renewal=True)

    assert (await store.knowledge(db, "kb1"))["declaration"]["purpose"] == "Neu"
    kinds = [r[0] for r in (await db.execute(store.text("SELECT kind FROM bebbi_bot_gov_event ORDER BY at"))).all()]
    assert sorted(kinds) == ["confirmation", "declaration"]


async def test_directory_shows_only_entries_in_the_viewers_scope(db):
    await store.save_declaration(db, "kb1", FORM, "anna", renewal=False)  # Statistisches Amt
    await store.save_declaration(db, "kb2", FORM | {"scope": []}, "anna", renewal=False)  # Kanton
    # Stored before every declaration was listed: still kept out.
    await store.save_declaration(db, "kb3", FORM | {"scope": [], "listed": False}, "ben", renewal=False)

    inside = [e["id"] for e in await store.directory(db, DCC)]
    outside = [e["id"] for e in await store.directory(db, ["Finanzdepartement"])]

    assert inside == ["kb1", "kb2"]
    assert outside == ["kb2"]


async def test_directory_names_the_owners_unit_and_the_contacts(db):
    await store.save_org(db, "anna", "Präsidialdepartement", "Statistisches Amt\\Data Competence Center")
    await store.save_declaration(db, "kb1", FORM | {"contact": "anna@bs.ch, team@dsb.bs.ch"}, "anna", renewal=False)
    await store.save_declaration(db, "kb3", FORM | {"scope": []}, "ben", renewal=False)

    entries = {e["id"]: e for e in await store.directory(db, DCC)}

    assert entries["kb1"]["owner_org"] == DCC
    assert entries["kb1"]["contacts"] == ["anna@bs.ch", "team@dsb.bs.ch"]
    assert entries["kb3"]["owner_org"] == []  # Ben has not logged in since the org capture


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ("Schraner, Yanick (yanick.schraner@bs.ch)", ["yanick.schraner@bs.ch"]),
        (
            "Muster Anna <Anna.Muster@BS.ch>; Team <team@gemeinde.riehen.ch>",
            ["anna.muster@bs.ch", "team@gemeinde.riehen.ch"],
        ),
        ("anna@bs.ch, anna@bs.ch", ["anna@bs.ch"]),
        ("Anna Muster, Tel. 061 267 00 00", []),
        ("anna@bs.ch.example.org x@notbs.ch", []),
    ],
)
async def test_directory_mails_only_the_addresses_of_an_old_free_text_contact(db, stored, expected):
    await store.save_declaration(db, "kb1", FORM | {"contact": stored}, "anna", renewal=False)

    [entry] = await store.directory(db, DCC)

    assert entry["contacts"] == expected


async def test_counts_for_the_menu_and_the_start_page(db):
    assert await store.knowledge_counts(db, "anna") == (2, 2)  # kb1, kb2: not declared
    await store.save_declaration(db, "kb1", FORM, "anna", renewal=False)  # Statistisches Amt, due in a year
    await store.save_declaration(db, "kb2", FORM | {"scope": []}, "anna", renewal=False)  # Kanton

    assert await store.knowledge_counts(db, "anna") == (2, 0)
    assert await store.directory_count(db, DCC) == 2
    assert await store.directory_count(db, ["Finanzdepartement"]) == 1
    # A deleted knowledge base keeps its declaration until the janitor's cleanup; it is not counted.
    await db.execute(store.text("DELETE FROM knowledge WHERE id = 'kb2'"))
    assert await store.directory_count(db, ["Finanzdepartement"]) == 0


async def test_open_role_requests_are_counted(db):
    await store.create_role_request(db, "ben", "v1", "# Pflichten")
    rid = await store.create_role_request(db, "anna", "v1", "# Pflichten")
    await store.update_role_request(db, rid, "withdrawn", "anna", ("requested",))

    assert await store.open_request_count(db) == 1


async def test_later_decisions_keep_the_head_and_add_to_the_note(db):
    rid = await store.create_role_request(db, "ben", "v1", "# Pflichten")
    await store.update_role_request(db, rid, "approved", "admin", ("requested",), head_name="Eva", note="AD-Antrag")
    await store.update_role_request(db, rid, "granted", "admin", ("approved",), head_name="", note="Gruppe ergänzt")

    req = await store.role_request(db, rid)
    assert (req["head_name"], req["note"]) == ("Eva", "AD-Antrag · Gruppe ergänzt")


async def test_group_membership(db):
    assert await store.is_member(db, "anna", "KA")
    assert not await store.is_member(db, "ben", "KA")
    assert [m["id"] for m in await store.group_members(db, "KA")] == ["anna"]
    await store.save_org(db, "anna", "Präsidialdepartement", "Statistisches Amt")
    (anna,) = await store.group_members(db, "KA")
    assert (anna["org"], anna["knowledge"]) == (["Präsidialdepartement", "Statistisches Amt"], 2)


async def test_role_request_lifecycle(db):
    rid = await store.create_role_request(db, "ben", "v1", "# Pflichten")
    assert await store.update_role_request(db, rid, "approved", "admin", ("requested",), head_name="Max Leiter")
    assert await store.update_role_request(db, rid, "granted", "admin", ("approved",), note="AD-Antrag 123")

    req = await store.role_request(db, rid)
    assert (req["status"], req["head_name"], req["note"], req["user_email"]) == (
        "granted",
        "Max Leiter",
        "AD-Antrag 123",
        "ben@bs.ch",
    )
    assert [r["id"] for r in await store.role_requests(db, "ben")] == [rid]
    assert req["user_org"] == []  # Ben has no org unit yet
    await store.save_org(db, "ben", "Finanzdepartement", "Steuerverwaltung\\Recht")
    assert (await store.role_request(db, rid))["user_org"] == ["Finanzdepartement", "Steuerverwaltung", "Recht"]
    assert await store.role_requests(db, "anna") == []


async def test_a_decision_on_a_request_that_changed_meanwhile_is_refused(db):
    rid = await store.create_role_request(db, "ben", "v1", "# Pflichten")
    assert await store.update_role_request(db, rid, "withdrawn", "ben", store.OPEN_STATUSES)

    # The admin read "requested" before the withdrawal; the update must not overwrite it.
    assert not await store.update_role_request(db, rid, "approved", "admin", ("requested",), head_name="Max")
    assert (await store.role_request(db, rid))["status"] == "withdrawn"


async def test_the_accepted_duties_text_is_kept_with_the_request(db):
    rid = await store.create_role_request(db, "ben", "v1", "# Pflichten A")

    row = (
        await db.execute(store.text("SELECT duties_text FROM bebbi_bot_gov_role_request WHERE id = :id"), {"id": rid})
    ).first()
    assert row[0] == "# Pflichten A"


async def test_acknowledged_and_recorded_requests_are_granted_at_once(db):
    ack = await store.create_role_request(db, "anna", "v1", "# Pflichten", kind="acknowledgement", actor_id="anna")
    rec = await store.create_role_request(db, "ben", "v1", "# Pflichten", "recorded", "dcc", "Antrag 2025")

    anna, ben = await store.role_request(db, ack), await store.role_request(db, rec)
    assert (anna["status"], anna["kind"], anna["decided_by"], anna["grant_pending"]) == (
        "granted",
        "acknowledgement",
        "anna",
        False,
    )
    assert (ben["status"], ben["kind"], ben["decided_by"], ben["note"]) == ("granted", "recorded", "dcc", "Antrag 2025")
    events = (await db.execute(store.text("SELECT kind, user_id FROM bebbi_bot_gov_event ORDER BY kind"))).all()
    assert [tuple(e) for e in events] == [("role_acknowledged", "anna"), ("role_recorded", "dcc")]
    with pytest.raises(ValueError, match="kind"):
        await store.create_role_request(db, "anna", "v1", "", kind="granted")


async def test_a_request_made_on_the_page_has_the_kind_request(db):
    rid = await store.create_role_request(db, "ben", "v1", "# Pflichten")

    assert (await store.role_request(db, rid))["kind"] == "request"


async def test_the_confirmation_mail_state_follows_the_latest_events(db):
    async def event(kind: str, subject: str, at: int) -> None:
        await insert(
            db,
            "bebbi_bot_gov_event",
            id=f"{kind}-{subject}-{at}",
            at=at,
            user_id="x",
            kind=kind,
            subject=subject,
            data="{}",
        )

    await event("ack_mail_requested", "anna", 10)
    await event("ack_mail_requested", "ben", 10)
    await event("ack_mail", "ben", 20)
    await event("ack_mail_requested", "cleo", 10)
    await event("ack_mail_refused", "cleo", 20)
    await event("ack_mail", "dora", 20)  # no request: not listed
    await event("ack_mail_requested", "eva", 10)
    await event("ack_mail", "eva", 20)
    await event("ack_mail_requested", "eva", 30)  # asked again after the first mail

    mails = await store.ack_mails(db)

    assert {user: m["state"] for user, m in mails.items()} == {
        "anna": "pending",
        "ben": "sent",
        "cleo": "refused",
        "eva": "pending",
    }
    assert (mails["ben"]["requested_at"], mails["ben"]["sent_at"]) == (10, 20)
    assert mails["anna"]["sent_at"] is None


async def _grant(s, gid: str, kb: str, principal_type: str, principal_id: str, permission: str = "read") -> None:
    await insert(
        s,
        "access_grant",
        id=gid,
        resource_type="knowledge",
        resource_id=kb,
        principal_type=principal_type,
        principal_id=principal_id,
        permission=permission,
        created_at=1,
    )


async def test_readable_knowledge_follows_open_webui(db):
    # kb1: public (fixture). kb3: Ben's own. kb4: shared with Ben. kb5: shared with a parent group of Ben's group.
    # kb6: write grant only (Open WebUI writes a read row with it; without one there is no read). kb7: other user.
    await insert(db, "group", id="parent", user_id="admin", name="Departement")
    await insert(db, "group", id="child", user_id="admin", name="Team", parent_group_id="parent")
    await insert(db, "group_member", id="m2", group_id="child", user_id="ben")
    for kb in ("kb4", "kb5", "kb6", "kb7"):
        await insert(db, "knowledge", id=kb, user_id="anna", name=kb, description="", created_at=1)
    await _grant(db, "g4", "kb4", "user", "ben")
    await _grant(db, "g5", "kb5", "group", "parent")
    await _grant(db, "g6", "kb6", "user", "ben", "write")
    await _grant(db, "g7", "kb7", "user", "carla")

    assert await store.readable_knowledge(db, "ben") == {"kb1", "kb3", "kb4", "kb5"}


async def test_directory_marks_access_and_lists_shared_knowledge_outside_it(db):
    await store.save_declaration(db, "kb1", FORM, "anna", renewal=False)
    await store.save_declaration(db, "kb2", FORM, "anna", renewal=False)
    await insert(db, "knowledge", id="kb4", user_id="anna", name="Undeklariert", description="u", created_at=1)
    await _grant(db, "g4", "kb4", "user", "ben")
    await store.save_org(db, "anna", "Präsidialdepartement", "Statistisches Amt\\Data Competence Center")

    entries = {e["id"]: e for e in await store.directory(db, DCC, "ben")}
    elsewhere = await store.accessible_elsewhere(db, "ben", set(entries))

    assert entries["kb1"]["has_access"] is True  # public
    assert entries["kb2"]["has_access"] is False
    # Ben's own kb3 is on his own page; kb1 is in the directory already.
    assert elsewhere == [
        {
            "id": "kb4",
            "name": "Undeklariert",
            "description": "u",
            "owner_name": "Anna",
            "owner_org": DCC,
            "documents": 0,
            "declared": False,
        }
    ]
