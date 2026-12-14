"""Tests for the citation_cleanup filter (seeder/content/functions/citation_cleanup.py). Cases from the e2e sweeps."""

from tests.tool_loader import load_function

cleanup = load_function("citation_cleanup")


def src(*urls: str) -> list[dict]:
    return [{"source": {"id": u, "name": u}, "document": ["d"], "metadata": [{"source": u}]} for u in urls]


def run(content: str, sources: list | None) -> str:
    body = {
        "messages": [
            {"role": "user", "content": "Frage"},
            {"role": "assistant", "content": content, "sources": sources},
        ]
    }
    return cleanup.Filter().outlet(body)["messages"][-1]["content"]


def test_numbering_follows_the_frontend():
    # Two documents of one file count once (same metadata.source); a source with two documents of different
    # metadata.source counts twice.
    same_file = {"source": {"id": "f"}, "document": ["a", "b"], "metadata": [{"source": "f.pdf"}, {"source": "f.pdf"}]}
    two = {"source": {"id": "x"}, "document": ["a", "b"], "metadata": [{"source": "u1"}, {"source": "u2"}]}
    assert len(cleanup.numbered([same_file, two, *src("u1")])) == 3
    assert len(cleanup.numbered(None)) == 0
    assert len(cleanup.numbered([{"source": {"id": "only-id"}, "document": ["a"], "metadata": [{}]}])) == 1


def test_markers_without_source_are_removed():
    sources = src("https://a", "https://b", "https://c")
    assert (
        run("Seit 2018 gab es 276 Vorstösse zur Fernwärme [276].", sources)
        == "Seit 2018 gab es 276 Vorstösse zur Fernwärme."
    )
    assert run("Gellert-Schulhaus: Entsiegelung [410807].", sources) == "Gellert-Schulhaus: Entsiegelung."
    assert run("Siehe 23.5544 [2] und 23.5547 [35].", sources) == "Siehe 23.5544 [2] und 23.5547."
    assert run("Mehrere Entscheide [1, 42, 3].", sources) == "Mehrere Entscheide [1, 3]."
    assert run("Erst [1][7] dann.", sources) == "Erst [1] dann."


def test_answer_without_sources_loses_every_marker():
    text = "*   **1990er Jahre:** wenige Vorstösse [1].\n*   **Ab 2007:** über 50 pro Jahr [1]."
    assert run(text, []) == "*   **1990er Jahre:** wenige Vorstösse.\n*   **Ab 2007:** über 50 pro Jahr."
    assert run(text, None) == run(text, [])


def test_valid_markers_links_and_code_stay():
    sources = src("https://a", "https://b")
    text = (
        "Art. 271 OR [1], [Download](https://x) [2]; Link [3](https://data.bs.ch) und `a[9]` sowie ``b[8]``\n"
        "```\nx = y[5]\n```\n~~~\nz = w[7]\n~~~\n````\n```\nq[6]\n```\n````"
    )
    assert run(text, sources) == text


def test_only_the_last_assistant_message_and_switch_off():
    body = {
        "messages": [
            {"role": "assistant", "content": "alt [9]", "sources": []},
            {"role": "user", "content": "[9]"},
            {"role": "assistant", "content": "neu [9]", "sources": []},
        ]
    }
    out = cleanup.Filter().outlet(body)["messages"]
    assert [m["content"] for m in out] == ["alt [9]", "[9]", "neu"]
    off = cleanup.Filter()
    off.valves.enabled = False
    assert off.outlet({"messages": [{"role": "assistant", "content": "x [9]"}]})["messages"][0]["content"] == "x [9]"


def named(*labels: str) -> list[dict]:
    return [
        {"source": {"id": label, "name": label}, "document": ["d"], "metadata": [{"source": f"k{i}", "name": label}]}
        for i, label in enumerate(labels)
    ]


def test_bracketed_labels_become_numbers():
    # The rag_citations hook hands a sub-agent's markers to the parent as [<label>]; models also cite files by name.
    sources = named("SG_162.200.md · § 24–25", "SG_165.100.md · § 2", "SG_162.100.md · § 37")
    assert run("Taggeld 730 Tage [SG_165.100.md · § 2].", sources) == "Taggeld 730 Tage [2]."
    assert run("Beides [SG_165.100.md · § 2; SG_162.100.md · § 37].", sources) == "Beides [2, 3]."
    assert run("Nachtarbeit [sg_162.200.md].", sources) == "Nachtarbeit [1]."  # the file part, any case
    assert run("Siehe [Anhang] und [SG_999.md].", sources) == "Siehe [Anhang] und [SG_999.md]."
    assert run("[SG_165.100.md · § 2](https://x)", sources) == "[SG_165.100.md · § 2](https://x)"
    assert run("`[SG_165.100.md · § 2]`", sources) == "`[SG_165.100.md · § 2]`"


def numbered_src(*pairs: tuple[str, int]) -> list[dict]:
    """Sources with the numbers Open WebUI 0.13.5 saved (`citation_ids`): one numbering over all turns of a chat."""
    return [
        {"source": {"id": u, "name": u}, "document": ["d"], "metadata": [{"source": u}], "citation_ids": [n]}
        for u, n in pairs
    ]


def test_second_turn_keeps_the_chat_numbers():
    # Turn 1 used 1 and 2; turn 2 has two sources of its own, numbered 3 and 4. Counting them (2) removed [3] and [4].
    sources = numbered_src(("https://c", 3), ("https://d", 4))
    assert run("Neu [3], [4] und [3, 4].", sources) == "Neu [3], [4] und [3, 4]."
    # [1] and [2] belong to turn 1: their sources are not on this message, so there is no badge for them
    assert run("Alt [1], neu [3].", sources) == "Alt, neu [3]."


def test_numbers_with_gaps_are_the_valid_ones():
    sources = numbered_src(("https://a", 2), ("https://b", 5))
    assert run("a [2] b [5] c [3] d [6]", sources) == "a [2] b [5] c d"


def test_labels_resolve_to_the_saved_numbers():
    sources = [
        {
            "source": {"id": "x", "name": "x"},
            "document": ["d"],
            "metadata": [{"source": "k", "name": "SG_165.100.md · § 2"}],
            "citation_ids": [4],
        }
    ]
    assert run("Taggeld [SG_165.100.md · § 2].", sources) == "Taggeld [4]."
