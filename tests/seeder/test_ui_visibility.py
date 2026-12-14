"""seed_ui_visibility: ui/visibility.json into Open WebUI 0.12.4's hidden-controls map."""

from kdkp_seeder import seeding as seed

from tests.seeder.conftest import http_error


def _run(seeder_env, want, live=None, post_error=None):
    if want is not None:
        seeder_env.write("ui/visibility.json", want)
    live_cfg = {"ui.visibility": live} if live is not None else {}
    return seeder_env.run(seed.seed_ui_visibility, live=live_cfg, post_error=post_error)


def test_overlays_the_live_map_and_keeps_what_an_admin_hid(seeder_env):
    rc, calls, _ = _run(seeder_env, {"chat.archive": False}, live={"models.pin": False, "chat.archive": True})

    assert rc == 0
    assert calls == [("POST", seed.UI_VISIBILITY_WRITE, {"visibility": {"models.pin": False, "chat.archive": False}})]


def test_unchanged_map_is_a_noop(seeder_env):
    assert _run(seeder_env, {"chat.archive": False}, live={"chat.archive": False})[:2] == (0, [])


def test_never_set_map_counts_as_empty(seeder_env):
    rc, calls, _ = _run(seeder_env, {"chat.archive": False})

    assert rc == 0
    assert calls[0][2] == {"visibility": {"chat.archive": False}}


def test_older_open_webui_is_skipped_without_error(seeder_env):
    rc, _, _ = _run(seeder_env, {"chat.archive": False}, post_error=http_error(404))
    assert rc == 0


def test_other_http_errors_fail_with_the_body(seeder_env):
    rc, _, out = _run(seeder_env, {"chat.archive": False}, post_error=http_error(422, '{"detail":"bad"}'))

    assert rc == 1
    assert '{"detail":"bad"}' in out


def test_non_boolean_values_fail_without_a_request(seeder_env):
    assert _run(seeder_env, {"chat.archive": "no"})[:2] == (1, [])


def test_missing_file_does_nothing(seeder_env):
    assert _run(seeder_env, None)[:2] == (0, [])
