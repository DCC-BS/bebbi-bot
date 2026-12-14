"""Tests for the subagent_hint filter (seeder/content/functions/subagent_hint.py)."""

from tests.tool_loader import load_function

hint = load_function("subagent_hint")

MCP = {"tool_ids": ["server:mcp:grossrat"]}


def body(content="Welche Vorstösse gab es seit 2023?"):
    return {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": content}]}


def test_block_goes_before_the_latest_user_message_with_mcp_tools():
    out = hint.Filter().inlet(body(), __metadata__=MCP)
    assert out["messages"][-1]["content"] == hint.BLOCK + "Welche Vorstösse gab es seit 2023?"
    assert out["messages"][0]["content"] == "s"
    again = hint.Filter().inlet(out, __metadata__=MCP)  # once
    assert again["messages"][-1]["content"].count("### Arbeitsweise") == 1


def test_tools_of_the_model_count_too():
    model = {"info": {"meta": {"toolIds": ["server:mcp:opencaselaw"]}}}
    assert (
        hint.Filter().inlet(body(), __metadata__={}, __model__=model)["messages"][-1]["content"].startswith(hint.BLOCK)
    )


def test_left_alone_without_mcp_in_sub_agents_and_when_off():
    plain = "Welche Vorstösse gab es seit 2023?"
    assert hint.Filter().inlet(body(), __metadata__={"tool_ids": ["files_tool"]})["messages"][-1]["content"] == plain
    assert hint.Filter().inlet(body(), __metadata__={**MCP, "internal": True})["messages"][-1]["content"] == plain
    off = hint.Filter()
    off.valves.enabled = False
    assert off.inlet(body(), __metadata__=MCP)["messages"][-1]["content"] == plain
    last_is_assistant = {"messages": [{"role": "user", "content": plain}, {"role": "assistant", "content": "a"}]}
    assert hint.Filter().inlet(last_is_assistant, __metadata__=MCP) == last_is_assistant


def test_multimodal_message_gets_the_block_in_its_text_part():
    content = [{"type": "image_url", "image_url": {"url": "data:"}}, {"type": "text", "text": "Übersicht bitte"}]
    out = hint.Filter().inlet(body(content), __metadata__=MCP)["messages"][-1]["content"]
    assert out[1]["text"] == hint.BLOCK + "Übersicht bitte"
