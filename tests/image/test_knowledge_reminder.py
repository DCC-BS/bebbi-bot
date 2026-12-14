"""Tests for the knowledge reminder hook (knowledge_reminder.py): 0.13.4 sends a manifest only when the last one in the
history differs; the hook makes the attached-knowledge list differ every turn again."""

import types

import pytest

import knowledge_reminder as hook

KNOWLEDGE = "<attached_knowledge>\n<knowledge id='k1'/>\n</attached_knowledge>"
SKILLS = "<available_skills>\n<skill id='s1'/>\n</available_skills>"


# utils/misc.py of v0.13.4 (get_tool_results, get_last_tool_result), reduced to what the messages here carry.
def get_tool_results(messages, name):
    call_ids = {
        c.get("id")
        for m in messages
        for c in m.get("tool_calls") or []
        if (c.get("function") or {}).get("name") == name
    }
    return [m.get("content") or "" for m in messages if m.get("role") == "tool" and m.get("tool_call_id") in call_ids]


def get_last_tool_result(messages, name):
    results = get_tool_results(messages, name)
    return results[-1] if results else None


def hidden(name, result):
    return [
        {"role": "assistant", "tool_calls": [{"id": name, "function": {"name": name}}]},
        {"role": "tool", "tool_call_id": name, "content": result},
    ]


def fake_middleware():
    module = types.ModuleType("open_webui.utils.middleware")
    module.get_last_tool_result = get_last_tool_result  # ty: ignore[unresolved-attribute]

    # The loop of process_chat_payload at v0.13.4 (utils/middleware.py, after compaction), verbatim: it looks the
    # name up in this module's globals, as the real one does.
    src = """
def process_chat_payload(form_data, manifests):
    initial_output = []
    for name, manifest in manifests.items():
        if get_last_tool_result(form_data['messages'], name) != manifest:
            initial_output.extend(hidden_tool_result(name, manifest))
    return initial_output
"""
    module.hidden_tool_result = lambda name, result: [{"name": name}]  # ty: ignore[unresolved-attribute]
    return module, src


def load(module, src):
    import linecache

    filename = "<fake_process_chat_payload>"
    linecache.cache[filename] = (len(src), None, src.splitlines(True), filename)
    exec(compile(src, filename, "exec"), module.__dict__)  # noqa: S102


def test_with_the_hook_every_turn_gets_the_knowledge_manifest_again():
    module, src = fake_middleware()
    load(module, src)
    hook.install_knowledge_reminder_hook(module)
    history = hidden("list_attached_knowledge", KNOWLEDGE)
    out = module.process_chat_payload({"messages": history}, {"list_attached_knowledge": KNOWLEDGE})
    assert [item["name"] for item in out] == ["list_attached_knowledge"]
    assert module.process_chat_payload({"messages": []}, {"list_attached_knowledge": KNOWLEDGE})  # first turn as before


def test_the_skills_list_keeps_the_send_on_change_behaviour():
    module, src = fake_middleware()
    load(module, src)
    hook.install_knowledge_reminder_hook(module)
    history = hidden("list_available_skills", SKILLS) + hidden("list_attached_knowledge", KNOWLEDGE)
    out = module.process_chat_payload(
        {"messages": history}, {"list_available_skills": SKILLS, "list_attached_knowledge": KNOWLEDGE}
    )
    assert [item["name"] for item in out] == ["list_attached_knowledge"]  # skills unchanged: not sent again


def test_other_names_and_keyword_calls_go_to_upstream():
    module, src = fake_middleware()
    load(module, src)
    hook.install_knowledge_reminder_hook(module)
    history = hidden("recall_memories", "m")
    assert module.get_last_tool_result(history, "recall_memories") == "m"
    assert module.get_last_tool_result(messages=history, name="list_attached_knowledge") is None


def test_install_raises_when_the_function_is_gone():
    module, src = fake_middleware()
    load(module, src)
    del module.get_last_tool_result
    with pytest.raises(RuntimeError, match="get_last_tool_result"):
        hook.install_knowledge_reminder_hook(module)


def test_install_raises_when_process_chat_payload_no_longer_compares_manifests():
    module, _ = fake_middleware()
    load(module, "def process_chat_payload(form_data, manifests):\n    return []\n")
    with pytest.raises(RuntimeError, match="no longer compares"):
        hook.install_knowledge_reminder_hook(module)
