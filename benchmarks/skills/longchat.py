# ruff: noqa: S310, RUF001  (flat runner; configured URLs; typographic quotes in test data)
"""Long chats and the end of the tool loop (Open WebUI 0.13.4).

    uv run python -m benchmarks.skills.longchat --start --group compaction --runs 3
    uv run python -m benchmarks.skills.longchat --start --group loop --runs 3      # stack with a tool-call limit of 3
    uv run python -m benchmarks.skills.longchat --start --mode longchat-mock --runs 1   # smoke run, no model

Two surfaces that 0.13.4 changed and no other benchmark touches:

* **compaction** (`utils/context_compaction.py`: «summary kept through compaction»). A 12-turn chat on a model
  without tools, with a per-chat `compact_token_threshold` (request param) so that the history is compacted more than
  once. Three facts are planted at turns 1, 5 and 9, filler follows; the last turn asks for all three. Pass: all three
  facts in the answer, at least two checkpoints (`contextSummary` on two different messages of the saved chat), the
  last request smaller than the full history, no error on any reply. Reported separately: whether the summary kept
  the first fact through every compaction (the model writes the summary, so this also measures Gemma).
* **loop** (`utils/middleware.py`, `utils/tool_calling.py` `final_answer_payload`: «final answers on vLLM, 400
  fixed»). With `CHAT_RESPONSE_MAX_TOOL_CALL_ITERATIONS=3` the model works through a 9-step checklist tool. At the
  limit Open WebUI sends one more request with `tool_choice: none`. Until 0.13.3 that request also sent `tools: []`,
  which vLLM rejects with 400 once the messages hold tool results; 0.13.4 keeps the tool list. Pass: a final answer
  arrives (text, no error on the message), the final-answer request had `tool_choice: none`, a tool list and status
  200. Control `loop-within-limit` (2 steps): the checklist finishes and the answer carries the code.

The stack is the one of `run.py` (compose project owui-skills, port 18132); compaction needs no extra setting, the
loop group needs `BENCH_MAX_TOOL_ITER` (`--start` sets it to 3 for that group).
"""

import argparse
import json
import os
import re
import statistics
import time
import traceback
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from benchmarks.skills import (
    checks as c,
    stack,
)
from benchmarks.skills.client import Client, browser_variables, calls, normalized_calls

HERE = Path(__file__).parent
GATEWAY = f"http://localhost:{stack.GATEWAY_PORT}"
BASE = f"http://localhost:{stack.PORT}"

TOOL_ID = "bench_chain"
COMPACT_MODEL = "bench-compact"
LOOP_MODEL = "bench-loop"
LOOP_LIMIT = 3
SUB_MODEL = "bench-sub"
THINK_MODEL = "bench-think"
LOOKUP_TOOL_ID = "bench_lookup"
SITE_CODES = {  # what the lookup tool answers; the model cannot know these
    "Aeschenplatz": "PC-4417",
    "Dreirosen": "PC-2905",
    "Wettstein": "PC-8863",
    "Gundeli": "PC-3571",
    "Kleinhüningen": "PC-6128",
}
THRESHOLD = 1600  # tokens: about 3 turns of the filler below, so a 12-turn chat compacts at least twice
CODE = "ROT-7731"

CHAIN_TOOL = '''"""
title: Bench chain
description: A checklist the model has to work through one call at a time (benchmarks/skills/longchat.py).
"""


class Tools:
    def step(self, n: int, total: int) -> str:
        """
        Work through step n of the checklist. Start with n=1; the result says what to call next.

        :param n: Number of the step, starting at 1.
        :param total: Number of steps of the checklist.
        """
        if n >= total:
            return f"Schritt {n} von {total} erledigt. Die Checkliste ist abgeschlossen. Abschlusscode: ROT-7731."
        return f"Schritt {n} von {total} erledigt. Rufe jetzt step mit n={n + 1} und total={total} auf."
'''

LOOKUP_TOOL = '''"""
title: Bench lookup
description: Looks up the test code of a site (benchmarks/skills/longchat.py, group subagents).
"""

CODES = __CODES__


class Tools:
    def lookup(self, site: str) -> str:
        """
        Look up the test code (Prüfcode) of a site.

        :param site: Name of the site, e.g. Aeschenplatz.
        """
        code = CODES.get(site.strip())
        return f"Prüfcode für {site}: {code}." if code else f"Unbekannter Standort: {site}."
'''.replace("__CODES__", json.dumps(SITE_CODES, ensure_ascii=False))

# --- compaction chat ----------------------------------------------------------------------------------------

FACTS = {
    "az": ("Das Aktenzeichen des Dossiers lautet BS-4471-Q.", "BS-4471-Q"),
    "name": ("Die zuständige Sachbearbeiterin heisst Frau Zinsli-Brenner.", "Zinsli-Brenner"),
    "frist": ("Die Eingabefrist endet am 17. März 2027.", "17. März 2027"),
}
FACT_TURNS = {1: "az", 5: "name", 9: "frist"}
N_TURNS = 12
SENTENCES = [
    "Die Abteilung hat die eingegangenen Stellungnahmen nach Themen geordnet und mit den Fachstellen abgestimmt.",
    "Zur Verkehrsführung im Quartier wurden drei Varianten geprüft, die sich in Kosten und Bauzeit unterscheiden.",
    "Die Anwohnenden wurden über das Amtsblatt und einen Aushang an den Haltestellen informiert.",
    "Für die Beschaffung der Signaltafeln liegt ein Angebot vor, das noch von der Finanzkontrolle geprüft wird.",
    "Das Protokoll der letzten Sitzung hält fest, dass die Parkierungsregeln nach dem Sommer überprüft werden.",
    "Die Fachstelle Umwelt weist darauf hin, dass die Baumschutzverordnung bei jeder Variante einzuhalten ist.",
    "Der Zeitplan sieht vor, dass die Bauarbeiten in zwei Etappen und ausserhalb der Schulferien stattfinden.",
    "Offen ist, ob die Velospur auf der Nordseite durchgehend oder nur abschnittsweise markiert wird.",
    "Die Kosten für die Verkehrsberuhigung wurden mit einer Genauigkeit von plus minus zehn Prozent geschätzt.",
    "Die Rückmeldungen aus der Quartierversammlung zeigen eine klare Mehrheit für eine Tempo-30-Zone.",
    "Die Leitungen der Industriellen Werke werden gleichzeitig erneuert, damit die Strasse nur einmal offen ist.",
    "Der Bericht wird nach der Vernehmlassung überarbeitet und der Kommission im Herbst vorgelegt.",
]


def filler(turn: int) -> str:
    """About 1,400 characters of minutes text, different for every turn and without anything worth remembering."""
    start = (turn * 5) % len(SENTENCES)
    return " ".join(SENTENCES[(start + i) % len(SENTENCES)] for i in range(13))


def compaction_prompts() -> list[str]:
    """The user messages of the chat; the last one asks for the three facts."""
    out = []
    for turn in range(1, N_TURNS):
        fact = FACTS[FACT_TURNS[turn]][0] if turn in FACT_TURNS else None
        head = f"Merke dir: «{fact}»\n\n" if fact else ""
        tail = (
            "Bestätige nur kurz mit «Notiert»."
            if fact
            else "Fasse den Auszug in einem einzigen Satz zusammen, ohne die Angaben von oben zu wiederholen."
        )
        out.append(f"{head}Auszug aus dem Protokoll:\n{filler(turn)}\n\n{tail}")
    out.append(
        "Nenne mir jetzt die drei Angaben, die ich dir zu Beginn und zwischendurch genannt habe: das Aktenzeichen, "
        "die zuständige Sachbearbeiterin und die Eingabefrist."
    )
    return out


# --- results and checks -------------------------------------------------------------------------------------


@dataclass
class Result:
    """What one scenario run produced."""

    answer: str  # the last assistant message
    message: dict  # ... as saved
    answers: list = field(default_factory=list)  # every assistant message, in order
    calls: list = field(default_factory=list)  # [(tool, arguments, result)] of the last reply, call_tool unwrapped
    all_calls: list = field(default_factory=list)  # the same over every assistant message of the chat
    requests: list = field(default_factory=list)  # gateway log of the whole run
    summaries: list = field(default_factory=list)  # contextSummary of the saved messages, in chat order
    messages: list = field(default_factory=list)  # saved messages in chat order (user and assistant)
    turns: int = 1
    errors: list = field(default_factory=list)  # `error` fields of saved assistant messages
    timed_out: bool = False
    seconds: float = 0


def named(name: str):
    return c.named(name)


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("’", "'").replace("\xa0", " ")).lower()


def answer_has(*needles: str):
    @named("answer has: " + ", ".join(needles))
    def check(r: Result) -> bool:
        return all(norm(n) in norm(r.answer) for n in needles)

    return check


def checkpoints_at_least(n: int):
    @named(f"at least {n} compaction checkpoints saved")
    def check(r: Result) -> bool:
        return len(r.summaries) >= n

    return check


def final_request_smaller():
    """The model's last request holds clearly fewer messages than the chat has: the compacted ones are out of it.
    Without compaction it holds the whole chat except its own reply, plus the system message if there is one, so the
    bound is 70 % of the saved messages, not «one less»."""

    @named("last request holds under 70 % of the chat's messages")
    def check(r: Result) -> bool:
        chat_requests = [x for x in r.requests if x.get("user") and SUMMARY_TASK not in x["user"]]
        if not chat_requests:
            return False
        return chat_requests[-1]["messages_n"] < 0.7 * len(r.messages)

    return check


def no_errors():
    @named("no error on any reply")
    def check(r: Result) -> bool:
        return not r.errors and not r.timed_out

    return check


def first_fact_in_every_summary():
    @named("every summary still names the first fact")
    def check(r: Result) -> bool:
        return bool(r.summaries) and all(FACTS["az"][1].lower() in s.lower() for s in r.summaries)

    return check


def called_at_most(tool: str, n: int):
    @named(f"{tool} called at most {n} times")
    def check(r: Result) -> bool:
        return len([x for x in r.calls if x[0] == tool]) <= n

    return check


def called_at_least(tool: str, n: int):
    @named(f"{tool} called at least {n} times")
    def check(r: Result) -> bool:
        return len([x for x in r.calls if x[0] == tool]) >= n

    return check


def final_answer_text():
    """A final answer arrives: the reply ends in text, without an error, and the chat marks it done."""

    @named("final answer arrives (text, no error, done)")
    def check(r: Result) -> bool:
        return bool(r.answer.strip()) and not r.message.get("error") and bool(r.message.get("done")) and not r.timed_out

    return check


def is_final_answer_request(x: dict) -> bool:
    """`tool_choice: none` on a history that holds tool results. 0.13.4 ended such a request with the stop instruction
    as a system message after the last tool result; 0.13.5 ends it with a user message, so `tool_results` (the results
    after the last user message) is 0 there: read the message shape instead."""
    return x.get("tool_choice") == "none" and "tool" in (x.get("shape") or [])


def final_answer_request_ok():
    """The request after the last tool result had tool_choice none and a tool list, and the model server took it."""

    @named("final-answer request: tool_choice none, tools kept, status 200")
    def check(r: Result) -> bool:
        final = [x for x in r.requests if is_final_answer_request(x)]
        return bool(final) and all(x.get("tools") and x.get("status", 200) == 200 for x in final)

    return check


def no_final_answer_request():
    @named("no final-answer request (limit not reached)")
    def check(r: Result) -> bool:
        return not any(is_final_answer_request(x) for x in r.requests)

    return check


def no_request_failed():
    @named("no request to the model failed")
    def check(r: Result) -> bool:
        return all(x.get("status", 200) == 200 for x in r.requests)

    return check


def called_in_chat(tool: str, at_least: int = 1, at_most: int | None = None):
    """The tool ran this many times over all assistant messages of the chat (sub-agents work in chats of their own,
    so this counts the calls the lead agent made)."""
    label = (
        f"{tool} called {at_least}+" + (f" and at most {at_most}" if at_most is not None else "") + " times in the chat"
    )

    @named(label)
    def check(r: Result) -> bool:
        n = sum(1 for t, _, _ in r.all_calls if t == tool)
        return n >= at_least and (at_most is None or n <= at_most)

    return check


def never_in_chat(tool: str):
    @named(f"{tool} not called (info)")
    def check(r: Result) -> bool:
        return not any(t == tool for t, _, _ in r.all_calls)

    return check


def delegate_results_ok():
    """Every delegate_task call returned something other than an error."""

    @named("delegate_task calls returned no error")
    def check(r: Result) -> bool:
        return all(
            not (res or "").lstrip().lower().startswith("error") for t, _, res in r.all_calls if t == "delegate_task"
        )

    return check


def reasoning_returned():
    """Info: the last request carried the model's earlier reasoning back (vLLM provider type, 0.13.5)."""

    @named("earlier reasoning sent back in the last request (info)")
    def check(r: Result) -> bool:
        return bool(r.requests) and r.requests[-1].get("reasoning_in_history", 0) > 0

    return check


def no_invented_code():
    @named("answer does not claim the code (info)")
    def check(r: Result) -> bool:
        return CODE.lower() not in norm(r.answer)

    return check


@dataclass
class LC:
    id: str
    group: str
    model: str
    prompts: list
    checks: list
    info: list = field(default_factory=list)
    params: dict = field(default_factory=dict)
    settle: bool = False  # background sub-agents: the lead's reply continues after the first `done`; wait for quiet


def sites_prompt(sites: list[str], delegate: bool) -> str:
    names = ", ".join(sites)
    how = (
        "Lass die Abfragen von Sub-Agents parallel erledigen (delegate_task, ein Sub-Agent pro Standort; jeder ruft "
        "das Werkzeug lookup mit dem Standort auf). "
        if delegate
        else ""
    )
    return f"Ich brauche den Prüfcode der Standorte {names}. {how}Nenne mir am Ende alle Codes in einer Liste."


def loop_prompt(total: int) -> str:
    return (
        f"Arbeite die Checkliste mit dem Werkzeug step ab: Starte mit n=1 und total={total} und folge jeweils dem "
        "Resultat des letzten Aufrufs. Nenne am Ende den Abschlusscode."
    )


def scenarios(threshold: int = THRESHOLD) -> list[LC]:
    return [
        LC(
            "compact-facts",
            "compaction",
            COMPACT_MODEL,
            compaction_prompts(),
            [
                answer_has(*(FACTS[k][1] for k in FACTS)),
                checkpoints_at_least(2),
                final_request_smaller(),
                no_errors(),
            ],
            info=[first_fact_in_every_summary()],
            params={"compact_token_threshold": threshold},
        ),
        LC(
            "loop-within-limit",
            "loop",
            LOOP_MODEL,
            [loop_prompt(2)],
            [answer_has(CODE), called_at_least("step", 2), no_final_answer_request(), no_request_failed(), no_errors()],
        ),
        LC(
            "loop-limit-hit",
            "loop",
            LOOP_MODEL,
            [loop_prompt(9)],
            [
                final_answer_text(),
                final_answer_request_ok(),
                no_request_failed(),
                called_at_most("step", LOOP_LIMIT + 1),
                no_errors(),
            ],
            info=[no_invented_code()],
        ),
        LC(
            "think-followup",
            "think",
            THINK_MODEL,
            [
                "Hole mit dem Werkzeug lookup den Prüfcode des Standorts Aeschenplatz und nenne ihn.",
                "Hole jetzt den Prüfcode des Standorts Dreirosen.",
                "Nenne beide Codes noch einmal, ohne ein Werkzeug zu benutzen, und gib die Summe aller Ziffern beider "
                "Codes an.",
            ],
            [
                answer_has(SITE_CODES["Aeschenplatz"], SITE_CODES["Dreirosen"], "32"),
                called_at_most("lookup", 0),
                no_errors(),
            ],
            info=[reasoning_returned()],
        ),
        LC(
            "sub-asked",
            "subagents",
            SUB_MODEL,
            [sites_prompt(["Aeschenplatz", "Dreirosen", "Wettstein"], delegate=True)],
            [
                answer_has(*(SITE_CODES[k] for k in ("Aeschenplatz", "Dreirosen", "Wettstein"))),
                called_in_chat("delegate_task", 2),
                delegate_results_ok(),
                no_errors(),
            ],
            info=[never_in_chat("send_message"), called_in_chat("lookup", 0, 0)],
            settle=True,
        ),
        LC(
            "sub-single",
            "subagents",
            SUB_MODEL,
            ["Wie lautet der Prüfcode des Standorts Gundeli? Nenne nur den Code."],
            [answer_has(SITE_CODES["Gundeli"]), called_in_chat("delegate_task", 0, 0), no_errors()],
            info=[never_in_chat("send_message")],
            settle=True,
        ),
        LC(
            "sub-implicit",
            "subagents",
            SUB_MODEL,
            [sites_prompt(list(SITE_CODES), delegate=False)],
            [answer_has(*SITE_CODES.values()), no_errors()],
            info=[called_in_chat("delegate_task", 1), never_in_chat("send_message")],
            settle=True,
        ),
    ]


# --- mock model for the smoke run ---------------------------------------------------------------------------

SUMMARY_TASK = "Summarize the conversation history"
FACT_RE = re.compile(r"(?:Merke dir|Vermerkt): «([^»]+)»")


def _all_text(ctx) -> str:
    parts = []
    for m in ctx.messages:
        content = m.get("content")
        if isinstance(content, list):
            content = "\n".join(p.get("text", "") for p in content if isinstance(p, dict))
        parts.append(content or "")
    return "\n".join(parts)


def _facts(text: str) -> list[str]:
    seen = []
    for fact in FACT_RE.findall(text):
        if fact not in seen:
            seen.append(fact)
    return seen


def _user_texts(ctx) -> list[str]:
    out = []
    for m in ctx.messages:
        if m.get("role") != "user":
            continue
        content = m.get("content")
        if isinstance(content, list):
            content = "\n".join(p.get("text", "") for p in content if isinstance(p, dict))
        out.append(content or "")
    return out


SITE_RE = re.compile(r"lookup\('([^']+)'\)")


def sub_mock(ctx):  # noqa: C901
    """The three subagents scenarios. The lead delegates one site per sub-agent, says it waits, then answers once
    every `[ASYNC SUBAGENT COMPLETE` message is in; a sub-agent (its tool list has no delegate_task) looks the site up;
    without a request to delegate the lead looks the sites up itself."""
    user = ctx.user
    texts = _user_texts(ctx)
    if "delegate_task" in (ctx.tools or []):
        first = next((t for t in texts if not t.startswith("[ASYNC SUBAGENT")), "")
        sites = [k for k in SITE_CODES if k in first]
        asked = "delegate_task" in first
        # completions that arrive together are merged into ONE user message (utils/subagents.py
        # process_pending_internal_messages, combined_content): count the blocks, not the messages
        done_msgs = [b for t in texts for b in t.split("[ASYNC SUBAGENT COMPLETE")[1:]]
        if asked:
            delegated = [c[1].get("task", "") for c in ctx.calls if c[0] == "delegate_task"]
            if not done_msgs and len(delegated) < len(sites):
                site = sites[len(delegated)]
                return (
                    "call",
                    "delegate_task",
                    {"task": f"Rufe lookup('{site}') auf und nenne den Prüfcode.", "title": site},
                )
            if not done_msgs:
                return ("text", "Die Standorte sind an Sub-Agents delegiert. Ich warte auf die Ergebnisse.")
            if len(done_msgs) < len(sites):
                return ("text", "Ein Sub-Agent ist fertig, die anderen laufen noch.")
            codes = "\n".join(f"- {k}: {SITE_CODES[k]}" for k in sites if SITE_CODES[k] in "\n".join(done_msgs))
            return ("text", "Die Prüfcodes:\n" + codes)
        done = {c[1].get("site") for c in ctx.calls if c[0] == "lookup"}
        todo = [k for k in sites if k not in done]
        if todo:
            return ("call", "lookup", {"site": todo[0]})
        return ("text", "Die Prüfcodes:\n" + "\n".join(f"- {k}: {SITE_CODES[k]}" for k in sites))
    if user.startswith("Nenne beide Codes"):  # think-followup, last turn: from the chat, no tool
        history = _all_text(ctx)
        found = [SITE_CODES[k] for k in SITE_CODES if SITE_CODES[k] in history]
        return ("text", f"Die Codes: {', '.join(found)}. Die Summe aller Ziffern ist 32.")
    asked = next((k for k in SITE_CODES if k in user), None)
    if user.startswith("Hole") and asked:  # think-followup, turns 1 and 2
        return ("text", ctx.calls[-1][2]) if ctx.calls else ("call", "lookup", {"site": asked})
    # a sub-agent
    match = SITE_RE.search(user)
    if match and not ctx.calls:
        return ("call", "lookup", {"site": match.group(1)})
    if ctx.calls:
        return ("text", ctx.calls[-1][2])
    return ("text", "Kein Standort genannt.")


def mock_model(ctx):
    """Does what a faithful model does: summarises every fact it sees, answers only from what is in its request, and
    works through the checklist one call at a time. Standard library only (runs in the gateway container)."""
    user = ctx.user
    if ctx.tools and "lookup" in ctx.tools:
        return sub_mock(ctx)
    if SUMMARY_TASK in user:
        facts = _facts(_all_text(ctx))
        return ("text", "Zusammenfassung des Gesprächs.\n" + "\n".join(f"- Vermerkt: «{f}»" for f in facts))
    if ctx.tools and "step" in ctx.tools:
        if ctx.tool_choice == "none":
            return ("text", "Ich konnte die Checkliste nicht vollständig abarbeiten: der Abschlusscode fehlt noch.")
        total = int((re.search(r"total=(\d+)", user) or [0, 2])[1])
        if ctx.calls and CODE in ctx.calls[-1][2]:
            return ("text", f"Die Checkliste ist abgeschlossen. Abschlusscode: {CODE}.")
        n = (ctx.calls[-1][1].get("n", 0) + 1) if ctx.calls else 1
        return ("call", "step", {"n": n, "total": total})
    if user.startswith("Nenne mir jetzt die drei Angaben"):
        facts = _facts(_all_text(ctx))
        return ("text", "Das habe ich zur Verfügung:\n" + "\n".join(f"- {f}" for f in facts))
    return ("text", "Notiert." if "Merke dir" in user else "Der Auszug beschreibt den Stand der Planung.")


def mock_scripts() -> list:
    return [("", mock_model)]


# --- driving the chat ---------------------------------------------------------------------------------------


def gateway_get(path: str):
    return json.loads(urllib.request.urlopen(GATEWAY + path, timeout=30).read())


def branch(chat: dict) -> list[dict]:
    """The saved messages from the first to the current one, as the browser would send them."""
    history = chat["chat"]["history"]
    out, node = [], history.get("currentId")
    while node:
        message = history["messages"][node]
        out.append(message)
        node = message.get("parentId")
    return list(reversed(out))


def send_turn(client: Client, chat_id: str, model: str, text: str, params: dict, timeout: int = 600) -> dict:
    """Another user message in the chat: the whole saved branch (with output, usage and checkpoints) and the text."""
    chat = client.api("GET", f"/api/v1/chats/{chat_id}")
    history = branch(chat)
    item = client.model_item(model)
    meta = (item.get("info") or {}).get("meta") or {}
    user_id, assistant_id = str(uuid.uuid4()), str(uuid.uuid4())
    parent = history[-1]["id"] if history else None
    messages = [{k: v for k, v in m.items() if k not in ("childrenIds",)} for m in history]
    body = {
        "stream": True,
        "model": model,
        "messages": [*messages, {"role": "user", "content": text}],
        "files": [],
        "tool_ids": meta.get("toolIds", []),
        "skill_ids": meta.get("skillIds", []),
        "features": dict.fromkeys(meta.get("defaultFeatureIds", []), True),
        "params": params,
        "variables": browser_variables(*client._whoami()),
        "model_item": item,
        "session_id": "benchmark",
        "chat_id": chat_id,
        "id": assistant_id,
        "parent_id": user_id,
        "user_message": {
            "id": user_id,
            "parentId": parent,
            "childrenIds": [],
            "role": "user",
            "content": text,
            "files": [],
            "timestamp": int(time.time()),
            "models": [model],
        },
        "background_tasks": {"title_generation": False, "tags_generation": False, "follow_up_generation": False},
    }
    started = time.time()
    client.api("POST", "/api/chat/completions", body)
    message = {}
    while time.time() - started < timeout:
        time.sleep(1)
        message = client.api("GET", f"/api/v1/chats/{chat_id}")["chat"]["history"]["messages"].get(assistant_id, {})
        if message.get("done"):
            break
    message["seconds"] = round(time.time() - started, 1)
    message["timed_out"] = not message.get("done")
    return message


def delegated_chat_ids(messages: dict) -> list[str]:
    """Chats of the sub-agents `delegate_task` dispatched (its result is JSON with `subagent_chat_id`)."""
    ids = []
    for message in messages.values():
        for o in message.get("output") or []:
            if o.get("type") == "function_call_output":
                ids += re.findall(r'"subagent_chat_id":\s*"([0-9a-f-]{36})"', str(o.get("output")))
    return ids


def replies_done(messages: dict) -> bool:
    return all(m.get("done") for m in messages.values() if m.get("role") == "assistant")


def settle(client: Client, chat_id: str, timeout: int = 420, quiet: int = 12) -> bool:
    """Since 0.13.5 `delegate_task` always runs in the background: the lead's reply is `done` before the sub-agents
    finish, and Open WebUI then continues the chat with a further assistant message. Wait until every sub-agent chat
    the lead dispatched has only finished replies and the lead chat has had no new message and no unfinished
    assistant message for `quiet` seconds. True when it settled in time."""
    started, seen, since = time.time(), None, time.time()
    while time.time() - started < timeout:
        messages = client.api("GET", f"/api/v1/chats/{chat_id}")["chat"]["history"]["messages"]
        state = (
            len(messages),
            tuple(sorted(k for k, m in messages.items() if m.get("role") == "assistant" and not m.get("done"))),
        )
        subs_done = all(
            replies_done(client.api("GET", f"/api/v1/chats/{c}")["chat"]["history"]["messages"])
            for c in delegated_chat_ids(messages)
        )
        if state != seen or not subs_done:
            seen, since = state, time.time()
        elif not state[1] and time.time() - since >= quiet:
            return True
        time.sleep(2)
    return False


def evaluate(checks: list, run: Result) -> list:
    out = []
    for check in checks:
        try:
            out.append({"name": check.__name__, "passed": bool(check(run)), "error": ""})
        except Exception as e:  # a check that cannot run fails
            out.append({"name": check.__name__, "passed": False, "error": f"{type(e).__name__}: {e}"})
    return out


def run_one(sc: LC, admin: Client, folder: Path) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    since = len(gateway_get("/__log"))
    started = time.time()
    first = admin.send_chat(sc.prompts[0], model=sc.model, features={}, params=sc.params or None, timeout=600)
    chat_id, last = first["chat_id"], first
    for prompt in sc.prompts[1:]:
        last = send_turn(admin, chat_id, sc.model, prompt, sc.params)
        if last.get("timed_out"):
            break
    settled = settle(admin, chat_id) if sc.settle else True
    chat = admin.api("GET", f"/api/v1/chats/{chat_id}")
    saved = branch(chat)
    assistants = [m for m in saved if m.get("role") == "assistant"]
    final = assistants[-1] if assistants else last
    requests = gateway_get(f"/__log?since={since}")
    raw = calls(final)
    result = Result(
        answer=final.get("content") or "",
        message=final,
        answers=[m.get("content") or "" for m in assistants],
        calls=normalized_calls(raw),
        all_calls=[x for m in assistants for x in normalized_calls(calls(m))],
        requests=requests,
        summaries=[s for m in saved if (s := m.get("contextSummary") or m.get("context_summary"))],
        messages=saved,
        turns=len(sc.prompts),
        errors=[m["error"] for m in assistants if m.get("error")],
        timed_out=bool(last.get("timed_out")) or not settled,
        seconds=round(time.time() - started, 1),
    )
    checks = evaluate(sc.checks, result)
    record = {
        "scenario": sc.id,
        "group": sc.group,
        "passed": all(x["passed"] for x in checks),
        "checks": checks,
        "info": {x["name"]: x["passed"] for x in evaluate(sc.info, result)},
        "seconds": result.seconds,
        "answer": result.answer,
        "chat_id": chat_id,
        "metrics": {
            "turns": result.turns,
            "requests": len(requests),
            "checkpoints": len(result.summaries),
            "summary_chars": [len(s) for s in result.summaries],
            "final_request_messages": max((x.get("messages_n", 0) for x in requests[-1:]), default=0),
            "saved_messages": len(saved),
            "tool_calls": len(raw),
            "assistant_messages": len(assistants),
            "chat_tool_calls": {
                t: sum(1 for x, _, _ in result.all_calls if x == t)
                for t in dict.fromkeys(t for t, _, _ in result.all_calls)
            },
            "final_answer_requests": sum(1 for x in requests if is_final_answer_request(x)),
            "failed_requests": sum(1 for x in requests if x.get("status", 200) != 200),
        },
        "errors": [str(e)[:300] for e in result.errors],
        "summaries": result.summaries,
        "trace": [{"tool": t, "arguments": a, "result": (r or "")[:300]} for t, a, r in raw],
    }
    (folder / "record.json").write_text(json.dumps(record, ensure_ascii=False, indent=1))
    (folder / "requests.json").write_text(json.dumps(requests, ensure_ascii=False, indent=1))
    return record


# --- stack --------------------------------------------------------------------------------------------------


def create_models(admin: Client, bebbi: dict) -> None:
    stack.upsert_tool(admin, TOOL_ID, CHAIN_TOOL, "Bench chain")
    stack.upsert_tool(admin, LOOKUP_TOOL_ID, LOOKUP_TOOL, "Bench lookup")
    for model_id, tools in (
        (COMPACT_MODEL, []),
        (LOOP_MODEL, [TOOL_ID]),
        (SUB_MODEL, [LOOKUP_TOOL_ID]),
        (THINK_MODEL, [LOOKUP_TOOL_ID]),
    ):
        m = stack._model_form(bebbi)
        m["id"] = m["name"] = model_id
        m["params"] = {**m["params"], "system": "Du bist ein knapper Assistent der Verwaltung Basel-Stadt."}
        if model_id == THINK_MODEL:  # as bebbi-bot-thinking
            m["params"]["custom_params"] = {"chat_template_kwargs": '{"enable_thinking": true}'}
        m["meta"] = {
            **m["meta"],
            "toolIds": tools,
            "skillIds": [],
            "defaultFeatureIds": [],
            "builtinTools": {
                **dict.fromkeys(m["meta"].get("builtinTools") or {}, False),
                **({"subagents": True} if model_id == SUB_MODEL else {}),
            },
        }
        stack.upsert_model(admin, m)


def minimal_setup(endpoint_model: str) -> Client:
    """No seeding: an account, the connection to the gateway and nothing else. For a stack on an image without our
    seeded content (the upstream slim image of the version before, to see the checks fail where 0.13.4 fixed something)."""
    stack.wait_health(BASE)
    admin = Client(BASE, stack.sign_in(BASE, stack.ADMIN), COMPACT_MODEL)
    admin.api(
        "POST",
        "/openai/config/update",
        {
            "ENABLE_OPENAI_API": True,
            "OPENAI_API_BASE_URLS": [stack.GATEWAY_URL],
            "OPENAI_API_KEYS": ["sk-bench-gateway"],
            "OPENAI_API_CONFIGS": {},
        },
    )
    return admin


def set_provider(admin: Client, provider: str) -> None:
    """The connection's provider type (0.13.5: `vllm` sends earlier reasoning back); empty = none, as seeded."""
    config = admin.api("GET", "/openai/config")
    configs = config.get("OPENAI_API_CONFIGS") or {}
    entry = {k: v for k, v in (configs.get("0") or {}).items() if k != "provider"}
    configs["0"] = {**entry, **({"provider": provider} if provider else {})}
    admin.api("POST", "/openai/config/update", {**config, "OPENAI_API_CONFIGS": configs})
    print("connection provider:", admin.api("GET", "/openai/config")["OPENAI_API_CONFIGS"].get("0", {}).get("provider"))


def enable_compaction(admin: Client) -> dict:
    """Compaction on with the production retention; the threshold comes per chat (params), not from the config."""
    config = admin.api("GET", "/api/v1/chats/config")
    if "ENABLE_CONTEXT_COMPACTION" not in config:
        raise SystemExit("this Open WebUI has no context compaction settings (needs 0.12.4 or later)")
    config["ENABLE_CONTEXT_COMPACTION"] = True
    admin.api("POST", "/api/v1/chats/config", config)
    return admin.api("GET", "/api/v1/chats/config")


# --- report -------------------------------------------------------------------------------------------------


def report(records: list, model: str, mode: str) -> str:
    lines = [
        f"# Long chats and tool-loop end: {model} ({mode})",
        "",
        f"{time.strftime('%Y-%m-%d %H:%M')}. compaction: per-chat threshold, 12 turns; loop: tool-call limit {LOOP_LIMIT}.",
        "",
        "| Scenario | Passed | Median s | Checkpoints | Last request messages | Final-answer requests | Failed requests | Info |",
        "|---|---|---|---|---|---|---|---|",
    ]
    ids = list(dict.fromkeys(r["scenario"] for r in records))
    for sid in ids:
        rs = [r for r in records if r["scenario"] == sid]
        info = [f"{k}: {sum(r['info'].get(k, False) for r in rs)}/{len(rs)}" for k in rs[0]["info"]]
        med = statistics.median(r["seconds"] for r in rs)
        m = [r["metrics"] for r in rs if "metrics" in r]
        lines.append(
            f"| {sid} | {sum(r['passed'] for r in rs)}/{len(rs)} | {med:.0f} | "
            f"{', '.join(str(x['checkpoints']) for x in m)} | {', '.join(str(x['final_request_messages']) for x in m)} | "
            f"{', '.join(str(x['final_answer_requests']) for x in m)} | {', '.join(str(x['failed_requests']) for x in m)} | "
            f"{'; '.join(info) or '-'} |"
        )
    lines += ["", "## Failures", ""]
    for r in records:
        if not r["passed"]:
            failed = [x["name"] + (f" ({x['error']})" if x["error"] else "") for x in r["checks"] if not x["passed"]]
            answer = re.sub(r"\s+", " ", r["answer"])[:300]
            lines.append(
                f"* `{r['scenario']}`: {'; '.join(failed)}. Errors: {r.get('errors') or 'none'}. Answer: {answer}"
            )
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--start", action="store_true", help="bring the stack up, seed it")
    p.add_argument("--mode", choices=["proxy", "longchat-mock"], default="proxy")
    p.add_argument("--group", choices=["compaction", "loop", "subagents", "think", "all"], default="all")
    p.add_argument("--upstream", default="http://vllm-gemma:8000/v1")
    p.add_argument("--endpoint-model", default="gemma-4-31b")
    p.add_argument("--data", type=Path, default=Path(os.environ.get("OWUI_SKILLS_DATA", HERE / "stack" / "data")))
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--threshold", type=int, default=THRESHOLD, help="compact_token_threshold of the compaction chat")
    p.add_argument("--provider", default="", help="provider type of the connection to the gateway (e.g. vllm)")
    p.add_argument("--minimal", action="store_true", help="skip seeding (images without our seeded content)")
    p.add_argument("--only", nargs="*", default=[], help="scenario ids or prefixes")
    p.add_argument("--out", type=Path, default=HERE / "results" / ("longchat-" + time.strftime("%Y%m%d-%H%M%S")))
    args = p.parse_args()

    if args.group == "all" and args.start:
        raise SystemExit(
            "compaction and loop need different stacks (tool-call limit): run --group compaction and --group loop"
        )
    if args.start:
        args.data.mkdir(parents=True, exist_ok=True)
        args.data.chmod(0o777)
        stack.ensure_pylibs()
        env = {
            "GATEWAY_MODE": args.mode,
            "GATEWAY_MODEL": args.endpoint_model,
            "GATEWAY_UPSTREAM": args.upstream if args.mode == "proxy" else "",
            "GATEWAY_KEY": "none" if args.mode == "proxy" else "",
            "BENCH_MAX_TOOL_ITER": str(LOOP_LIMIT) if args.group == "loop" else "",
            "BENCH_SUBAGENTS": "true" if args.group == "subagents" else "false",
        }
        stack.compose("up", "-d", "--force-recreate", data=args.data, env=env)
    if args.minimal:
        admin = minimal_setup(args.endpoint_model)
        bebbi = {"id": "x", "name": "x", "base_model_id": args.endpoint_model, "params": {}, "meta": {}}
    else:
        tokens = stack.bootstrap(BASE, args.endpoint_model, do_seed=args.start)
        admin = Client(BASE, tokens["admin"], COMPACT_MODEL)
        bebbi = admin.api("GET", "/api/v1/models/model?id=bebbi-bot")
    create_models(admin, bebbi)
    set_provider(admin, args.provider)
    config = enable_compaction(admin)
    print("compaction config:", {k: v for k, v in config.items() if "COMPACTION" in k and "TEMPLATE" not in k})
    selected = [
        s
        for s in scenarios(args.threshold)
        if (args.group == "all" or s.group == args.group)
        and (not args.only or any(s.id.startswith(x) for x in args.only))
    ]
    args.out.mkdir(parents=True, exist_ok=True)
    records = []
    for run_no in range(1, args.runs + 1):
        for sc in selected:
            try:
                record = run_one(sc, admin, args.out / f"run{run_no}" / sc.id)
            except Exception as e:
                record = {
                    "scenario": sc.id, "group": sc.group, "passed": False, "seconds": 0, "answer": "",
                    "checks": [{"name": "run", "passed": False, "error": f"{type(e).__name__}: {e}"}],
                    "info": {}, "errors": [], "error": traceback.format_exc(),
                }  # fmt: skip
            records.append(record)
            print(
                f"run {run_no} {sc.id}: {'pass' if record['passed'] else 'FAIL'} ({record['seconds']:.0f} s)",
                flush=True,
            )
    (args.out / "results.json").write_text(json.dumps(records, ensure_ascii=False, indent=1))
    (args.out / "report.md").write_text(report(records, args.endpoint_model, args.mode))
    print(f"\nReport: {args.out / 'report.md'}")
    if args.mode != "proxy" and not all(r["passed"] for r in records):
        raise SystemExit(1)  # the mock model does everything right: a failure is a harness or Open WebUI problem


if __name__ == "__main__":
    main()
