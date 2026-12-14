"""Org tree, visibility and declaration rules of the governance manager (docs/governance.md)."""

import pytest

from bebbi_bot_governance import org

DAY = 86400
NOW = 1_800_000_000
DCC = ["Präsidialdepartement", "Statistisches Amt", "Data Competence Center"]


def test_org_path_splits_the_abteilung_at_backslashes():
    assert org.org_path("Präsidialdepartement", "Statistisches Amt\\Data Competence Center") == DCC
    assert org.org_path("Finanzdepartement", "SH\\ES\\SBIk\\Team2") == [
        "Finanzdepartement",
        "SH",
        "ES",
        "SBIk",
        "Team2",
    ]


def test_org_path_drops_empty_segments_and_whitespace():
    assert org.org_path("  Präsidialdepartement ", "\\Statistisches  Amt\\\\") == [
        "Präsidialdepartement",
        "Statistisches Amt",
    ]


def test_org_path_without_company_is_empty_even_with_a_department():
    # Without the Departement the Abteilung cannot be placed in the tree.
    assert org.org_path("", "Statistisches Amt") == []
    assert org.org_path(None, None) == []


@pytest.mark.parametrize(
    ("scope", "viewer", "expected"),
    [
        ([], [], True),  # Kanton: everyone, also users without org data
        ([], DCC, True),
        (["Präsidialdepartement"], DCC, True),
        (["präsidialdepartement", "statistisches amt"], DCC, True),  # case folded
        (DCC, DCC[:2], False),  # a deeper scope is not visible higher up
        (["Finanzdepartement"], DCC, False),
        (["Präsidialdepartement", "Statistisches"], DCC, False),  # whole segments only
        (["Präsidialdepartement"], [], False),
    ],
)
def test_visible(scope, viewer, expected):
    assert org.visible(scope, viewer) is expected


def test_scope_must_be_a_prefix_of_the_owner_path():
    assert org.is_prefix([], DCC)
    assert org.is_prefix(DCC[:2], DCC)
    assert not org.is_prefix(["Finanzdepartement"], DCC)
    assert not org.is_prefix([*DCC, "Team"], DCC)


def test_scope_label():
    assert org.scope_label([]) == "Kanton Basel-Stadt"
    assert org.scope_label(DCC[:2]) == "Präsidialdepartement \\ Statistisches Amt"


@pytest.mark.parametrize(
    ("next_due", "expected"),
    [
        (None, "missing"),
        (NOW + 60 * DAY, "ok"),
        (NOW + 10 * DAY, "due"),
        (NOW - DAY, "overdue"),
    ],
)
def test_status(next_due, expected):
    assert org.status(next_due, NOW) == expected


def form(**over):
    base = {
        "scope": DCC[:2],
        "purpose": "Entscheide der Abteilung",
        "contact": "anna.muster@bs.ch",
        "personal_data": False,
        "dsfa_ref": "",
        "swa_done": True,
        "head_approval": "Max Leiter, 01.10.2026",
    }
    return base | over


def test_a_complete_first_declaration_is_accepted():
    clean = org.validate_declaration(form(), owner_path=DCC, is_admin=False, renewal=False)

    assert clean["scope"] == DCC[:2]
    assert clean["personal_data"] is False


@pytest.mark.parametrize(
    ("over", "needle"),
    [
        ({"purpose": " "}, "Zweck"),
        ({"contact": ""}, "Kontakt"),
        ({"contact": "Anna Muster"}, "Kontakt"),
        ({"contact": "anna@gmail.com"}, "Kontakt"),
        ({"contact": "anna@bs.ch.example.org"}, "Kontakt"),
        ({"contact": "anna@notbs.ch"}, "Kontakt"),
        ({"contact": "anna@notriehen.ch"}, "Kontakt"),
        ({"contact": "anna@riehen.ch.example.org"}, "Kontakt"),
        ({"contact": ".anna@bs.ch"}, "Kontakt"),
        ({"contact": ", ".join(f"p{i}@bs.ch" for i in range(11))}, "höchstens 10"),
        ({"contact": "a@bs.ch " * 200}, "Zeichen"),
        ({"contact": ["anna@bs.ch"]}, "Kontakt"),
        ({"head_approval": ""}, "Dienststellenleitung"),
        ({"swa_done": False}, "Schwellwertanalyse"),
        ({"scope": ["Finanzdepartement"]}, "Sichtbarkeit"),
        ({"scope": "Präsidialdepartement"}, "Sichtbarkeit"),
        ({"personal_data": True, "scope": DCC[:1], "dsfa_ref": "DSFA-1"}, "Personendaten"),
        ({"personal_data": True, "scope": DCC[:2], "dsfa_ref": "", "dsfa_submitted": True}, "DSFA"),
        ({"personal_data": True, "scope": DCC[:2], "dsfa_ref": "DSFA-1"}, "Vorabkonsultation"),
        ({"purpose": "x" * 5000}, "Zweck"),
    ],
)
def test_incomplete_or_invalid_declarations_are_refused(over, needle):
    with pytest.raises(org.Invalid, match=needle):
        org.validate_declaration(form(**over), owner_path=DCC, is_admin=False, renewal=False)


def test_the_contact_is_stored_as_unique_lower_case_addresses():
    clean = org.validate_declaration(
        form(contact=" Anna.Muster@BS.ch;\nteam@dsb.bs.ch, anna.muster@bs.ch Max.Muster@Riehen.ch "),
        owner_path=DCC,
        is_admin=False,
        renewal=False,
    )

    assert clean["contact"] == "anna.muster@bs.ch, team@dsb.bs.ch, max.muster@riehen.ch"
    assert org.contacts(clean["contact"]) == ["anna.muster@bs.ch", "team@dsb.bs.ch", "max.muster@riehen.ch"]


def test_every_declaration_is_listed_and_access_goes_through_the_contact():
    clean = org.validate_declaration(
        form(listed=False, access_info="Formular"), owner_path=DCC, is_admin=False, renewal=False
    )

    assert (clean["listed"], clean["access_info"]) == (True, "")


def test_personal_data_is_accepted_for_one_organ_with_a_dsfa():
    clean = org.validate_declaration(
        form(personal_data=True, dsfa_ref="DSFA-1", dsfa_submitted=True), owner_path=DCC, is_admin=False, renewal=False
    )

    assert clean["personal_data"] is True
    assert clean["dsfa_submitted"] is True


def test_the_dsfa_confirmation_is_dropped_without_personal_data():
    clean = org.validate_declaration(form(dsfa_submitted=True), owner_path=DCC, is_admin=False, renewal=False)

    assert clean["dsfa_submitted"] is False


def test_an_admin_may_set_any_scope_but_not_break_the_data_pool_ban():
    assert org.validate_declaration(
        form(scope=["Finanzdepartement", "SH"]), owner_path=DCC, is_admin=True, renewal=False
    )
    with pytest.raises(org.Invalid, match="Personendaten"):
        org.validate_declaration(
            form(scope=[], personal_data=True, dsfa_ref="x"), owner_path=DCC, is_admin=True, renewal=False
        )


def test_a_renewal_needs_every_confirmation():
    with pytest.raises(org.Invalid, match="bestätige "):
        org.validate_declaration(form(), owner_path=DCC, is_admin=False, renewal=True)
    review = {
        "still_needed": True,
        "personal_data_reviewed": True,
        "documents_reviewed": True,
        "sharing_reviewed": True,
    }

    assert org.validate_declaration(form(review=review), owner_path=DCC, is_admin=False, renewal=True)


def test_a_knowledge_base_that_is_no_longer_needed_cannot_be_confirmed():
    review = {
        "still_needed": False,
        "personal_data_reviewed": True,
        "documents_reviewed": True,
        "sharing_reviewed": True,
    }

    with pytest.raises(org.Invalid, match="löschen"):
        org.validate_declaration(form(review=review), owner_path=DCC, is_admin=False, renewal=True)
