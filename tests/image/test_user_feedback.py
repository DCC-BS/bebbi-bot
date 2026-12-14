"""Feedback route: what is accepted, what the GitHub issue says, the limits, and that the route asks for a login."""

import asyncio
import logging
import sys
import types
from types import ModuleType, SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Mount, Route
from starlette.testclient import TestClient

import user_feedback as hook

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 20
WEBP = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x00" * 8
CHAT = "123e4567-e89b-12d3-a456-426614174000"
CFG = hook.Settings("token", "DCC-BS/Feedback", "Bebbi Bot", "https://api.github.com", attachments=True)
ANNA = SimpleNamespace(id="anna", email="anna@bs.ch", role="user")


@pytest.fixture(autouse=True)
def clean():
    hook._sent.clear()


def feedback(**changes) -> hook.Feedback:
    fields = {"rating": "good", "message": "Gut, aber langsam."} | changes.pop("fields", {})
    return hook.validate(fields, changes.pop("files", []), changes.pop("attachments", True))


def refusal(fields, files=(), attachments=True) -> tuple[int, str]:
    with pytest.raises(hook.Refused) as refused:
        hook.validate(fields, list(files), attachments)
    return refused.value.status, refused.value.detail


# --- configuration ---------------------------------------------------------------------------------------------------


def test_defaults_are_the_feedback_repository_and_the_bebbi_bot_label(monkeypatch):
    monkeypatch.setenv(hook.TOKEN_ENV, "t")
    for name in (hook.REPO_ENV, hook.PROJECT_ENV, hook.API_ENV, hook.ATTACHMENTS_FLAG):
        monkeypatch.delenv(name, raising=False)
    assert hook.settings() == hook.Settings("t", "DCC-BS/Feedback", "Bebbi Bot", "https://api.github.com", True)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        (hook.TOKEN_ENV, " t "),
        (hook.TOKEN_ENV, ""),
        (hook.REPO_ENV, "no-owner"),
        (hook.REPO_ENV, "a/b/c"),
        (hook.PROJECT_ENV, "x" * 51),
        (hook.API_ENV, "api.github.com"),
    ],
)
def test_a_configuration_that_cannot_work_is_an_error_and_adds_no_route(monkeypatch, caplog, name, value):
    monkeypatch.setenv(hook.TOKEN_ENV, "t")
    monkeypatch.setenv(name, value)
    main = make_app()
    with caplog.at_level(logging.ERROR, logger="user_feedback"):
        assert hook.install_user_feedback_hook(main) is False
    assert any(r.levelno == logging.ERROR for r in caplog.records)  # post_import_hooks counts it as a failed hook
    assert TestClient(main.app).get(hook.ROUTE).text == "spa"


def test_attachments_can_be_switched_off(monkeypatch):
    monkeypatch.setenv(hook.TOKEN_ENV, "t")
    monkeypatch.setenv(hook.ATTACHMENTS_FLAG, "off")
    assert hook.settings().attachments is False


# --- validation ------------------------------------------------------------------------------------------------------


def test_a_feedback_needs_one_of_the_five_ratings_and_a_text():
    assert refusal({"message": "x"}) == (400, hook.RATING_MISSING)
    assert refusal({"rating": "super", "message": "x"}) == (400, hook.RATING_MISSING)
    assert refusal({"rating": "good"}) == (400, hook.MESSAGE_MISSING)
    assert refusal({"rating": "good", "message": " \n\t "}) == (400, hook.MESSAGE_MISSING)
    assert refusal({"rating": "good", "message": "x" * (hook.MAX_MESSAGE + 1)}) == (400, hook.MESSAGE_TOO_LONG)
    assert [feedback(fields={"rating": r}).rating for r in hook.RATINGS] == list(hook.RATINGS)


def test_control_characters_leave_the_text_but_line_breaks_stay():
    assert feedback(fields={"message": "  eins\x00\x1b[31m\nzwei\t3  "}).message == "eins[31m\nzwei\t3"


def test_context_fields_that_do_not_look_right_are_dropped_not_refused():
    good = feedback(fields={"page": "chat", "chat_id": CHAT, "language": "de-CH", "viewport": "1440x900"})
    assert (good.page, good.chat_id, good.language, good.viewport) == ("chat", CHAT, "de-CH", "1440x900")
    bad = feedback(
        fields={
            "page": "../admin",
            "chat_id": "1 OR 1=1",
            "language": "de\n- Injected: line",
            "viewport": "wide",
        }
    )
    assert (bad.page, bad.chat_id, bad.language, bad.viewport) == ("", "", "", "")


def test_attachments_are_images_by_their_first_bytes_not_by_their_name():
    sent = feedback(files=[("a.png", PNG), ("b.exe", JPEG)])
    assert [(a.name, a.ext) for a in sent.attachments] == [("a.png", "png"), ("b.exe", "jpg")]
    assert hook.image_ext(WEBP) == "webp"
    assert refusal({"rating": "good", "message": "x"}, [("a.png", b"MZ\x90\x00not an image")]) == (
        400,
        hook.NOT_AN_IMAGE,
    )
    assert refusal({"rating": "good", "message": "x"}, [("a.svg", b"<svg onload=alert(1)>")])[0] == 400


def test_attachment_limits():
    fields = {"rating": "good", "message": "x"}
    assert refusal(fields, [("a.png", PNG)] * (hook.MAX_FILES + 1)) == (400, hook.TOO_MANY_FILES)
    assert refusal(fields, [("a.png", PNG + b"\x00" * hook.MAX_FILE_BYTES)]) == (413, hook.TOO_LARGE)
    assert refusal(fields, [("a.png", PNG)], attachments=False) == (400, hook.NO_ATTACHMENTS)
    assert feedback(files=[("empty.png", b"")]).attachments == ()  # a file field without a file


def test_the_file_name_is_only_a_link_text_and_cannot_break_the_link():
    (attachment,) = feedback(files=[("Bild](https://evil.example) [x.png", PNG)]).attachments
    assert attachment.name == "Bild__https___evil.example_ _x.png"
    assert feedback(files=[("", PNG)]).attachments[0].name == "Bild.png"


# --- issue text ------------------------------------------------------------------------------------------------------


def test_the_issue_reads_as_in_the_other_apps_with_the_context_below():
    sent = feedback(fields={"page": "chat", "chat_id": CHAT, "language": "de-CH", "viewport": "1440x900"})
    title, body = hook.issue_text(
        sent, "Bebbi Bot", "anna@bs.ch", "0.13.5", "Mozilla/5.0", [("a.png", "https://github.com/x/a.png")]
    )
    assert title == "Bebbi Bot - Gut, aber langsam."
    assert body == (
        "Rating: good\n\nGut, aber langsam.\n\nContact Email: anna@bs.ch\n\n"
        f"Context:\n- Page: chat\n- Chat: {CHAT}\n- Open WebUI: 0.13.5\n- Language: de-CH\n- Viewport: 1440x900\n"
        "- Browser: Mozilla/5.0\n\nAttachments:\n- [a.png](https://github.com/x/a.png)"
    )


def test_the_mail_address_is_always_in_the_issue_and_empty_sections_are_left_out():
    _, body = hook.issue_text(feedback(), "Bebbi Bot", "anna@bs.ch", "", "", [])
    assert body == "Rating: good\n\nGut, aber langsam.\n\nContact Email: anna@bs.ch"  # no empty context heading
    _, body = hook.issue_text(feedback(), "Bebbi Bot", "", "", "", [])  # an account without an address
    assert body == "Rating: good\n\nGut, aber langsam."


def test_a_feedback_notifies_nobody_on_github():
    sent = feedback(fields={"message": "@octocat und @DCC-BS/team, schreibt an anna@bs.ch\n@zweite Zeile"})
    title, body = hook.issue_text(sent, "Bebbi Bot", "", "", "@agent", [])
    assert "@octocat" not in body and "@DCC-BS" not in body and "@zweite" not in body and "@agent" not in body
    assert "@​octocat" in body and "anna@bs.ch" in body  # an address is not a mention
    assert "@octocat" not in title


def test_the_title_is_one_short_line():
    title, _ = hook.issue_text(
        feedback(fields={"message": "erste\n\nzweite " + "x" * 100}), "Bebbi Bot", "", "", "", []
    )
    assert title == "Bebbi Bot - " + ("erste zweite " + "x" * 100)[: hook.TITLE_CHARS]


# --- per-user limit --------------------------------------------------------------------------------------------------


def test_a_user_is_over_the_limit_after_five_feedbacks_until_the_window_has_passed():
    for i in range(hook.MAX_PER_USER):
        assert not hook.over_limit("anna", now=i)
        hook.count("anna", now=i)
    assert hook.over_limit("anna", now=10) and not hook.over_limit("ben", now=10)
    assert hook.over_limit("anna", now=hook.WINDOW_SECONDS - 1)
    assert not hook.over_limit("anna", now=hook.WINDOW_SECONDS + 0.5)  # the first one fell out of the window


def test_tracked_users_are_bounded(monkeypatch):
    monkeypatch.setattr(hook, "MAX_TRACKED_USERS", 3)
    for i in range(3):
        hook.count(f"old{i}", now=0)
    hook.count("new", now=hook.WINDOW_SECONDS + 1)
    assert list(hook._sent) == ["new"]


# --- GitHub ----------------------------------------------------------------------------------------------------------


def test_attachments_are_committed_under_a_random_name_then_the_issue_is_created():
    calls = []

    async def call(session, method, url, token, payload):
        calls.append((method, url, token, payload))
        if method == "PUT":
            return {"content": {"html_url": "https://github.com/DCC-BS/Feedback/blob/main/attachments/x.png"}}
        return {"number": 7}

    sent = feedback(files=[("Mein Bild.png", PNG)])
    number = asyncio.run(hook.send_to_github(CFG, sent, "anna@bs.ch", "0.13.5", "UA", call=call))

    assert number == 7
    (put, issue) = calls
    assert put[0] == "PUT" and put[2] == "token"
    assert put[1].startswith("https://api.github.com/repos/DCC-BS/Feedback/contents/attachments/")
    assert put[1].endswith(".png") and "Mein" not in put[1]
    assert put[3]["content"] == __import__("base64").b64encode(PNG).decode()
    assert issue[:2] == ("POST", "https://api.github.com/repos/DCC-BS/Feedback/issues")
    assert issue[3]["labels"] == ["Bebbi Bot", "feedback"]
    assert "- [Mein Bild.png](https://github.com/DCC-BS/Feedback/blob/main/attachments/x.png)" in issue[3]["body"]


def test_an_upload_answer_without_a_link_stops_before_the_issue():
    calls = []

    async def call(session, method, url, token, payload):
        calls.append(method)
        return {"content": {"html_url": "javascript:alert(1)"}}

    with pytest.raises(hook.GitHubError):
        asyncio.run(hook.send_to_github(CFG, feedback(files=[("a.png", PNG)]), "", "", "", call=call))
    assert calls == ["PUT"]


# --- route -----------------------------------------------------------------------------------------------------------


def make_app():
    spa = Starlette(routes=[Route("/{path:path}", lambda r: PlainTextResponse("spa"), methods=["GET", "POST"])])
    return types.SimpleNamespace(app=Starlette(routes=[Mount("/", app=spa)]))


@pytest.fixture
def client(monkeypatch):
    """The route on an app, signed in as Anna, with GitHub replaced by a list of what would be sent."""
    monkeypatch.setenv(hook.TOKEN_ENV, "token")
    for name in (hook.REPO_ENV, hook.PROJECT_ENV, hook.API_ENV, hook.ATTACHMENTS_FLAG):
        monkeypatch.delenv(name, raising=False)
    sent = []

    async def signed_in_user(request):
        return ANNA

    async def send_to_github(cfg, feedback, email, version, user_agent):
        sent.append((feedback, email, user_agent))
        return 42

    monkeypatch.setattr(hook, "signed_in_user", signed_in_user)
    monkeypatch.setattr(hook, "send_to_github", send_to_github)
    main = make_app()
    assert hook.install_user_feedback_hook(main) is True
    c = TestClient(main.app)
    c.sent = sent
    return c


FORM = {"rating": "great", "message": "Sehr hilfreich", "page": "chat"}


def test_the_script_learns_from_get_that_the_button_may_show(client):
    assert client.get(hook.ROUTE).json() == {
        "enabled": True,
        "attachments": True,
        "max_files": hook.MAX_FILES,
        "max_file_bytes": hook.MAX_FILE_BYTES,
        "max_message": hook.MAX_MESSAGE,
    }


def test_a_posted_form_goes_to_github_with_the_mail_address_of_the_session(client):
    r = client.post(
        hook.ROUTE,
        data=FORM | {"email": "mallory@evil.example"},
        files=[("attachments", ("shot.png", PNG, "image/png"))],
        headers={"User-Agent": "Firefox"},
    )
    assert (r.status_code, r.json()) == (201, {"ok": True})
    ((sent, email, user_agent),) = client.sent
    assert (sent.rating, sent.message, sent.page) == ("great", "Sehr hilfreich", "chat")
    assert [(a.name, a.ext, a.data) for a in sent.attachments] == [("shot.png", "png", PNG)]
    assert (email, user_agent) == ("anna@bs.ch", "Firefox")


def test_refusals_answer_in_german_and_send_nothing(client):
    assert client.post(hook.ROUTE, data={"message": "x"}).json() == {"detail": hook.RATING_MISSING}
    assert client.post(hook.ROUTE, json=FORM).status_code == 400  # not a form
    files = [("attachments", (f"{i}.png", PNG, "image/png")) for i in range(hook.MAX_FILES + 1)]
    assert client.post(hook.ROUTE, data=FORM, files=files).status_code == 400
    assert client.post(hook.ROUTE, data=FORM, files=[("attachments", ("a.txt", b"text", "image/png"))]).json() == {
        "detail": hook.NOT_AN_IMAGE
    }
    assert client.sent == []


def test_the_body_is_capped(client, monkeypatch):
    monkeypatch.setattr(hook, "MAX_BODY", 2000)
    r = client.post(hook.ROUTE, data=FORM, files=[("attachments", ("a.png", PNG + b"\x00" * 3000, "image/png"))])
    assert (r.status_code, r.json()) == (413, {"detail": hook.TOO_LARGE})
    assert client.sent == []


def test_the_sixth_feedback_in_the_window_is_refused_and_refused_ones_do_not_count(client):
    for _ in range(3):
        assert client.post(hook.ROUTE, data={"message": "no rating"}).status_code == 400
    for _ in range(hook.MAX_PER_USER):
        assert client.post(hook.ROUTE, data=FORM).status_code == 201
    r = client.post(hook.ROUTE, data=FORM)
    assert (r.status_code, r.json()) == (429, {"detail": hook.TOO_MANY})
    assert len(client.sent) == hook.MAX_PER_USER


def test_a_github_failure_answers_502_and_keeps_the_feedback_out_of_the_log(client, monkeypatch, caplog):
    async def refused(*_a):
        raise hook.GitHubError(401, '{"message": "Bad credentials"}')

    async def unreachable(*_a):
        raise TimeoutError("https://api.github.example.invalid Sehr hilfreich")

    with caplog.at_level(logging.INFO, logger="user_feedback"):
        for failing in (refused, unreachable):
            monkeypatch.setattr(hook, "send_to_github", failing)
            r = client.post(hook.ROUTE, data=FORM)
            assert (r.status_code, r.json()) == (502, {"detail": hook.NOT_SENT})
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "401" in text and "Bad credentials" in text and "TimeoutError" in text
    assert "Sehr hilfreich" not in text and "anna" not in text


def test_a_sent_feedback_is_logged_without_the_user(client, caplog):
    with caplog.at_level(logging.INFO, logger="user_feedback"):
        client.post(hook.ROUTE, data=FORM)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "issue #42" in text and "anna" not in text and "Sehr hilfreich" not in text


# --- login -----------------------------------------------------------------------------------------------------------


def _fake_open_webui(monkeypatch, current=None, verified=None):
    class HTTPException(Exception):
        def __init__(self, status_code, detail=""):
            self.status_code, self.detail = status_code, detail

    fastapi = ModuleType("fastapi")
    fastapi.HTTPException, fastapi.Response, fastapi.BackgroundTasks = HTTPException, object, object
    security = ModuleType("fastapi.security")
    security.HTTPAuthorizationCredentials = lambda **kw: kw
    auth = ModuleType("open_webui.utils.auth")
    seen = {}

    async def get_current_user(request, response, background_tasks, credentials):
        seen["credentials"] = credentials
        if current:
            raise HTTPException(current)
        return SimpleNamespace(id="anna", email="anna@bs.ch", role="pending" if verified else "user")

    def get_verified_user(user):
        if user.role == "pending":
            raise HTTPException(verified)
        return user

    auth.get_current_user, auth.get_verified_user = get_current_user, get_verified_user
    for name, module in (("fastapi", fastapi), ("fastapi.security", security), ("open_webui.utils.auth", auth)):
        monkeypatch.setitem(sys.modules, name, module)
    return seen


@pytest.mark.parametrize(
    ("current", "verified", "status", "detail"),
    [(401, None, 401, hook.NOT_SIGNED_IN), (403, None, 403, hook.NOT_SIGNED_IN), (None, 401, 403, hook.NOT_ACTIVATED)],
)
def test_without_a_login_or_an_activated_account_both_methods_are_refused(
    monkeypatch, current, verified, status, detail
):
    _fake_open_webui(monkeypatch, current, verified)
    monkeypatch.setenv(hook.TOKEN_ENV, "token")
    sent = []
    monkeypatch.setattr(hook, "send_to_github", lambda *a: sent.append(a))
    main = make_app()
    hook.install_user_feedback_hook(main)
    c = TestClient(main.app)

    for response in (c.get(hook.ROUTE), c.post(hook.ROUTE, data=FORM)):
        assert (response.status_code, response.json()) == (status, {"detail": detail})
    assert sent == []


def test_the_login_is_checked_by_open_webui_with_the_bearer_token_of_the_request(monkeypatch):
    seen = _fake_open_webui(monkeypatch)
    request = SimpleNamespace(headers={"authorization": "Bearer abc"})
    user = asyncio.run(hook.signed_in_user(request))
    assert user.id == "anna" and seen["credentials"] == {"scheme": "Bearer", "credentials": "abc"}
    asyncio.run(hook.signed_in_user(SimpleNamespace(headers={})))  # cookie login: Open WebUI reads the cookie itself
    assert seen["credentials"] is None
