"""Installation of the governance manager into Open WebUI's app and login flow."""

from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Mount
from starlette.testclient import TestClient

from bebbi_bot_governance import hook


@pytest.fixture(autouse=True)
def fresh_process(monkeypatch):
    monkeypatch.setattr(hook, "_migrated", False)
    monkeypatch.setattr(hook, "_failed_at", None)
    monkeypatch.setattr(hook, "_retry_lock", None)


def spa_app() -> Starlette:
    # Open WebUI mounts its single-page app on "/" last; everything unknown lands there.
    return Starlette(routes=[Mount("/", app=PlainTextResponse("spa"))])


def test_routes_and_page_go_before_the_single_page_app(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<html>governance</html>")
    monkeypatch.setenv(hook.UI_DIR_ENV, str(tmp_path))
    main = SimpleNamespace(app=spa_app())

    assert hook.install_governance_hook(main, migrate=lambda: True)

    client = TestClient(main.app)
    assert client.get("/bebbi-bot/governance/").text == "<html>governance</html>"
    assert client.get("/api/v1/bebbi-bot/governance/me").status_code != 200  # ours (needs a login), not the SPA
    assert client.get("/api/v1/bebbi-bot/governance/me").text != "spa"
    assert client.get("/somewhere").text == "spa"


def test_page_html_revalidates_and_hashed_chunks_are_cached_for_good(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<html>governance</html>")
    (tmp_path / "_nuxt").mkdir()
    (tmp_path / "_nuxt" / "entry.abc123.js").write_text("console.log(1)")
    monkeypatch.setenv(hook.UI_DIR_ENV, str(tmp_path))
    main = SimpleNamespace(app=spa_app())
    hook.install_governance_hook(main, migrate=lambda: True)
    client = TestClient(main.app)

    assert client.get("/bebbi-bot/governance/").headers["cache-control"] == "no-cache"
    assert "immutable" in client.get("/bebbi-bot/governance/_nuxt/entry.abc123.js").headers["cache-control"]


def test_the_page_without_trailing_slash_redirects_instead_of_reaching_open_webui(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<html>governance</html>")
    monkeypatch.setenv(hook.UI_DIR_ENV, str(tmp_path))
    main = SimpleNamespace(app=spa_app())
    hook.install_governance_hook(main, migrate=lambda: True)

    r = TestClient(main.app).get("/bebbi-bot/governance", follow_redirects=False)

    assert r.status_code in (302, 307)
    assert r.headers["location"] == "/bebbi-bot/governance/"


def test_the_api_answers_503_until_a_retry_migrates_the_tables(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<html>governance</html>")
    monkeypatch.setenv(hook.UI_DIR_ENV, str(tmp_path))
    main = SimpleNamespace(app=spa_app())
    database_up = []

    def migrate():
        return bool(database_up)

    assert hook.install_governance_hook(main, migrate=migrate)  # installed; the API waits for the tables
    client = TestClient(main.app)
    r = client.get("/api/v1/bebbi-bot/governance/me")
    assert (r.status_code, r.headers["retry-after"]) == (503, "60")

    database_up.append(True)
    assert client.get("/api/v1/bebbi-bot/governance/me").status_code == 503  # retried at most once a minute
    monkeypatch.setattr(hook, "_failed_at", hook._failed_at - hook.RETRY_SECONDS)
    assert client.get("/api/v1/bebbi-bot/governance/me").status_code not in (503, 200)  # migrated; now needs a login


def test_with_the_page_off_a_failed_migration_is_retried_in_the_background():
    attempts = []

    def migrate():
        attempts.append(1)
        return len(attempts) >= 3

    thread = hook.migrate_until_done(migrate, interval=0.01)
    assert thread is not None
    thread.join(timeout=5)

    assert (len(attempts), hook._migrated) == (3, True)
    assert hook.migrate_until_done(lambda: pytest.fail("migrated twice")) is None


def test_without_a_built_page_only_the_api_is_installed(tmp_path, monkeypatch):
    monkeypatch.setenv(hook.UI_DIR_ENV, str(tmp_path))
    main = SimpleNamespace(app=spa_app())

    hook.install_governance_hook(main, migrate=lambda: True)

    assert TestClient(main.app).get("/bebbi-bot/governance/").text == "spa"


def make_oauth(calls):
    class OAuthManager:
        async def update_user_groups(self, request, user, user_data, default_permissions=None, db=None):
            calls.append(("groups", user.id))

    return SimpleNamespace(OAuthManager=OAuthManager)


async def test_login_stores_the_org_unit_then_updates_groups(monkeypatch):
    monkeypatch.setattr(hook, "_migrated", True)
    calls = []
    saved = []

    async def save(user_id, user_org):
        saved.append((user_id, user_org))

    monkeypatch.setattr(hook, "_save_org", save)
    oauth = make_oauth(calls)
    assert hook.install_org_capture(oauth)

    user = SimpleNamespace(id="anna")
    data = {"groups": [], "bebbi_bot_org": {"company": "PD", "department": "StatA"}}
    await oauth.OAuthManager().update_user_groups(
        request=None, user=user, user_data=data, default_permissions={}, db=None
    )

    assert saved == [("anna", {"company": "PD", "department": "StatA"})]
    assert calls == [("groups", "anna")]


async def test_a_failing_org_store_does_not_break_the_login(monkeypatch):
    calls = []

    async def broken(user_id, user_org):
        raise RuntimeError("db down")

    monkeypatch.setattr(hook, "_save_org", broken)
    oauth = make_oauth(calls)
    hook.install_org_capture(oauth)

    await oauth.OAuthManager().update_user_groups(None, SimpleNamespace(id="a"), {"bebbi_bot_org": {"company": "x"}})

    assert calls == [("groups", "a")]


async def test_logins_without_org_data_store_nothing(monkeypatch):
    monkeypatch.setattr(hook, "_save_org", lambda *a: (_ for _ in ()).throw(AssertionError("saved")))
    oauth = make_oauth([])
    hook.install_org_capture(oauth)

    await oauth.OAuthManager().update_user_groups(None, SimpleNamespace(id="a"), {"groups": []})


async def test_without_migrated_tables_the_login_goes_on_without_the_org_unit(monkeypatch):
    calls = []
    saved = []

    async def save(user_id, user_org):
        saved.append(user_id)

    monkeypatch.setattr(hook, "_save_org", save)
    monkeypatch.setattr(hook, "_failed_at", hook.time.monotonic())
    oauth = make_oauth(calls)
    hook.install_org_capture(oauth)

    await oauth.OAuthManager().update_user_groups(None, SimpleNamespace(id="a"), {"bebbi_bot_org": {"company": "x"}})

    assert (saved, calls) == ([], [("groups", "a")])
