"""Tests for the image_limit filter (seeder/content/functions/image_limit.py)."""

import asyncio
import gc
import time

import pytest

from tests.tool_loader import load_function

image_limit = load_function("image_limit")


def img(n):
    return {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{n}"}}


def user(text, *images):
    return {"role": "user", "content": [{"type": "text", "text": text}, *images]}


def run(flt, body, metadata=None):
    events = []

    async def emit(event):
        events.append(event)

    out = asyncio.run(flt.request(body, __event_emitter__=emit, __metadata__=metadata or {"message_id": "m1"}))
    return out, events


def urls(messages):
    return [
        p["image_url"]["url"][-1]
        for m in messages
        if isinstance(m.get("content"), list)
        for p in m["content"]
        if p.get("type") == "image_url"
    ]


def test_under_the_limit_nothing_changes():
    body = {"messages": [user("a", img(1), img(2)), {"role": "assistant", "content": "x"}, user("b", img(3))]}
    before = repr(body)
    out, events = run(image_limit.Filter(), body)
    assert repr(out) == before
    assert events == []


def test_oldest_images_become_a_note_newest_four_stay():
    body = {
        "messages": [
            {"role": "system", "content": "s"},
            user("erste", img(1), img(2), img(3)),
            {"role": "assistant", "content": "a"},
            user("zweite", img(4), img(5)),
            {"role": "assistant", "content": "b"},
            user("dritte", img(6)),
        ]
    }
    out, events = run(image_limit.Filter(), body)
    assert urls(out["messages"]) == ["3", "4", "5", "6"]
    first = out["messages"][1]["content"]
    assert first[0] == {"type": "text", "text": "erste"}
    assert first[1]["type"] == "text" and "nicht mitgesendet" in first[1]["text"]
    assert first[2]["type"] == "text"
    status, toast = events
    assert status["type"] == "status" and status["data"]["done"] is True
    assert status["data"]["description"].startswith("2 ältere Bilder")
    assert toast["type"] == "notification" and "wurden" in toast["data"]["content"]


def test_one_dropped_image_is_singular():
    body = {"messages": [user("a", img(1)), {"role": "assistant", "content": "x"}, user("b", *map(img, range(2, 6)))]}
    _, events = run(image_limit.Filter(), body)
    assert events[0]["data"]["description"].startswith("1 älteres Bild ")
    assert "1 älteres Bild aus dem Verlauf wurde" in events[1]["data"]["content"]


def test_tool_images_count_and_become_input_text():
    tool_msg = {
        "role": "tool",
        "tool_call_id": "c1",
        "content": [
            {"type": "input_text", "text": "Screenshot"},
            {"type": "input_image", "image_url": "data:x"},
        ],
    }
    body = {
        "messages": [
            user("a", *map(img, range(1, 5))),
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c1"}]},
            tool_msg,
        ]
    }
    out, _ = run(image_limit.Filter(), body)
    assert urls(out["messages"]) == ["2", "3", "4"]
    assert out["messages"][2]["content"][1]["type"] == "input_image"


def test_too_many_images_in_the_new_message_is_refused_in_german():
    body = {"messages": [user("sechs Bilder", *map(img, range(6)))]}
    with pytest.raises(image_limit.TooManyImagesError, match=r"enthält 6 Bilder.*höchstens 4"):
        run(image_limit.Filter(), body)


def test_flattened_tool_images_are_trimmed_not_refused():
    tool_images = user(image_limit.TOOL_IMAGES_TEXT + " Please analyze them.", *map(img, range(6)))
    body = {"messages": [user("frage"), {"role": "assistant", "content": ""}, tool_images]}
    out, events = run(image_limit.Filter(), body)
    assert urls(out["messages"]) == ["2", "3", "4", "5"]
    assert events


def test_sub_agents_are_trimmed_silently_and_never_refused():
    body = {"messages": [user("a", *map(img, range(6)))]}
    out, events = run(image_limit.Filter(), body, {"internal": True, "message_id": "m1"})
    assert len(urls(out["messages"])) == 4
    assert events == []


def test_tool_loop_tells_the_user_once_per_answer():
    flt = image_limit.Filter()

    def body():
        return {
            "messages": [
                user("a", *map(img, range(3))),
                {"role": "assistant", "content": ""},
                user("b", img(9), img(8)),
            ]
        }

    _, first = run(flt, body())
    _, second = run(flt, body())
    _, other_answer = run(flt, body(), {"message_id": "m2"})
    assert len(first) == 2 and second == [] and len(other_answer) == 2


def test_seen_answers_are_bounded():
    flt = image_limit.Filter()
    for i in range(image_limit.SEEN_MAX + 50):
        flt._first_time(f"m{i}", 1)
    assert len(flt._seen) == image_limit.SEEN_MAX


def test_string_content_and_odd_input_are_left_alone():
    body = {"messages": [{"role": "user", "content": "nur Text"}, "kaputt", {"role": "user", "content": None}]}
    out, events = run(image_limit.Filter(), body)
    assert out["messages"][0]["content"] == "nur Text" and events == []
    assert run(image_limit.Filter(), {"model": "x"})[0] == {"model": "x"}


def test_limit_valve():
    flt = image_limit.Filter()
    flt.valves.max_images = 2
    body = {"messages": [user("a", img(1), img(2)), {"role": "assistant", "content": ""}, user("b", img(3))]}
    out, _ = run(flt, body)
    assert urls(out["messages"]) == ["2", "3"]


@pytest.mark.slow
def test_linear_in_the_number_of_images():
    """10x the images: linear runs about 12x longer, quadratic about 100x. The bound sits between the two, so
    noise on a shared CI runner (garbage collection, a busy neighbour) does not fail a linear filter."""

    def timed(n):
        body = {"messages": [user(f"m{i}", img(i)) for i in range(n)]}
        gc.collect()
        gc.disable()
        try:
            start = time.perf_counter()
            run(image_limit.Filter(), body)
            return time.perf_counter() - start
        finally:
            gc.enable()

    timed(1000)
    small, large = min(timed(2000) for _ in range(5)), min(timed(20000) for _ in range(5))
    assert large / small < 40
