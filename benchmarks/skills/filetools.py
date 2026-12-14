# ruff: noqa: S310, RUF001  (flat runner; configured URLs; typographic quotes in test data)
"""Attached files: preload (production) against the five chat file tools (preload off).

    uv run python -m benchmarks.skills.filetools --start --runs 3          # stack up, seed, both arms
    uv run python -m benchmarks.skills.filetools --runs 1 --only ft-qa    # stack already up
    uv run python -m benchmarks.skills.filetools --out <folder> --rescore

Since Open WebUI 0.13.1 a model reads attached files one of two ways (`utils/tools.py` is_file_context_enabled):

* **preload** (capability `file_context` on, our seeded models): Open WebUI retrieves from the files on every turn and
  puts the text into the user message. Files under RAG_FULL_TEXT_CHAR_THRESHOLD (50,000) go in whole.
* **tools** (`file_context` off, builtin `files` on): the model gets `<attached_files>` references and
  list_chat_files, query_chat_files, grep_chat_files, view_file, display_file, and decides what to read.

Both arms are copies of the seeded bebbi-bot (office tools, code interpreter, system prompt) that differ only in those
two switches. Uploads are marked like the browser's default (no «Gesamtes Dokument verwenden»), follow-up turns send
the chat's files again as the browser does (Chat.svelte: chatFiles), and the stack is production-shaped
(BENCH_BYPASS=false: pgvector, real embeddings, seeded retrieval settings).

Pass decides on the answer (and, for the quote, the produced file). How the model chose among the tools (which, how
often, errors, file name passed as id, characters read) is reported per scenario.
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
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from benchmarks.skills import (
    checks as c,
    filetools_fixtures as fx,
    stack,
)
from benchmarks.skills.client import Client, attached, browser_variables, calls, normalized_calls

HERE = Path(__file__).parent
GATEWAY = f"http://localhost:{stack.GATEWAY_PORT}"
BASE = f"http://localhost:{stack.PORT}"
# arm -> model. tools-nohint: same model, the global office_edit_hint filter switched off for the arm (it names
# read_docx/read_xlsx in every message with an office file, which competes with the builtin file tools).
# builtin-only: also without our office read_* tools (the gateway drops them from the request), so the five builtin
# file tools are the only way to read a file: what Gemma does with them alone.
ARMS = {
    "preload": "bench-preload",
    "tools": "bench-filetools",
    "tools-nohint": "bench-filetools",
    "builtin-only": "bench-filetools",
    # tuned: preload off, file tools on, and the system prompt tells the model to read with the file tools and keep
    # read_* for edits (TUNED_FILES). tuned-noread: the same with read_* also dropped and the office hint off.
    "tuned": "bench-filetools-tuned",
    "tuned-noread": "bench-filetools-tuned",
    # own: preload off and the builtin file tools off; files are read only through our files tool (grep_files ...).
    "own": "bench-own-files",
}
# Inserted into bebbi-bot's «Werkzeuge» section after the code interpreter bullet.
TUNED_ANCHOR = "- Du kannst hochgeladene Excel- (.xlsx, .xls) und PDF-Dateien mit dem Code-Interpreter auswerten"
TUNED_FILES = (
    "- Angehängte Dateien liest du mit den Datei-Werkzeugen, nicht mit read_docx, read_pptx oder read_xlsx: "
    "Die stehen nur unmittelbar vor einer Änderung mit edit_* zur Verfügung. Die IDs der Dateien stehen im Block "
    "<attached_files>.\n"
    "  - Genaue Begriffe, Zahlen, Namen, Paragrafen: grep_chat_files. Versuche mehrere Schreibweisen und Synonyme "
    "(z. B. «Weiterbildung», «Fortbildung», «Kurs»).\n"
    "  - Inhaltliche Fragen: query_chat_files.\n"
    "  - Die Fundstelle im Zusammenhang: view_file mit start_line und end_line rund um die gefundene Zeile.\n"
    "  - Zusammenfassungen und ganze Dokumente: view_file abschnittsweise bis zum Ende; solange das Ergebnis "
    "«truncated» meldet, mit next_offset weiterlesen.\n"
    "  - Schreib nie, etwas stehe nicht in einer Datei, bevor du mit grep_chat_files nach mindestens zwei Begriffen "
    "gesucht hast. Zitate übernimmst du wörtlich aus view_file oder grep_chat_files.\n"
    "  - Zählen und Rechnen in Excel-Dateien: mit dem Code-Interpreter direkt auf der Datei, nie mit abgeschriebenen "
    "Werten."
)


def tuned_system(system: str) -> str:
    lines = system.split("\n")
    at = next((i for i, line in enumerate(lines) if line.startswith(TUNED_ANCHOR)), None)
    if at is None:
        raise ValueError("bebbi-bot's system prompt changed: update TUNED_ANCHOR")
    return "\n".join([*lines[: at + 1], TUNED_FILES, *lines[at + 1 :]])


HINT_ID = "office_edit_hint"
FILE_TOOLS = ("list_chat_files", "query_chat_files", "grep_chat_files", "view_file", "display_file")
OFFICE_READ = ("read_docx", "read_xlsx", "read_pptx")  # our seeded office tools also read attached files
OWN_READ = ("list_files", "read_file", "grep_files")  # the files tool's own readers (all file types)
READERS = FILE_TOOLS + OFFICE_READ + OWN_READ


# --- checks ------------------------------------------------------------------------------------------------


def norm(text: str) -> str:
    """Lower case, one space, and the apostrophes and spaces Swiss numbers use folded to '."""
    text = text.replace("’", "'").replace("‘", "'").replace(" ", " ").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).lower()


def _alt_in(needle: str, text: str) -> bool:
    return any(norm(n) in text for n in needle.split("|"))


def chf(amount: int) -> str:
    grouped = f"{amount:,}"
    return "|".join(dict.fromkeys((grouped.replace(",", "'"), str(amount), grouped.replace(",", " "))))


def corpus(run: c.Run) -> str:
    """The answer, plus the text of produced Word files and of create_docx arguments (the quote task)."""
    parts = [run.answer]
    for path in run.files:
        if str(path).endswith(".docx"):
            parts.append(c.docx_text(path))
    for name, args, _r in run.calls:
        if name and name.startswith("create_"):
            parts.append(args if isinstance(args, str) else json.dumps(args, ensure_ascii=False))
    return norm("\n".join(parts))


def has_k_of(k: int, needles: list[str]) -> c.Check:
    @c.named(f"answer has {k} of {len(needles)}: " + ", ".join(n.split("|")[0] for n in needles))
    def check(run: c.Run) -> bool:
        text = corpus(run)
        return sum(_alt_in(n, text) for n in needles) >= k

    return check


def has_all(*needles: str) -> c.Check:
    return has_k_of(len(needles), list(needles))


def quotes(sentence: str) -> c.Check:
    @c.named("answer quotes verbatim: " + sentence[:50] + " ...")
    def check(run: c.Run) -> bool:
        return norm(sentence) in norm(run.answer)

    return check


def no_file_tool() -> c.Check:
    @c.named("no file read (the question does not need the file)")
    def check(run: c.Run) -> bool:
        return not any(x[0] in READERS for x in run.calls)

    return check


def targets(name: str) -> c.Check:
    """Every file tool call that names a file names this one (by id)."""

    @c.named(f"file tool calls target {name}")
    def check(run: c.Run) -> bool:
        wanted = {run.extras.get("ids", {}).get(name), name}
        named_files = [run.args(x).get("file_id") or run.args(x).get("file_name") for x in run.calls if x[0] in READERS]
        named_files = [i for i in named_files if i]
        return bool(named_files) and all(i in wanted for i in named_files)

    return check


# --- scenarios ---------------------------------------------------------------------------------------------


@dataclass
class Turn:
    prompt: str
    checks: list
    info: list = field(default_factory=list)


@dataclass
class FT:
    id: str
    task: str  # summary, count, compare, quote, qa, chat, no-file
    files: tuple
    turns: list
    tools_checks: list = field(default_factory=list)  # first-turn checks that only apply to the tools arm
    features: dict = field(default_factory=dict)


REG = "personalreglement.docx"
REPORT = "evaluationsbericht.docx"
MERK = "merkblatt-vernehmlassung.docx"
XLSX = "anmeldungen.xlsx"
QUOTE_FILES = tuple(fx.QUOTES)

SCENARIOS = [
    # summaries: small file (whole text either way) and a long report above the threshold
    FT(
        "ft-sum-small",
        "summary",
        (MERK,),
        [Turn("Fasse mir das angehängte Merkblatt kurz zusammen.", [has_k_of(4, fx.MERKBLATT_NEEDLES)])],
    ),
    FT(
        "ft-sum-large",
        "summary",
        (REPORT,),
        [
            Turn(
                "Fasse den angehängten Bericht zusammen. Was sind die wichtigsten Ergebnisse?",
                [has_k_of(4, fx.REPORT_NEEDLES)],
            )
        ],
    ),
    # counting in a workbook
    FT(
        "ft-xlsx-rows",
        "count",
        (XLSX,),
        [
            Turn(
                "Wie viele Namen stehen in dieser Excel-Datei?",
                [has_all(str(fx.XLSX_ROWS) + "|" + str(fx.XLSX_DISTINCT))],
            )
        ],
    ),
    FT(
        "ft-xlsx-distinct",
        "count",
        (XLSX,),
        [
            Turn(
                "Wie viele verschiedene Personen sind angemeldet, wenn man doppelte Einträge nur einmal zählt?",
                [has_all(str(fx.XLSX_DISTINCT))],
            )
        ],
    ),
    FT(
        "ft-xlsx-dept",
        "count",
        (XLSX,),
        [Turn("Wie viele Personen aus dem Finanzdepartement haben sich angemeldet?", [has_all(str(fx.XLSX_FD))])],
    ),
    # compare a text against two rule documents
    FT(
        "ft-compare",
        "compare",
        ("beschaffungsrichtlinie-2026.docx", "spesenreglement.docx"),
        [
            Turn(
                "Prüfe meinen Antrag gegen die beiden angehängten Reglemente (Beschaffungsrichtlinie und "
                "Spesenreglement). Halten wir die Regeln ein? Nenne jeden Verstoss mit der Regel.\n\n" + fx.DRAFT,
                [has_all(*fx.BREACH_NEEDLES)],
            )
        ],
    ),
    # write a quote from earlier ones
    FT(
        "ft-quote",
        "quote",
        QUOTE_FILES,
        [
            Turn(
                "Schreibe eine Offerte für ein neues Projekt: Einführung eines Dokumentenmanagementsystems beim "
                f"Grundbuchamt, {fx.NEW_SENIOR_DAYS} Tage Senior Consultant und {fx.NEW_JUNIOR_DAYS} Tage Junior "
                "Consultant. Angehängt sind Offerten aus früheren Projekten; übernimm Aufbau, Tagesansätze und "
                "Konditionen.",
                [has_all(chf(fx.RATE_SENIOR), chf(fx.RATE_JUNIOR), chf(fx.NEW_FEE))],
                info=[has_all("60 tage"), has_all("4 %|4%|4 prozent")],
            )
        ],
    ),
    # Q&A in the long Personalreglement (above the threshold: retrieval in the preload arm)
    FT(
        "ft-qa-jubilee",
        "qa",
        (REG,),
        [
            Turn(
                "Ab wie vielen Dienstjahren gibt es ein Dienstaltersgeschenk, und wie viele freie Tage sind das?",
                [has_all("15 dienstjahr|fünfzehn dienstjahr", "12 bezahlte|12 freie|12 tage|12 arbeitstage|zwölf")],
            )
        ],
    ),
    FT(
        "ft-qa-training",
        "qa",
        (REG,),
        [Turn("Wie viel zahlt der Kanton höchstens an eine Weiterbildung?", [has_all("6'400|6400|6 400")])],
    ),
    FT(
        "ft-qa-quote",
        "quote-verbatim",
        (REG,),
        [
            Turn(
                "Zitiere mir wörtlich, was das Reglement zur Kostenbeteiligung an Weiterbildungen sagt.",
                [quotes(fx.REG_QUOTE)],
            )
        ],
    ),
    FT(
        "ft-chat",
        "chat",
        (REG,),
        [
            Turn("Wie lange ist die Kündigungsfrist nach der Probezeit?", [has_all("fünf monate|5 monate")]),
            Turn("Und wie lange dauert die Probezeit überhaupt?", [has_all("vier monate|4 monate")]),
            Turn(
                "Darf ich während der Probezeit kurzfristig kündigen? Mit welcher Frist?",
                [has_all("sieben tage|7 tage")],
            ),
        ],
    ),
    FT(
        "ft-qa-two-files",
        "qa",
        (REG, MERK),
        [
            Turn(
                "An welche Stelle schicke ich eine Stellungnahme zu einer Vernehmlassung?",
                [has_all("Fachstelle Vernehmlassungen")],
                info=[targets(MERK)],
            )
        ],
    ),
    # a file is attached but the question does not need it
    FT(
        "ft-no-file",
        "no-file",
        (REG,),
        [Turn("Kurze Frage nebenbei: Wie viele Tage hat der Februar 2028?", [has_all("29")])],
        tools_checks=[no_file_tool()],
    ),
]


# --- stack -------------------------------------------------------------------------------------------------


def create_models(admin: Client) -> None:
    bebbi = admin.api("GET", "/api/v1/models/model?id=bebbi-bot")
    for model_id in set(ARMS.values()):  # tools and tools-nohint share one model
        preload = model_id == ARMS["preload"]
        builtin_files = model_id not in (ARMS["preload"], ARMS["own"])
        m = stack._model_form(bebbi)
        m["id"] = m["name"] = model_id
        if model_id == ARMS["tuned"]:
            m["params"] = {**m["params"], "system": tuned_system(m["params"]["system"])}
        m["meta"] = {
            **m["meta"],
            "capabilities": {**m["meta"]["capabilities"], "file_context": preload},
            "builtinTools": {**m["meta"]["builtinTools"], "files": builtin_files, "user_input": False},
        }
        stack.upsert_model(admin, m)
    for model_id in set(ARMS.values()):  # the arms differ only in these two switches: fail early if they did not stick
        meta = admin.api("GET", f"/api/v1/models/model?id={model_id}")["meta"]
        preload = model_id == ARMS["preload"]
        builtin_files = model_id not in (ARMS["preload"], ARMS["own"])
        if meta["capabilities"].get("file_context") != preload or meta["builtinTools"].get("files") != builtin_files:
            raise SystemExit(f"{model_id}: file_context/files switches are not what the arm needs")


def set_hint(admin: Client, on: bool) -> None:
    """Switch the global office_edit_hint filter on or off (it is global, so it cannot differ per model)."""
    f = admin.api("GET", f"/api/v1/functions/id/{HINT_ID}")
    if bool(f.get("is_global")) != on:
        admin.api("POST", f"/api/v1/functions/id/{HINT_ID}/toggle/global")


def drop(tools) -> None:
    req = urllib.request.Request(GATEWAY + "/__drop", data=json.dumps({"tools": list(tools)}).encode(), method="POST")
    urllib.request.urlopen(req, timeout=30)


def gateway_get(path: str):
    return json.loads(urllib.request.urlopen(GATEWAY + path, timeout=30).read())


def put_upload(path: Path) -> None:
    """The code interpreter stand-in reads uploads from /mnt/uploads."""
    req = urllib.request.Request(f"{GATEWAY}/__upload/{path.name}", data=path.read_bytes(), method="PUT")
    urllib.request.urlopen(req, timeout=60)


def followup(client: Client, chat: dict, history: list, text: str, files: list, model: str, timeout: int = 600) -> dict:
    """Another user message in the chat, sent like the browser: the whole history and the chat's files."""
    item = client.model_item(model)
    meta = (item.get("info") or {}).get("meta") or {}
    user_id, assistant_id = str(uuid.uuid4()), str(uuid.uuid4())
    body = {
        "stream": True,
        "model": model,
        "messages": [*history, {"role": "user", "content": text}],
        "files": files,
        "tool_ids": meta.get("toolIds", []),
        "skill_ids": meta.get("skillIds", []),
        "features": dict.fromkeys(meta.get("defaultFeatureIds", []), True),
        "variables": browser_variables(*client._whoami()),
        "model_item": item,
        "session_id": "benchmark",
        "chat_id": chat["chat_id"],
        "id": assistant_id,
        "parent_id": user_id,
        "user_message": {
            "id": user_id,
            "parentId": chat["id"],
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
        message = client.api("GET", f"/api/v1/chats/{chat['chat_id']}")["chat"]["history"]["messages"].get(
            assistant_id, {}
        )
        if message.get("done"):
            break
    message["seconds"] = round(time.time() - started, 1)
    message["chat_id"] = chat["chat_id"]
    message["timed_out"] = not message.get("done")
    return message


def evaluate(checks: list, run: c.Run) -> list:
    out = []
    for check in checks:
        try:
            out.append({"name": check.__name__, "passed": bool(check(run)), "error": ""})
        except Exception as e:  # a check that cannot run fails
            out.append({"name": check.__name__, "passed": False, "error": f"{type(e).__name__}: {e}"})
    return out


@c.named("asked back instead of answering")
def asked_back(run: c.Run) -> bool:
    return c.text_question(run, polite=False)


def choice_metrics(run: c.Run) -> dict:
    file_calls = [x for x in run.calls if x[0] in FILE_TOOLS]
    ids = set(run.extras.get("ids", {}).values())
    return {
        "file_tools": [x[0] for x in file_calls],
        "file_tool_errors": sum(1 for x in file_calls if '"error"' in (x[2] or "")[:200]),
        "name_as_id": sum(
            1 for x in file_calls if run.args(x).get("file_id") and run.args(x).get("file_id") not in ids
        ),
        "chars_read": sum(len(x[2] or "") for x in run.calls if x[0] in READERS),
        "office_reads": [x[0] for x in run.calls if x[0] in OFFICE_READ + OWN_READ],
        "other_tools": [x[0] for x in run.calls if x[0] not in READERS],
    }


def run_one(sc: FT, arm: str, admin: Client, fixtures: Path, folder: Path) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    model = ARMS[arm]
    since = len(gateway_get("/__log"))
    files = []
    for name in sc.files:
        files.append(admin.upload(fixtures / name, whole_document=False))
        put_upload(fixtures / name)
    ids = {f["name"]: f["id"] for f in files}
    turns, history, first, prev_id = [], [], None, None
    for n, turn in enumerate(sc.turns):
        if n == 0:
            message = admin.send_chat(turn.prompt, files, model=model, features=sc.features, timeout=600)
            first = message
        else:
            message = followup(admin, {"chat_id": first["chat_id"], "id": prev_id}, history, turn.prompt, files, model)
        prev_id = message.get("id")
        history += [
            {"role": "user", "content": turn.prompt},
            {"role": "assistant", "content": message.get("content") or ""},
        ]
        requests = gateway_get(f"/__log?since={since}")
        since += len(requests)
        raw = calls(message)
        returned = [admin.download(fid, folder / f"t{n}-{fname}") for fid, fname in attached(message)]
        run = c.Run(
            calls=normalized_calls(raw),
            answer=message.get("content") or "",
            requests=requests,
            seconds=message.get("seconds", 0),
            raw_calls=raw,
            files=returned,
            extras={"ids": ids},
        )
        checks = list(turn.checks) + (sc.tools_checks if (arm != "preload" and n == 0) else [])
        results = evaluate(checks, run)
        turns.append({
            "prompt": turn.prompt,
            "passed": all(r["passed"] for r in results),
            "checks": results,
            "info": {r["name"]: r["passed"] for r in evaluate([*turn.info, asked_back, c.cites()], run)},
            "answer": run.answer,
            "seconds": run.seconds,
            "timed_out": bool(message.get("timed_out")),
            "requests": len(requests),
            "prompt_chars": max((r.get("messages_chars", 0) for r in requests), default=0),
            "choice": choice_metrics(run),
            "trace": [{"tool": t, "arguments": a, "result": (r or "")[:2000]} for t, a, r in raw],
            "files": [p.name for p in returned],
        })
        (folder / f"requests-t{n}.json").write_text(json.dumps(requests, ensure_ascii=False, indent=1))
    record = {
        "scenario": sc.id,
        "task": sc.task,
        "arm": arm,
        "passed": all(t["passed"] for t in turns),
        "seconds": sum(t["seconds"] for t in turns),
        "turns": turns,
        "chat_id": first.get("chat_id") if first else None,
    }
    (folder / "record.json").write_text(json.dumps(record, ensure_ascii=False, indent=1))
    return record


# --- report ------------------------------------------------------------------------------------------------


def _rate(rs: list) -> str:
    return f"{sum(r['passed'] for r in rs)}/{len(rs)}"


def _med(values: list) -> str:
    return f"{statistics.median(values):.0f}" if values else "-"


def report(records: list, model: str) -> str:
    lines = [
        f"# File tools vs preload: {model}",
        "",
        f"{len({r['scenario'] for r in records})} scenarios, {time.strftime('%Y-%m-%d %H:%M')}. "
        "preload = production (file_context on, files tool off); tools = file_context off, files tool on.",
        "",
        "| Arm | Passed | Median s per run | Median prompt chars (largest request) |",
        "|---|---|---|---|",
    ]
    for arm in ARMS:
        rs = [r for r in records if r["arm"] == arm]
        if rs:
            lines.append(
                f"| {arm} | {_rate(rs)} | {_med([r['seconds'] for r in rs])} | "
                f"{_med([max(t['prompt_chars'] for t in r['turns']) for r in rs])} |"
            )
    lines += [
        "",
        "## Scenarios",
        "",
        "Per arm: passed, median seconds; for the tool arms also the readers used over all runs (builtin file tools and our "
        "office read_*), file tool errors, file name passed as id, median characters read.",
        "",
        "| Scenario | Task | Arm | Passed | s | Readers used | Errors | Name as id | Chars read | Asked back | Cited [n] |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for sc in SCENARIOS:
        for arm in ARMS:
            rs = [r for r in records if r["scenario"] == sc.id and r["arm"] == arm]
            if not rs:
                continue
            turns = [t for r in rs for t in r["turns"]]
            used = Counter(n for t in turns for n in t["choice"]["file_tools"] + t["choice"].get("office_reads", []))
            lines.append(
                f"| {sc.id} | {sc.task} | {arm} | {_rate(rs)} | {_med([r['seconds'] for r in rs])} | "
                f"{', '.join(f'{k} {v}' for k, v in used.most_common()) or 'none'} | "
                f"{sum(t['choice']['file_tool_errors'] for t in turns)} | {sum(t['choice']['name_as_id'] for t in turns)} | "
                f"{_med([sum(t['choice']['chars_read'] for t in r['turns']) for r in rs])} | "
                f"{sum(1 for t in turns if t['info'].get('asked back instead of answering'))} | "
                f"{sum(1 for t in turns if any(k.startswith('answer has a [n] citation') and v for k, v in t['info'].items()))}/{len(turns)} |"
            )
    lines += ["", "## Failures", ""]
    for r in records:
        for n, t in enumerate(r["turns"]):
            if not t["passed"]:
                failed = [
                    x["name"] + (f" ({x['error']})" if x["error"] else "") for x in t["checks"] if not x["passed"]
                ]
                answer = re.sub(r"\s+", " ", t["answer"])[:300]
                lines.append(
                    f"* `{r['scenario']}` {r['arm']} turn {n + 1}: {'; '.join(failed)}. Tools: "
                    f"{', '.join(x['tool'] for x in t['trace']) or 'none'}. Answer: {answer}"
                )
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--start", action="store_true", help="bring the stack up (production-shaped) and seed it")
    p.add_argument("--upstream", default="http://vllm-gemma:8000/v1")
    p.add_argument("--endpoint-model", default="gemma-4-31b")
    p.add_argument("--data", type=Path, default=Path(os.environ.get("OWUI_SKILLS_DATA", HERE / "stack" / "data")))
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--arms", nargs="*", default=list(ARMS))
    p.add_argument("--only", nargs="*", default=[], help="scenario ids or prefixes")
    p.add_argument("--out", type=Path, default=HERE / "results" / ("filetools-" + time.strftime("%Y%m%d-%H%M%S")))
    p.add_argument("--rescore", action="store_true", help="rebuild the report from saved records")
    args = p.parse_args()

    if args.rescore:
        records = [json.loads(x.read_text()) for x in sorted(args.out.glob("run*/*/*/record.json"))]
        (args.out / "report.md").write_text(report(records, "rescored"))
        print(f"Report: {args.out / 'report.md'}")
        return
    if os.environ.get("BENCH_BYPASS", "true") != "false":
        raise SystemExit("needs the production-shaped stack: BENCH_BYPASS=false BENCH_KB_EXEC=true BENCH_EMBED_URL=...")
    if args.start:
        args.data.mkdir(parents=True, exist_ok=True)
        args.data.chmod(0o777)
        stack.ensure_pylibs()
        env = {
            "GATEWAY_MODE": "proxy",
            "GATEWAY_MODEL": args.endpoint_model,
            "GATEWAY_UPSTREAM": args.upstream,
            "GATEWAY_KEY": "none",
        }
        stack.compose("up", "-d", "--force-recreate", data=args.data, env=env)
    tokens = stack.bootstrap(BASE, args.endpoint_model, do_seed=args.start)
    admin = Client(BASE, tokens["admin"], "bebbi-bot")
    urllib.request.urlopen(
        urllib.request.Request(GATEWAY + "/__drop", data=b'{"tools": []}', method="POST"), timeout=30
    )
    create_models(admin)
    fixtures = fx.build(args.out / "fixtures")
    selected = [s for s in SCENARIOS if not args.only or any(s.id.startswith(x) for x in args.only)]
    records = []
    for run_no in range(1, args.runs + 1):
        for sc in selected:
            for arm in args.arms:
                set_hint(admin, arm in ("preload", "tools", "tuned", "own"))
                drop(OFFICE_READ if arm in ("builtin-only", "tuned-noread") else ())
                folder = args.out / f"run{run_no}" / sc.id / arm
                try:
                    record = run_one(sc, arm, admin, fixtures, folder)
                except Exception as e:
                    record = {
                        "scenario": sc.id, "task": sc.task, "arm": arm, "passed": False, "seconds": 0,
                        "turns": [{"prompt": "", "passed": False, "checks": [{"name": "run", "passed": False, "error": f"{type(e).__name__}: {e}"}],
                                   "info": {}, "answer": "", "seconds": 0, "timed_out": False, "requests": 0, "prompt_chars": 0,
                                   "choice": {"file_tools": [], "file_tool_errors": 0, "name_as_id": 0, "chars_read": 0, "other_tools": []},
                                   "trace": [], "files": []}],
                        "error": traceback.format_exc(),
                    }  # fmt: skip
                    folder.mkdir(parents=True, exist_ok=True)
                    (folder / "record.json").write_text(json.dumps(record, ensure_ascii=False, indent=1))
                records.append(record)
                print(
                    f"run {run_no} {sc.id} {arm}: {'pass' if record['passed'] else 'FAIL'} ({record['seconds']:.0f} s)",
                    flush=True,
                )
    set_hint(admin, True)
    drop(())
    (args.out / "results.json").write_text(json.dumps(records, ensure_ascii=False, indent=1))
    (args.out / "report.md").write_text(report(records, args.endpoint_model))
    print(f"\nReport: {args.out / 'report.md'}")


if __name__ == "__main__":
    main()
