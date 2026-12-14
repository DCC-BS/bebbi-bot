"""Tests for the Deep Research delivery endpoint hook.

Open WebUI only exists inside the image, so the two modules the hook imports at call time (``Chats`` and
``get_event_emitter``) are stubbed into sys.modules; the stub keeps chats in a dict and records the emitted events.
"""

import asyncio
import base64
import json
import sys
import types
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Mount, Route
from starlette.testclient import TestClient

import dr_delivery as hook

SECRET = "s3cret-value-0123456789-abcdefghijkl"  # noqa: S105
JOB = "job123"


def marker(state: dict) -> str:
    payload = base64.urlsafe_b64encode(json.dumps(state).encode()).decode()
    return f"Auftrag eingereiht.\n\n[//]: # (research-agent:{payload})"


class FakeOpenWebUI:
    def __init__(self):
        self.chats = {"chat1": SimpleNamespace(user_id="alice")}
        self.messages = {
            ("chat1", "m1"): {
                "role": "assistant",
                "model": "bebbi_deep_research.grossrat",
                "content": marker({"state": "job", "job": JOB}),
            }
        }
        self.events: list[tuple[bool, dict]] = []
        self.upserts: list[tuple[str, str, dict]] = []
        self.published: list[tuple[str, dict]] = []
        self.write_fails = False

    def install(self, monkeypatch):
        fake = self

        class Chats:
            @staticmethod
            async def get_chat_by_id(chat_id):
                return fake.chats.get(chat_id)

            @staticmethod
            async def get_message_by_id_and_message_id(chat_id, message_id):
                return fake.messages.get((chat_id, message_id))

            @staticmethod
            async def upsert_message_to_chat_by_id_and_message_id(chat_id, message_id, update):
                fake.upserts.append((chat_id, message_id, update))
                if fake.write_fails:  # v0.13.5 swallows the error and returns None
                    return None
                fake.messages[(chat_id, message_id)] = {**fake.messages[(chat_id, message_id)], **update}
                return object()

        async def get_event_emitter(info, update_db=True):
            async def emit(event):
                # the real emitter stores `source` events itself when update_db is true
                fake.events.append((update_db, event))
                if update_db and event["type"] == "source":
                    msg = fake.messages[(info["chat_id"], info["message_id"])]
                    msg["sources"] = [*msg.get("sources", []), event["data"]]

            return emit

        class EVENTS:
            MESSAGE_UPDATED = "message.updated"
            MESSAGE_EVENT_RECEIVED = "message.event_received"

        async def publish_event(request, event, **kw):
            fake.published.append((event, kw))

        events = types.ModuleType("open_webui.events")
        events.EVENTS = EVENTS
        events.publish_event = publish_event
        monkeypatch.setitem(sys.modules, "open_webui.events", events)

        for name in ("open_webui", "open_webui.models", "open_webui.socket"):
            monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
        models = types.ModuleType("open_webui.models.chats")
        models.Chats = Chats
        sock = types.ModuleType("open_webui.socket.main")
        sock.get_event_emitter = get_event_emitter
        monkeypatch.setitem(sys.modules, "open_webui.models.chats", models)
        monkeypatch.setitem(sys.modules, "open_webui.socket.main", sock)


@pytest.fixture
def owui(monkeypatch):
    fake = FakeOpenWebUI()
    fake.install(monkeypatch)
    return fake


def payload(**over):
    body = {
        "chat_id": "chat1",
        "message_id": "m1",
        "job_id": JOB,
        "user_id": "alice",
        "content": "# Bericht [1]",
        "sources": [{"source": {"name": "A"}, "document": ["d"], "metadata": [{"source": "u1", "name": "A"}]}],
    }
    return {**body, **over}


def call(body, secret=SECRET, auth=None, request=None):
    return asyncio.run(hook.deliver(secret, auth if auth is not None else f"Bearer {SECRET}", body, request))


def refused(body, **kw) -> int:
    with pytest.raises(hook.Refused) as e:
        call(body, **kw)
    return e.value.status


def test_delivers_sources_then_content_and_emits_live_event(owui):
    assert call(payload()) == {"ok": True, "sources": 1}
    assert [(db, e["type"]) for db, e in owui.events] == [(True, "source"), (False, "chat:message")]
    assert owui.events[1][1]["data"] == {"chat_id": "chat1", "message_id": "m1", "content": "# Bericht [1]"}
    assert owui.upserts == [("chat1", "m1", {"content": "# Bericht [1]"})]
    assert owui.messages[("chat1", "m1")]["sources"] == payload()["sources"]


def test_a_failed_write_is_a_500_so_the_job_service_retries(owui):
    """Chats.upsert_message_to_chat_by_id_and_message_id returns None on a DB error (0.13.5): not delivered."""
    owui.write_fails = True
    assert refused(payload()) == 500
    assert owui.messages[("chat1", "m1")].get("content") != "# Bericht [1]"
    owui.write_fails = False
    assert call(payload()) == {"ok": True, "sources": 0}


def test_sources_already_stored_by_the_pipe_are_not_doubled(owui):
    owui.messages[("chat1", "m1")]["sources"] = [{"source": {"name": "A"}}]
    assert call(payload()) == {"ok": True, "sources": 0}
    assert len(owui.messages[("chat1", "m1")]["sources"]) == 1


def test_retry_after_a_failed_text_write_does_not_double_the_sources(owui):
    real = sys.modules["open_webui.models.chats"].Chats.upsert_message_to_chat_by_id_and_message_id
    calls = []

    async def flaky(chat_id, message_id, update):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("db down")
        return await real(chat_id, message_id, update)

    sys.modules["open_webui.models.chats"].Chats.upsert_message_to_chat_by_id_and_message_id = flaky
    with pytest.raises(RuntimeError):
        call(payload())
    assert call(payload()) == {"ok": True, "sources": 0}  # the first attempt stored the sources already
    assert len(owui.messages[("chat1", "m1")]["sources"]) == 1
    assert owui.messages[("chat1", "m1")]["content"] == "# Bericht [1]"


def test_wrong_or_missing_secret_is_refused_before_anything_is_read(owui):
    assert refused(payload(), auth="Bearer wrong") == 401
    assert refused(payload(), auth="") == 401
    assert refused(payload(), secret="", auth="Bearer ") == 401  # unset secret never matches an empty token
    assert owui.events == [] and owui.upserts == []


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"chat_id": "nope"}, 404),
        ({"user_id": "mallory"}, 403),  # chat of another user
        ({"message_id": "nope"}, 404),
        ({"job_id": "other-job"}, 403),  # message queued for another job
    ],
)
def test_scope_refusals(owui, change, status):
    assert refused(payload(**change)) == status
    assert owui.events == [] and owui.upserts == []


def test_refuses_messages_the_pipe_did_not_queue(owui):
    m = owui.messages[("chat1", "m1")]
    m["model"] = "gpt-4o"  # an ordinary model
    assert refused(payload()) == 403
    m["model"] = "bebbi_deep_research.grossrat"
    m["role"] = "user"
    assert refused(payload()) == 403
    m["role"] = "assistant"
    m["content"] = "plain text without marker"
    assert refused(payload()) == 403
    m["content"] = marker({"state": "plan", "job": JOB})  # marker of another state
    assert refused(payload()) == 403
    m["content"] = "[//]: # (research-agent:!!!)"
    assert refused(payload()) == 403
    m["user_id"] = "bob"  # message of someone else in the chat
    m["content"] = marker({"state": "job", "job": JOB})
    assert refused(payload()) == 403
    assert owui.events == [] and owui.upserts == []


def test_model_prefix_is_configurable(owui, monkeypatch):
    owui.messages[("chat1", "m1")]["model"] = "dr-wrapper.x"
    assert refused(payload()) == 403
    monkeypatch.setenv(hook.MODEL_PREFIX_ENV, "dr-wrapper.")
    assert call(payload())["ok"]


def test_same_report_again_is_accepted_other_text_is_not(owui):
    call(payload())
    n = len(owui.events)
    assert call(payload()) == {"ok": True, "already": True}
    assert len(owui.events) == n  # no second write
    assert refused(payload(content="something else")) == 403  # a delivered message is closed


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {},
        payload(content=""),
        payload(sources="x"),
        payload(sources=["x"]),
        payload(job_id=5),
        payload(sources=[{"type": "source", "source": {"name": "A"}}]),  # not persisted by the emitter
    ],
)
def test_bad_bodies(owui, body):
    assert refused(body) == 400


def test_limits(owui, monkeypatch):
    monkeypatch.setattr(hook, "MAX_CONTENT", 10)
    assert refused(payload(content="x" * 11)) == 413


# ------------------------------------------------------------------ installation and the route
def make_app():
    spa = Starlette(routes=[Route("/{path:path}", lambda r: PlainTextResponse("spa"), methods=["GET", "POST"])])
    return types.SimpleNamespace(app=Starlette(routes=[Mount("/", app=spa)]))


def test_not_installed_without_secret(monkeypatch):
    monkeypatch.delenv(hook.SECRET_ENV, raising=False)
    main = make_app()
    assert hook.install_dr_delivery_hook(main) is False
    assert TestClient(main.app).post(hook.ROUTE, json={}).text == "spa"  # no route: the catch-all answers


def test_route_goes_before_the_spa_mount_and_answers(monkeypatch, owui):
    monkeypatch.setenv(hook.SECRET_ENV, SECRET)
    main = make_app()
    assert hook.install_dr_delivery_hook(main) is True
    c = TestClient(main.app)
    assert c.post(hook.ROUTE, json=payload()).status_code == 401
    assert c.post(hook.ROUTE, json=payload(), headers={"Authorization": "Bearer nope"}).status_code == 401
    r = c.post(hook.ROUTE, content="not json", headers={"Authorization": f"Bearer {SECRET}"})
    assert r.status_code == 400
    r = c.post(hook.ROUTE, json=payload(user_id="mallory"), headers={"Authorization": f"Bearer {SECRET}"})
    assert (r.status_code, r.json()) == (403, {"detail": "chat belongs to another user"})
    r = c.post(hook.ROUTE, json=payload(), headers={"Authorization": f"Bearer {SECRET}"})
    assert (r.status_code, r.json()) == (200, {"ok": True, "sources": 1})
    assert c.get(hook.ROUTE).text == "spa"  # other methods and paths still reach the app


def test_unexpected_error_is_a_500_without_details(monkeypatch, owui):
    monkeypatch.setenv(hook.SECRET_ENV, SECRET)
    main = make_app()
    hook.install_dr_delivery_hook(main)

    async def boom(*a, **k):
        raise RuntimeError("db password=hunter2")

    sys.modules["open_webui.models.chats"].Chats.get_chat_by_id = boom
    r = TestClient(main.app).post(hook.ROUTE, json=payload(), headers={"Authorization": f"Bearer {SECRET}"})
    assert (r.status_code, r.json()) == (500, {"detail": "delivery failed"})


# ------------------------------------------------------------------ hardening
AUTH = {"Authorization": f"Bearer {SECRET}"}


def installed(monkeypatch, secret=SECRET):
    monkeypatch.setenv(hook.SECRET_ENV, secret)
    main = make_app()
    assert hook.install_dr_delivery_hook(main) is True
    return TestClient(main.app)


def test_bad_secret_is_refused_without_reading_the_body(monkeypatch, owui):
    c = installed(monkeypatch)
    read = []
    real = hook._read_body

    async def spy(request, limit=None):
        read.append(1)
        return await real(request, limit)

    monkeypatch.setattr(hook, "_read_body", spy)

    def body():
        read.append("iterated")  # a generator that records whether anyone pulled the body
        yield b"{}"

    for headers in (
        {},
        {"Authorization": "Bearer wrong"},
        {"Authorization": SECRET},
        {"Authorization": f"bearer {SECRET}"},
    ):
        r = c.post(hook.ROUTE, content=body(), headers=headers)
        assert r.status_code == 401
    assert read == []  # neither _read_body nor the stream was touched


def test_bare_secret_and_padded_header_are_not_accepted(owui):
    assert refused(payload(), auth=SECRET) == 401
    assert refused(payload(), auth=f"Bearer  {SECRET}") == 401
    assert refused(payload(), auth=f"Bearer {SECRET} ") == 401
    assert call(payload(), auth=f"Bearer {SECRET}")["ok"]


def test_oversized_declared_body_is_413(monkeypatch, owui):
    c = installed(monkeypatch)
    r = c.post(hook.ROUTE, content=b"{}", headers={**AUTH, "Content-Length": str(hook.MAX_BODY + 1)})
    assert r.status_code == 413


def test_oversized_undeclared_body_is_413(monkeypatch, owui):
    c = installed(monkeypatch)
    monkeypatch.setattr(hook, "MAX_BODY", 1000)

    def chunks():  # chunked upload: no Content-Length
        for _ in range(20):
            yield b"x" * 100

    r = c.post(hook.ROUTE, content=chunks(), headers=AUTH)
    assert r.status_code == 413


def test_lying_content_length_cannot_bypass_the_stream_cap(owui, monkeypatch):
    monkeypatch.setattr(hook, "MAX_BODY", 1000)

    class Req:
        headers = types.MappingProxyType({"content-length": "5"})

        async def stream(self):
            for _ in range(20):
                yield b"x" * 100

    with pytest.raises(hook.Refused) as e:
        asyncio.run(hook._read_body(Req()))
    assert e.value.status == 413


@pytest.mark.parametrize("secret", ["short", " " + SECRET, SECRET + "\n", "x" * 31])
def test_weak_or_padded_secret_does_not_install(monkeypatch, caplog, secret):
    monkeypatch.setenv(hook.SECRET_ENV, secret)
    main = make_app()
    with caplog.at_level("ERROR", logger="dr_delivery"):
        assert hook.install_dr_delivery_hook(main) is False
    assert any(r.levelname == "ERROR" for r in caplog.records)
    assert secret.strip() not in caplog.text or secret.strip() == ""
    assert TestClient(main.app).post(hook.ROUTE, json={}).status_code != 401  # route absent


def test_failed_auth_is_logged_without_the_value_and_rate_limited(monkeypatch, owui, caplog):
    monkeypatch.setattr(hook, "_failed_auth", {"count": 0, "last_log": None})
    monkeypatch.setattr(hook.time, "monotonic", lambda: 1.0)  # freshly booted host: uptime < 60 s
    c = installed(monkeypatch)
    with caplog.at_level("WARNING", logger="dr_delivery"):
        for _ in range(5):
            c.post(hook.ROUTE, json={}, headers={"Authorization": "Bearer presented-value-xyz"})
    assert len([r for r in caplog.records if "failed authentication" in r.message]) == 1  # one line per minute
    assert "presented-value-xyz" not in caplog.text and SECRET not in caplog.text
    assert hook._failed_auth["count"] == 4


def test_non_string_stored_content_is_refused_not_a_500(owui):
    for bad in (None, 5, ["x"], {"a": 1}):
        owui.messages[("chat1", "m1")]["content"] = bad
        assert refused(payload()) == 403


def test_message_events_are_published_like_the_upstream_endpoints(owui):
    call(payload(), request=object())
    names = [e for e, _ in owui.published]
    assert names == ["message.updated", "message.event_received"]
    kw = owui.published[0][1]
    assert kw["subject_id"] == "m1" and kw["data"]["chat_id"] == "chat1" and "actor" not in kw
    assert owui.published[1][1]["data"]["event_type"] == "source"


def test_publishing_is_best_effort(owui, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("sink down")

    sys.modules["open_webui.events"].publish_event = boom
    assert call(payload(), request=object())["ok"]  # the delivery still succeeded


PREVIOUS = "old-s3cret-value-0123456789-abcdefghijkl"


def test_the_previous_secret_is_accepted_during_a_rotation(monkeypatch, owui):
    monkeypatch.setenv(hook.PREVIOUS_SECRET_ENV, PREVIOUS)
    c = installed(monkeypatch)
    assert c.post(hook.ROUTE, json=payload(), headers={"Authorization": f"Bearer {PREVIOUS}"}).status_code == 200
    assert c.post(hook.ROUTE, json=payload(), headers={"Authorization": "Bearer other"}).status_code == 401
    assert c.post(hook.ROUTE, json=payload(), headers={"Authorization": f"Bearer {PREVIOUS[:-1]}"}).status_code == 401


def test_without_the_previous_secret_only_the_current_one_works(monkeypatch, owui):
    monkeypatch.delenv(hook.PREVIOUS_SECRET_ENV, raising=False)
    c = installed(monkeypatch)
    assert c.post(hook.ROUTE, json=payload(), headers={"Authorization": f"Bearer {PREVIOUS}"}).status_code == 401
    assert c.post(hook.ROUTE, json=payload(), headers=AUTH).status_code == 200


def test_a_weak_previous_secret_is_ignored_and_logged(monkeypatch, owui, caplog):
    monkeypatch.setenv(hook.PREVIOUS_SECRET_ENV, "short")
    with caplog.at_level("ERROR", logger="dr_delivery"):
        c = installed(monkeypatch)
    assert any(hook.PREVIOUS_SECRET_ENV in r.getMessage() for r in caplog.records if r.levelname == "ERROR")
    assert "short" not in caplog.text
    assert c.post(hook.ROUTE, json=payload(), headers={"Authorization": "Bearer short"}).status_code == 401
    assert c.post(hook.ROUTE, json=payload(), headers=AUTH).status_code == 200


def test_with_hidden_tool_results_the_report_replaces_the_text_item_of_output(owui):
    """Open WebUI 0.13.1+: memory, skills or attached knowledge put hidden tool results into the queued message's
    `output`, and the UI renders `output` instead of `content`: the report must land there too."""
    hidden = [
        {"type": "function_call", "id": "fc1", "call_id": "c1", "name": "list_attached_knowledge", "arguments": "{}"},
        {"type": "function_call_output", "id": "fo1", "call_id": "c1", "output": "<attached_knowledge/>"},
        {"type": "message", "id": "msg_old", "role": "assistant", "content": [{"type": "output_text", "text": "Q"}]},
    ]
    owui.messages[("chat1", "m1")]["output"] = hidden
    assert call(payload())["ok"]
    ((_chat, _msg, fields),) = owui.upserts
    assert fields["content"] == "# Bericht [1]"
    assert fields["output"][:2] == hidden[:2]  # the hidden items stay
    assert fields["output"][2]["content"] == [{"type": "output_text", "text": "# Bericht [1]"}]
    assert len(fields["output"]) == 3
    live = [e for db, e in owui.events if not db]
    assert [e["type"] for e in live] == ["chat:message", "chat:completion"]
    assert live[1]["data"] == {"output": fields["output"]}


def test_mail_is_scheduled_after_the_first_write_only(owui, monkeypatch):
    import dr_mail

    scheduled = []
    monkeypatch.setattr(dr_mail, "schedule", lambda *a: scheduled.append(a))
    call(payload())
    assert call(payload()) == {"ok": True, "already": True}  # a retry of the job service
    assert scheduled == [("alice", "chat1", JOB)]


def test_a_failing_mail_does_not_fail_the_delivery(owui, monkeypatch):
    import dr_mail

    def boom(*a):
        raise RuntimeError("no loop")

    monkeypatch.setattr(dr_mail, "schedule", boom)
    assert call(payload()) == {"ok": True, "sources": 1}
