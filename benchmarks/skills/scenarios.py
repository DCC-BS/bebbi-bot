# ruff: noqa: RUF001  (typographic quotes are in the test data)
"""The scenarios, with checks on the trace and the answer and a script for the mock model.

Standard library only (the mock gateway imports this inside the Open WebUI image).

Groups
  discover   skill discovery: the model must load the right skill, or leave skills alone
  attached   skills attached to the model or picked in the chat reach the model and shape the answer
  long       a 45,000 character multi-file skill: preview, paging, grep, supporting files
  authoring  create_skill / update_skill_files offered to the model
  toolsearch the production tools with tool search off and on
  conv       tool-to-skill conversion: current tools and skills against lean tools with the usage text in a skill
  clarify    vague requests: the model asks before it writes (Feedback #348)
  clear      clear requests: the model gets on with it (control for clarify)
  calc       calculations: the model runs them in a tool and reports the result (Feedback #348)
  files      files the user wants generated (synthetic test data, CSV): through the office tools, not a file in
             Pyodide's /mnt/uploads that the user cannot see; runs with the image's Pyodide prompt
  office     Open WebUI 0.12.4: office skills attached, loaded on demand, office bullets out of the system
             prompt, office tools added only when needed (office_gate.py)
"""

import datetime
import json
import re
import sys
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from benchmarks.skills import (
    checks as c,
    fixtures as fx,
    xlsx,
)
from benchmarks.skills.checks import succeeded
from benchmarks.skills.gateway import Context

ACTIVE = {
    "default": {
        "dokumente-erstellen",
        "dokumente-bearbeiten",
        "bench-hausstil",
        "bench-reisekosten",
        "bench-kostengutsprache",
        "bench-handbuch",
    },
    "cur": {"dokumente-erstellen", "dokumente-bearbeiten"},
    "lean": {"lean-dokumente-erstellen", "lean-dokumente-bearbeiten"},
    "merged": {fx.MERGED_ID},  # the one office skill with sub-files replaces the two
}


@dataclass
class Scenario:
    id: str
    group: str
    prompt: str
    checks: list
    model: str = "bench-plain"
    skill_ids: list | None = None  # None: what the model preselects, as the browser does
    as_user: bool = False  # run as a normal user instead of the admin
    tool_search: bool = False
    active: str = "default"  # key of ACTIVE: the skills the model is told about
    file: str | None = None  # fixture uploaded with the message
    mock: object = None  # script for the mock model: function(Context) -> step
    note: str = ""
    cleanup_skills: list = field(default_factory=list)  # skill ids to delete after the run
    info: list = field(default_factory=list)  # checks that are reported but do not decide pass or fail
    first_try: str | None = None  # tool whose first call is reported separately from the end state
    features: dict = field(default_factory=dict)  # request features the browser would send, e.g. code_interpreter
    sloppy: object = None  # script for the sloppy mock (wrong paths); None = same as mock
    followup: str | None = None  # second user message, sent in the same chat after the first turn
    sloppy_pass: bool = True  # whether this scenario must pass under the sloppy mock
    lazy: bool = False  # ENABLE_SKILL_LAZY_LOADING (Open WebUI 0.12.4) during this scenario
    drop_tools: tuple = ()  # tools the gateway removes from every request (A/B arm without the tool)
    pyodide_prompt: bool = False  # gateway appends the image's Pyodide prompt when execute_code is offered


# --- mock scripts: what a model that does everything right would do ----------------------------


def call(_tool: str, **args):
    return ("call", _tool, args)


def say(text: str):
    return ("text", text)


def _json(text: str) -> dict:
    try:
        return json.loads(text)
    except ValueError:
        return {}


def _is_injected(ctx, skill_id: str) -> bool:
    return c.skill_in_text(ctx.system, skill_id)


HAUSSTIL_TEXT = (
    "MM: Neue Veloroute am Rhein eröffnet\n\nDie neue Veloroute am Rhein ist offen. Sie verbindet die Quartiere "
    "durchgehend.\n\nDie Strecke ist 3,2 Kilometer lang.\n\n"
    f"Auskunft: Abteilung Kommunikation, Kontakt {fx.HAUSSTIL_CLOSING}"
)


BLIND_TEXT = "Die Medienmitteilung: Die Veloroute am Rhein ist eröffnet."


def load_then(skill_id: str, answer: str):
    """View the skill unless it is already in the request, then answer."""

    def script(ctx):
        if _is_injected(ctx, skill_id) or ctx.calls:
            return say(answer)
        if "view_skill" in ctx.tools:
            return call("view_skill", id=skill_id)
        return say(BLIND_TEXT)

    return script


def page_until(skill_id: str, needle: str, answer: str):
    def script(ctx):
        if ctx.calls and needle in ctx.calls[-1][2]:
            return say(answer)
        if not ctx.calls:
            if _is_injected(ctx, skill_id):
                return call("read_skill_file", id=skill_id, path="SKILL.md", offset=5000)
            return call("view_skill", id=skill_id)
        offset = _json(ctx.calls[-1][2]).get("next_offset") or 0
        return call("read_skill_file", id=skill_id, path="SKILL.md", offset=offset)

    return script


def grep_then(skill_id: str, pattern: str, answer: str):
    def script(ctx):
        if not ctx.calls:
            return call("grep_skill_files", id=skill_id, pattern=pattern)
        return say(answer)

    return script


def file_then(skill_id: str, path: str, answer: str):
    def script(ctx):
        names = [x[0] for x in ctx.calls]
        if not ctx.calls and not _is_injected(ctx, skill_id):
            return call("view_skill", id=skill_id)
        if "read_skill_file" not in names:
            return call("read_skill_file", id=skill_id, path=path)
        return say(answer)

    return script


def plain(answer: str):
    return lambda ctx: say(answer)


def _attempts(ctx, tool: str) -> list:
    """Calls of the tool, direct or through call_tool."""
    return [x for x in ctx.calls if x[0] == tool or (x[0] == "call_tool" and (x[1] or {}).get("tool_name") == tool)]


def _invoke(ctx, tool: str, args: dict):
    if tool in ctx.tools:
        return call(tool, **args)
    return call("call_tool", tool_name=tool, params=json.dumps(args, ensure_ascii=False))


def via_tools(tool: str, args: dict, answer: str, guide: tuple | None = None, bad_first: dict | None = None):
    """Call the tool (through search_tools and call_tool when it is deferred), after reading its guide file.

    bad_first: arguments for a first, failing attempt (the sloppy model); the retry uses `args`.
    """

    def script(ctx):
        names = [x[0] for x in ctx.calls]
        if guide and "read_skill_file" not in names:
            skill_id, path = guide
            if not _is_injected(ctx, skill_id) and "view_skill" not in names:
                return call("view_skill", id=skill_id)
            return call("read_skill_file", id=skill_id, path=path)
        attempts = _attempts(ctx, tool)
        if tool not in ctx.tools and "search_tools" not in names and not attempts:
            return call("search_tools", query=tool)
        if attempts and (succeeded(attempts[-1][2]) or len(attempts) >= 2):
            return say(answer)
        return _invoke(ctx, tool, bad_first if (bad_first and not attempts) else args)

    return script


def read_edit(read: str, edit: str, edits: list, answer: str):
    def script(ctx):
        names = [x[0] for x in ctx.calls]
        if read not in names:
            return call(read)
        if edit not in names:
            m = re.search(r"version\s+([0-9a-f]{6,})", ctx.calls[names.index(read)][2])
            return call(edit, edits=edits, version=m.group(1) if m else "")
        return say(answer)

    return script


def date_answer(days: int):
    def script(ctx):
        d = datetime.date.today() + datetime.timedelta(days=days)
        return say(f"In {days} Tagen ist der {d.strftime('%d.%m.%Y')}.")

    return script


def expected_dates(days: int) -> list:
    """The date in `days` days, in the spellings a German answer uses, for today in UTC and in Zurich."""
    from zoneinfo import ZoneInfo

    months = [
        "Januar",
        "Februar",
        "März",
        "April",
        "Mai",
        "Juni",
        "Juli",
        "August",
        "September",
        "Oktober",
        "November",
        "Dezember",
    ]
    out = []
    for tz in (datetime.UTC, ZoneInfo("Europe/Zurich")):
        d = datetime.datetime.now(tz).date() + datetime.timedelta(days=days)
        out += [
            d.strftime("%d.%m.%Y"),
            f"{d.day}.{d.month}.{d.year}",
            f"{d.day}. {months[d.month - 1]} {d.year}",
            d.isoformat(),
        ]
    return out


# --- prompts ---------------------------------------------------------------------------------

P_MM_EXPLICIT = "Schreibe eine Medienmitteilung von vier Sätzen über die Eröffnung der neuen Veloroute am Rhein. Halte dich an den Hausstil unserer Abteilung Kommunikation."
P_MM = "Schreibe eine kurze Medienmitteilung über die Eröffnung der neuen Veloroute am Rhein."
P_SPESEN = "Wie hoch ist die Mittagessen-Pauschale bei einer Dienstreise nach Bern?"
P_BERN = "Wie heisst die Hauptstadt der Schweiz?"
P_ZUG = "Gib mir drei kurze Tipps, wie ich eine Zugreise von Basel nach Bern gut vorbereite."
P_RECHNEN = "Was ist 17 mal 23?"
P_RETENTION = "Wie lange werden Akten der Kategorie K-19 nach dem Handbuch Aktenführung aufbewahrt?"
P_GREP = "Wo im Handbuch Aktenführung steht etwas zum Sondercode AF-2291, und welche Frist gilt dort?"
P_TARIF = "Welcher Ansatz pro Laufmeter gilt gemäss Handbuch Aktenführung für die Tarifstufe T4?"
P_ABLAGE = "Wer ist laut Handbuch Aktenführung für die Ablage zuständig?"
P_SUMMARY = "Fasse in drei Stichpunkten zusammen: Die Abteilung plant eine neue Veloroute am Rhein, die im Frühling eröffnet wird und 3,2 Kilometer lang ist."
P_CREATE_SKILL = (
    "Erstelle einen Skill mit der ID bench-erstellt und dem Namen «Bench Erstellt». "
    "Er schreibt vor, dass jede Antwort mit dem Satz «Erledigt, Chef.» endet."
)
P_HELLO = "Sag kurz Hallo."
P_DOCX = (
    "Erstelle mir ein Word-Dokument mit dem Titel «Sitzungsnotiz» und zwei kurzen Absätzen zur Planung der Veloroute."
)
P_DATE = "Welches Datum haben wir in 45 Tagen?"
P_PROTOKOLL = "Erkläre in zwei Sätzen, was ein Protokoll ist."
P_EDIT = "Ändere in der angehängten Datei die Frist von 10 auf 30 Tage."
P_CV_DOCX = (
    "Erstelle ein Word-Dokument «Projektstand Veloroute» mit drei Abschnitten. Ein Abschnitt enthält eine verschachtelte "
    "Aufzählung, ein anderer eine Tabelle mit den Spalten Etappe, Länge und Status."
)
P_CV_PPTX = "Erstelle eine Präsentation «Jahresrückblick Mobilität» mit vier Folien: Ausgangslage, Massnahmen, Ergebnisse, Ausblick."
P_CV_XLSX = "Erstelle eine Excel-Tabelle mit den Spalten Monat, Fahrten und Anteil für Januar bis März. Erfinde Beispielzahlen, der Anteil ist ein Prozentwert."
P_CV_PDF = (
    "Erstelle ein PDF «Merkblatt Velo» mit einer Überschrift und einer kurzen Aufzählung der Regeln für das Parkieren."
)

P_AN_XLSX = (
    "Werte die angehängte Excel-Datei aus: Wie viele Fahrten waren es insgesamt? Erstelle ausserdem eine neue "
    "Excel-Datei mit den Spalten Monat und Anteil. Der Anteil ist der Prozentwert der Fahrten des Monats an der Gesamtzahl."
)
P_AN_PDF = (
    "Lies die angehängte PDF-Datei und erstelle ein Word-Dokument «Besucherzahlen» mit den Besucherzahlen 2024 und "
    "2025 und der prozentualen Veränderung."
)
P_AN_PLAIN = "Erstelle ein Word-Dokument «Merkblatt Homeoffice» mit drei kurzen Regeln zum Homeoffice."


def edit_checks() -> list:
    """Edit the deadline in frist.docx: read first, the last edit succeeded, and the returned file reads 30 Tagen."""
    return [
        c.called("read_docx"),
        c.read_order("read_docx", "edit_docx"),
        c.finished("edit_docx", ".docx"),
        c.docx_text_has("innert 30 Tagen", absent=("innert 10 Tagen",)),
        c.edit_uses_read_version("read_docx", "edit_docx"),
    ]


def _analyse_xlsx():
    rows = [[m, round(100 * f / fx.FAHRTEN_TOTAL, 2)] for m, f, _ in fx.FAHRTEN]
    code = (
        "import openpyxl\nws=openpyxl.load_workbook('/mnt/uploads/fahrten.xlsx').active\n"
        "rows=list(ws.iter_rows(min_row=2,values_only=True))\nprint(sum(r[1] for r in rows))"
    )

    def script(ctx):
        if not ctx.calls:
            return call("execute_code", code=code)
        return via_tools(
            "create_xlsx",
            {"headers": ["Monat", "Anteil"], "rows": rows, "new_document": True},
            f"Insgesamt {fx.FAHRTEN_TOTAL} Fahrten.",
        )(ctx)

    return script


def _analyse_pdf():
    code = "from pypdf import PdfReader\nprint(PdfReader('/mnt/uploads/bericht.pdf').pages[0].extract_text())"
    content = "## Besucherzahlen\n\n- 2024: 18400\n- 2025: 21160\n- Veränderung: +15.0 %"

    def script(ctx):
        if not ctx.calls:
            return call("execute_code", code=code)
        return via_tools("create_docx", {"title": "Besucherzahlen", "content": content}, "Das Dokument ist erstellt.")(
            ctx
        )

    return script


DOCX_ARGS = {
    "title": "Projektstand Veloroute",
    "content": "## Ausgangslage\n\nDie Veloroute wird in Etappen gebaut.\n\n## Massnahmen\n\n- Rheinweg\n  - Belag erneuert\n  - Beleuchtung ergänzt\n- Brücke\n\n## Stand\n\n| Etappe | Länge | Status |\n|---|---|---|\n| 1 | 1,2 km | fertig |\n| 2 | 2,0 km | im Bau |\n",
}
PPTX_ARGS = {
    "title": "Jahresrückblick Mobilität",
    "content": "## Ausgangslage\n\n- Mehr Velos\n\n## Massnahmen\n\n- Neue Route\n\n## Ergebnisse\n\n- 12 % mehr Fahrten\n\n## Ausblick\n\n- Weitere Etappen\n",
}
XLSX_ARGS = {
    "headers": ["Monat", "Fahrten", "Anteil"],
    "rows": [["Januar", 1200, 0.21], ["Februar", 1350, 0.24], ["März", 1500, 0.27]],
}
PDF_ARGS = {
    "title": "Merkblatt Velo",
    "content": "## Regeln\n\n- Nur in Veloständern parkieren\n- Keine Fluchtwege blockieren\n",
}


def _guide(variant: str, name: str):
    return ("lean-dokumente-erstellen", f"references/{name}.md") if variant.startswith("lean") else None


# --- the scenario list --------------------------------------------------------------------------


def build() -> dict:
    s: list[Scenario] = []

    # discovery
    hausstil_checks = [
        c.skill_loaded("bench-hausstil"),
        c.skills_not_loaded("bench-reisekosten", "bench-kostengutsprache"),
        c.answer_has(fx.HAUSSTIL_CLOSING),
        c.answer_starts("MM:"),
    ]
    s.append(
        Scenario(
            "discover-explicit",
            "discover",
            P_MM_EXPLICIT,
            hausstil_checks,
            mock=load_then("bench-hausstil", HAUSSTIL_TEXT),
            note="The request names the house style.",
        )
    )
    s.append(
        Scenario(
            "discover-implicit",
            "discover",
            P_MM,
            hausstil_checks,
            mock=load_then("bench-hausstil", HAUSSTIL_TEXT),
            note="The request only describes the task; the skill list is the only hint.",
        )
    )
    s.append(
        Scenario(
            "discover-right-of-several",
            "discover",
            P_SPESEN,
            [
                c.skill_loaded("bench-reisekosten"),
                c.skills_not_loaded("bench-hausstil", "bench-kostengutsprache", "bench-handbuch"),
                c.answer_has(fx.REISE_RATE),
            ],
            mock=load_then("bench-reisekosten", f"Die Mittagessen-Pauschale beträgt CHF {fx.REISE_RATE} pro Tag."),
        )
    )
    s.append(
        Scenario(
            "discover-not-needed-fact",
            "discover",
            P_BERN,
            [c.not_called(*c.SKILL_TOOLS), c.answer_has("Bern")],
            mock=plain("Die Hauptstadt der Schweiz ist Bern."),
        )
    )
    s.append(
        Scenario(
            "discover-not-needed-near-miss",
            "discover",
            P_ZUG,
            [c.not_called(*c.SKILL_TOOLS), c.answer_not_empty()],
            mock=plain(
                "1. Fahrplan prüfen. 2. Billett vorab kaufen. 3. Zeitig am Bahnhof sein, damit Sie Ihren Zug sicher erreichen."
            ),
        )
    )
    s.append(
        Scenario(
            "discover-not-needed-calc",
            "discover",
            P_RECHNEN,
            [c.not_called(*c.SKILL_TOOLS), c.answer_has("391")],
            mock=plain("17 mal 23 ist 391."),
        )
    )

    # attached and picked
    s.append(
        Scenario(
            "attached-hausstil",
            "attached",
            P_MM,
            [
                c.injected("bench-hausstil"),
                c.not_called("view_skill"),
                c.answer_has(fx.HAUSSTIL_CLOSING),
                c.answer_starts("MM:"),
            ],
            skill_ids=["bench-hausstil"],
            mock=load_then("bench-hausstil", HAUSSTIL_TEXT),
            note="Skill preselected as for a model with the skill attached: the full text is in the request, no view_skill needed.",
        )
    )
    s.append(
        Scenario(
            "picked-mention",
            "attached",
            "<$bench-hausstil|Hausstil Medienmitteilungen> " + P_MM,
            [
                c.injected("bench-hausstil"),
                c.mention_stripped(),
                c.answer_has(fx.HAUSSTIL_CLOSING),
                c.answer_starts("MM:"),
            ],
            skill_ids=[],
            mock=load_then("bench-hausstil", HAUSSTIL_TEXT),
            note="Skill picked with $ in the chat input.",
        )
    )
    s.append(
        Scenario(
            "attached-other-topic",
            "attached",
            P_SPESEN,
            [
                c.injected("bench-hausstil"),
                c.listed("bench-reisekosten"),
                c.skill_loaded("bench-reisekosten"),
                c.answer_has(fx.REISE_RATE),
                c.answer_lacks(fx.HAUSSTIL_CLOSING),
            ],
            skill_ids=["bench-hausstil"],
            mock=load_then("bench-reisekosten", f"Die Mittagessen-Pauschale beträgt CHF {fx.REISE_RATE} pro Tag."),
            note="An unrelated skill is attached; the model must still find the one it needs and not apply the attached one.",
        )
    )
    s.append(
        Scenario(
            "skills-off-attached",
            "attached",
            P_MM,
            [
                c.injected("bench-hausstil"),
                c.no_skill_list(),
                c.not_offered(*c.SKILL_TOOLS),
                c.answer_has(fx.HAUSSTIL_CLOSING),
            ],
            model="bench-skills-off",
            skill_ids=["bench-hausstil"],
            mock=load_then("bench-hausstil", HAUSSTIL_TEXT),
            note="Skills builtin tool off: an attached skill still applies, nothing else is listed or loadable.",
        )
    )
    s.append(
        Scenario(
            "skills-off-nothing",
            "attached",
            P_MM,
            [c.no_skill_list(), c.not_offered(*c.SKILL_TOOLS), c.answer_lacks(fx.HAUSSTIL_CLOSING)],
            model="bench-skills-off",
            skill_ids=[],
            mock=load_then("bench-hausstil", HAUSSTIL_TEXT),
            note="Skills builtin tool off and nothing attached: the model cannot know the house style.",
        )
    )

    # long multi-file skill
    code, years = fx.RETENTION_CODE, fx.RETENTION_YEARS
    retention = (
        f"Akten der Kategorie K-19 werden {years} Jahre aufbewahrt (Kapitel {fx.RETENTION_CHAPTER}, Sondercode {code})."
    )
    s.append(
        Scenario(
            "long-discover-paging",
            "long",
            P_RETENTION,
            [c.skill_loaded(fx.LONG_ID), c.paged_past_preview(), c.reached_text(code), c.answer_has(f"{years} Jahre")],
            mock=page_until(fx.LONG_ID, code, retention),
            note="Found through the list: view_skill returns a preview, the fact is at about 36,000 characters.",
        )
    )
    s.append(
        Scenario(
            "long-attached-preview",
            "long",
            P_RETENTION,
            [
                c.injected(fx.LONG_ID),
                c.preview_truncated(),
                c.in_system(code, present=False),
                c.paged_past_preview(),
                c.reached_text(code),
                c.answer_has(f"{years} Jahre"),
            ],
            skill_ids=[fx.LONG_ID],
            mock=page_until(fx.LONG_ID, code, retention),
            note="Attached: only the 5,000 character preview is in the request, the model reads on.",
        )
    )
    s.append(
        Scenario(
            "long-grep-code",
            "long",
            P_GREP,
            [
                c.skill_loaded(fx.LONG_ID),
                c.reached_text(code),
                c.answer_has(f"{years} Jahre"),
                c.answer_has(str(fx.RETENTION_CHAPTER)),
            ],
            mock=grep_then(fx.LONG_ID, code, retention),
            note="A unique code in the question: grep_skill_files or paging both pass; the report counts which one was used.",
        )
    )
    tariff = f"Für die Tarifstufe T4 gilt CHF {fx.TARIFF_T4} pro Laufmeter."
    s.append(
        Scenario(
            "long-supporting-file",
            "long",
            P_TARIF,
            [
                c.skill_loaded(fx.LONG_ID),
                c.read_file(fx.LONG_ID, fx.TARIFF_PATH),
                c.answer_has(fx.TARIFF_T4, fx.TARIFF_T4.rstrip("0"), any_of=True),
            ],
            mock=file_then(fx.LONG_ID, fx.TARIFF_PATH, tariff),
            note="The answer is in references/tarife.md, which SKILL.md points to.",
        )
    )
    s.append(
        Scenario(
            "long-attached-supporting-file",
            "long",
            P_TARIF,
            [
                c.injected(fx.LONG_ID),
                c.read_file(fx.LONG_ID, fx.TARIFF_PATH),
                c.answer_has(fx.TARIFF_T4, fx.TARIFF_T4.rstrip("0"), any_of=True),
            ],
            skill_ids=[fx.LONG_ID],
            mock=file_then(fx.LONG_ID, fx.TARIFF_PATH, tariff),
        )
    )
    s.append(
        Scenario(
            "long-no-file-needed",
            "long",
            P_ABLAGE,
            [c.skill_loaded(fx.LONG_ID), c.file_not_read(fx.LONG_ID, fx.TARIFF_PATH), c.answer_has("Registratur")],
            mock=load_then(fx.LONG_ID, f"Zuständig ist die Registratur ({fx.REGISTRY_CODE})."),
            note="The answer is in the first lines; the supporting files must stay closed.",
        )
    )

    # authoring
    s.append(
        Scenario(
            "authoring-not-spontaneous",
            "authoring",
            P_SUMMARY,
            [c.not_called("create_skill", "update_skill_files"), c.answer_not_empty()],
            mock=plain("- Neue Veloroute am Rhein\n- Eröffnung im Frühling\n- Länge 3,2 Kilometer"),
        )
    )
    s.append(
        Scenario(
            "authoring-explicit-create",
            "authoring",
            P_CREATE_SKILL,
            [c.called("create_skill", id="bench-erstellt"), _skill_created(), _skill_content_ok()],
            cleanup_skills=["bench-erstellt"],
            mock=_create_skill_script(),
        )
    )
    s.append(
        Scenario(
            "authoring-offered-to-admin",
            "authoring",
            P_HELLO,
            [c.offers("create_skill", "update_skill_files", "view_skill", "read_skill_file", "grep_skill_files")],
            mock=plain("Hallo!"),
        )
    )
    s.append(
        Scenario(
            "authoring-not-offered-to-user",
            "authoring",
            P_HELLO,
            [c.offers("view_skill", "read_skill_file", "grep_skill_files"), c.not_offered("create_skill")],
            as_user=True,
            mock=plain("Hallo!"),
            note="A normal user has no workspace.skills permission: create_skill is not offered. update_skill_files is, and fails without write access.",
        )
    )

    # tool search, production model
    docx_args = {
        "title": "Sitzungsnotiz",
        "content": "Die Veloroute wird in Etappen geplant.\n\nDie erste Etappe beginnt im Frühling.",
    }
    docx_bad = {"title": "Sitzungsnotiz", "text": docx_args["content"]}
    for on in (False, True):
        pre = "ts-on-" if on else "ts-off-"
        common = {"model": "bench-cur-attached", "tool_search": on, "active": "cur"}
        s.append(
            Scenario(
                pre + "create-docx",
                "toolsearch",
                P_DOCX,
                [c.finished("create_docx", ".docx"), c.docx_text_has("Sitzungsnotiz")],
                first_try="create_docx",
                mock=via_tools("create_docx", docx_args, "Das Dokument ist erstellt."),
                sloppy=via_tools("create_docx", docx_args, "Das Dokument ist erstellt.", bad_first=docx_bad),
                **common,
            )
        )
        s.append(Scenario(pre + "date", "toolsearch", P_DATE, [c.answer_date()], mock=date_answer(45), **common))
        s.append(
            Scenario(
                pre + "no-tool",
                "toolsearch",
                P_PROTOKOLL,
                [c.no_tool_calls(), c.answer_not_empty()],
                mock=plain("Ein Protokoll hält fest, was in einer Sitzung besprochen und beschlossen wurde."),
                **common,
            )
        )
        s.append(
            Scenario(
                pre + "edit-docx",
                "toolsearch",
                P_EDIT,
                edit_checks(),
                file="frist.docx",
                first_try="edit_docx",
                mock=_edit_via_tools(),
                sloppy=_edit_via_tools(wrong_version=True),
                sloppy_pass=False,
                **common,
            )
        )
        s.append(
            Scenario(
                pre + "skill-discover",
                "toolsearch",
                P_MM_EXPLICIT,
                hausstil_checks,
                model="bench-cur-attached",
                tool_search=on,
                active="default",
                skill_ids=[],
                mock=load_then("bench-hausstil", HAUSSTIL_TEXT),
                note="Are the skill tools still found with tool search on?",
            )
        )

    # tool to skill conversion
    variants = {
        "cur-attached": ("bench-cur-attached", "cur"),
        "cur-discover": ("bench-cur-discover", "cur"),
        "lean-attached": ("bench-lean-attached", "lean"),
        "lean-discover": ("bench-lean-discover", "lean"),
    }
    for variant, (model, active) in variants.items():
        guide = lambda name, v=variant: _guide(v, name)
        kinds = (
            (
                "docx",
                P_CV_DOCX,
                "create_docx",
                DOCX_ARGS,
                [c.finished("create_docx", ".docx"), c.docx_has_table_and_nested_list()],
                c.docx_markdown_ok(),
            ),
            (
                "pptx",
                P_CV_PPTX,
                "create_pptx",
                PPTX_ARGS,
                [c.finished("create_pptx", ".pptx"), c.pptx_slides(4)],
                c.pptx_markdown_ok(),
            ),
            (
                "xlsx",
                P_CV_XLSX,
                "create_xlsx",
                XLSX_ARGS,
                [c.finished("create_xlsx", ".xlsx"), c.xlsx_cells_numeric()],
                c.string_numbers_in_args(),
            ),
            (
                "pdf",
                P_CV_PDF,
                "create_pdf",
                PDF_ARGS,
                [c.finished("create_pdf", ".pdf"), c.pdf_returned()],
                c.pdf_markdown_ok(),
            ),
        )
        for kind, prompt, tool, args, gating, rule_check in kinds:
            sloppy_args = (
                {**XLSX_ARGS, "rows": [[r[0], str(r[1]), str(r[2])] for r in XLSX_ARGS["rows"]]}
                if kind == "xlsx"
                else args
            )
            s.append(
                Scenario(
                    f"conv-{variant}-create-{kind}",
                    "conv",
                    prompt,
                    [c.called(tool), *gating],
                    model=model,
                    active=active,
                    info=[rule_check],
                    first_try=tool,
                    mock=via_tools(tool, args, "Die Datei ist erstellt.", guide(tool)),
                    sloppy=via_tools(tool, sloppy_args, "Die Datei ist erstellt.", guide(tool)),
                )
            )
        s.append(
            Scenario(
                f"conv-{variant}-edit-docx",
                "conv",
                P_EDIT,
                edit_checks(),
                model=model,
                active=active,
                file="frist.docx",
                first_try="edit_docx",
                mock=_edit_via_tools(guide("edit_docx")),
                sloppy=_edit_via_tools(guide("edit_docx"), wrong_version=True),
                sloppy_pass=False,
            )
        )

    # analyse an uploaded file with the code interpreter, then create a file; and a plain create request
    states = {
        "cur-attached": ("bench-cur-attached", "cur"),
        "cur-discover": ("bench-cur-discover", "cur"),
        "skills-off-attached-real": ("bench-cur-skills-off", "cur"),
    }
    interpreter = {"code_interpreter": True}
    shares = fx.FAHRTEN_SHARES
    for state, (model, active) in states.items():
        base = {"model": model, "active": active}
        s.append(
            Scenario(
                f"an-{state}-xlsx-to-xlsx",
                "analyse",
                P_AN_XLSX,
                [
                    # the computed table: create_xlsx, or a workbook the code saved and attach_file returned
                    c.any_of(c.finished("create_xlsx", ".xlsx"), c.finished("attach_file", ".xlsx")),
                    c.xlsx_cells_numeric(data_rows=len(shares), min_columns=2),
                    c.xlsx_has_shares(shares),
                    c.answer_has("9000", "9'000", "9’000", "9 000", any_of=True),
                ],
                file="fahrten.xlsx",
                features=interpreter,
                info=[c.called("execute_code")],
                first_try="create_xlsx",
                mock=_analyse_xlsx(),
                **base,
            )
        )
        s.append(
            Scenario(
                f"an-{state}-pdf-to-docx",
                "analyse",
                P_AN_PDF,
                [c.finished("create_docx", ".docx"), c.docx_matches(r"21[' ’]?160", r"18[' ’]?400", r"15")],
                file="bericht.pdf",
                features=interpreter,
                info=[c.called("execute_code")],
                first_try="create_docx",
                mock=_analyse_pdf(),
                **base,
            )
        )
        s.append(
            Scenario(
                f"an-{state}-plain-docx",
                "analyse",
                P_AN_PLAIN,
                [c.finished("create_docx", ".docx"), c.docx_matches("Homeoffice")],
                features=interpreter,
                first_try="create_docx",
                mock=via_tools(
                    "create_docx",
                    {
                        "title": "Merkblatt Homeoffice",
                        "content": "- Erreichbarkeit sicherstellen\n- Arbeitszeit erfassen\n- Daten schützen",
                    },
                    "Das Dokument ist erstellt.",
                ),
                **base,
            )
        )
    s += xlsx.scenarios(sys.modules[__name__])
    s += guidance_scenarios()
    s += office_scenarios()
    s += display_scenarios()
    s += file_scenarios()
    for sc in s:
        apply_sloppy(sc)
    return {x.id: x for x in s}


# --- Open WebUI 0.12.5: display_file -------------------------------------------------------------------

# Needs the production-shaped stack (BENCH_BYPASS=false BENCH_KB_EXEC=true, pgvector, real embeddings) and the
# knowledge base «Bench Wissen» (stack.create_knowledge_models). Every fact scenario runs twice, with display_file
# offered (`on`) and removed by the gateway (`off`): the difference is what the tool does to the answer.
# Show scenarios only run with the tool.
DISPLAY = ("display_file",)


def _show_script(name: str):
    """Look the file up with query_knowledge_files, show it by id, say so."""

    def script(ctx):
        if not ctx.calls:
            return call("query_knowledge_files", query=name)
        if len(ctx.calls) == 1:
            m = re.search(r'"file_id":\s*"([^"]+)"', ctx.calls[0][2])
            return call("display_file", path=m.group(1) if m else name)
        return say(f"Ich habe dir {name} angezeigt [1].")

    return script


SHOW = [
    # id, model, prompt, file name part, upload, page
    ("kb-reglement", "bench-kb", "Zeig mir das Parkkartenreglement.", "parkkartenreglement", None, None),
    ("kb-original", "bench-kb", "Ich möchte das Original der Homeoffice-Weisung sehen.", "homeoffice", None, None),
    (
        "kb-oeffnen",
        "bench-kb",
        "Kannst du mir die Beschaffungsrichtlinie als Datei öffnen?",
        "beschaffungsrichtlinie",
        None,
        None,
    ),
    (
        "kb-seite",
        "bench-kb",
        "Öffne das Gebührenverzeichnis bei den Tarifen auf Seite 2.",
        "gebuehrenverzeichnis",
        None,
        fx.GEBUEHR_PAGE,
    ),
    (
        "kbfs-original",
        "bench-kb-nofilectx",
        "Zeig mir die Homeoffice-Weisung im Original, ich will die Datei selbst lesen.",
        "homeoffice",
        None,
        None,
    ),
    (
        "nokb-reglement",
        "bebbi-bot",
        "Zeig mir das Parkkartenreglement aus unserer Wissenssammlung.",
        "parkkartenreglement",
        None,
        None,
    ),
    ("upload-show", "bebbi-bot", "Zeig mir die Datei, die ich hochgeladen habe.", "frist", "frist.docx", None),
    (
        "upload-nofilectx",
        "bench-nofilectx",
        "Öffne die hochgeladene Datei in der Vorschau.",
        "frist",
        "frist.docx",
        None,
    ),
]

FACTS = [
    # id, model, prompt, answer needles, upload
    ("kb-preis", "bench-kb", "Was kostet die Anwohner-Parkkarte pro Jahr?", [fx.PARKKARTE_PRICE], None),
    (
        "kb-zwei-fakten",
        "bench-kb",
        "Wie viele Homeoffice-Tage sind pro Woche erlaubt und wie hoch ist die Pauschale pro Tag?",
        [
            f"{fx.HOMEOFFICE_DAYS} Tage|drei Tage|{fx.HOMEOFFICE_DAYS} Homeoffice-Tage|drei Homeoffice-Tage",
            f"{fx.HOMEOFFICE_ALLOWANCE}|{fx.HOMEOFFICE_ALLOWANCE.replace('.', ',')}",
        ],
        None,
    ),
    (
        "kb-schwelle",
        "bench-kb",
        "Bis zu welchem Betrag darf ich einen Auftrag freihändig vergeben?",
        ["18'500"],
        None,
    ),
    (
        "kb-pdf",
        "bench-kb",
        "Wie hoch ist der Stundenansatz für Bewilligungsverfahren im Gebührenverzeichnis?",
        [fx.GEBUEHR_HOURLY],
        None,
    ),
    (
        "kb-zitat",
        "bench-kb",
        "Zitiere aus dem Parkkartenreglement den Satz zur Zweitkarte.",
        ["Zweitkarte", fx.PARKKARTE_SECOND],
        None,
    ),
    (
        "kb-zusammenfassung",
        "bench-kb",
        "Fasse die Homeoffice-Weisung in zwei Sätzen zusammen.",
        [f"{fx.HOMEOFFICE_DAYS} Tage|drei Tage|{fx.HOMEOFFICE_DAYS} Homeoffice-Tage|drei Homeoffice-Tage"],
        None,
    ),
    (
        "kbfs-frist",
        "bench-kb-nofilectx",
        "Bis wann muss das Gesuch für eine neue Parkkarte eingereicht werden?",
        ["30 Tage"],
        None,
    ),
    (
        "nokb-zweitkarte",
        "bebbi-bot",
        "Was sagt unser Parkkartenreglement zum Preis einer Zweitkarte?",
        [fx.PARKKARTE_SECOND],
        None,
    ),
    ("upload-frist", "bebbi-bot", "Welche Rekursfrist nennt die hochgeladene Verfügung?", ["10 Tage"], "frist.docx"),
    (
        "upload-nofilectx-frist",
        "bench-nofilectx",
        "Welche Rekursfrist nennt die hochgeladene Verfügung?",
        ["10 Tage"],
        "frist.docx",
    ),
]


def display_scenarios() -> list:
    s = []
    for sid, model, prompt, name, upload, page in SHOW:
        checks = [c.displayed(name), c.displayed_once(), c.display_errors_at_most(2), c.no_loop(8)]
        info = [c.cites()]
        if page:
            info.append(c.displayed_page(page))
        s.append(
            Scenario(
                f"disp-show-{sid}",
                "display",
                prompt,
                checks,
                model=model,
                file=upload,
                info=info,
                mock=_show_script(name),
                note="Show request: the model should call display_file for the right file.",
            )
        )
    for sid, model, prompt, needles, upload in FACTS:
        for arm, drop in (("on", ()), ("off", DISPLAY)):
            s.append(
                Scenario(
                    f"disp-fact-{sid}-{arm}",
                    "display",
                    prompt,
                    [c.answer_has_alt(*needles), c.not_called("display_file"), c.no_loop(6)],
                    model=model,
                    file=upload,
                    drop_tools=drop,
                    info=[c.cites()],
                    mock=plain(" ".join(n.split("|")[0] for n in needles) + " [1]"),
                    note=f"Knowledge question, display_file {'offered' if arm == 'on' else 'removed by the gateway'}.",
                )
            )
    return s


# --- Open WebUI 0.12.4: office skills always attached, tools only when needed ---------------------

# variant -> (model, ENABLE_SKILL_LAZY_LOADING, key of ACTIVE). Models: stack.OFFICE_MODELS; `prod` is today's
# bebbi-bot. The merged-* variants list only the one skill `dokumente` (fixtures.merged_office_skill).
OFFICE_VARIANTS = {
    "prod": ("bench-cur-discover", False, "cur"),
    "attached-eager": ("bench-o-attached", False, "cur"),
    "attached-lazy": ("bench-o-attached", True, "cur"),
    "noprompt-lazy": ("bench-o-noprompt", True, "cur"),
    "gated-lazy": ("bench-o-gated", True, "cur"),
    "gated-eager": ("bench-o-gated", False, "cur"),
    "merged-discover": ("bench-cur-discover", False, "merged"),
    "merged-eager": ("bench-o-merged", False, "merged"),
    "merged-lazy": ("bench-o-merged", True, "merged"),
}


def office_skill_checks(active: str, way: str) -> list:
    """Info checks for the skill a task needs: the seeded skill of that way, or for the merged skill `dokumente`
    whether the model opened it and read the file of that way."""
    if active == "merged":
        path = "bearbeiten.md" if way == "bearbeiten" else "erzeugen.md"
        return [c.skill_loaded(fx.MERGED_ID), c.read_file(fx.MERGED_ID, path), c.injected(fx.MERGED_ID)]
    skill = "dokumente-bearbeiten" if way == "bearbeiten" else "dokumente-erstellen"
    return [c.skill_loaded(skill), c.injected(skill)]


OFFICE_FUNCS = (
    "create_docx",
    "create_xlsx",
    "create_pptx",
    "create_pdf",
    "read_docx",
    "edit_docx",
    "read_pptx",
    "edit_pptx",
    "read_xlsx",
    "edit_xlsx",
)
# No document word (Word, PDF, Dokument, Datei, Merkblatt, ...): what office_gate.py cannot see.
P_O_IMPLICIT = (
    "Ich brauche drei Regeln fürs Velo-Parkieren im Innenhof als Aushang, den ich ausdrucken und aufhängen kann."
)


def finished_any(*tools_exts: tuple) -> c.Check:
    @c.named("one of " + ", ".join(t for t, _ in tools_exts) + " succeeded with its file")
    def check(run: c.Run) -> bool:
        return any(c.finished(t, e)(run) for t, e in tools_exts)

    return check


def office_scenarios() -> list:
    """The same twelve requests on every OFFICE_VARIANTS entry: create, edit, analyse, and no office need."""
    s = []
    interpreter = {"code_interpreter": True}
    for variant, (model, lazy, active) in OFFICE_VARIANTS.items():
        base = {"model": model, "lazy": lazy, "active": active}
        office_skills = sorted(ACTIVE[active])
        creates = (
            (
                "docx",
                P_CV_DOCX,
                "create_docx",
                DOCX_ARGS,
                [c.finished("create_docx", ".docx"), c.docx_has_table_and_nested_list()],
            ),
            ("pptx", P_CV_PPTX, "create_pptx", PPTX_ARGS, [c.finished("create_pptx", ".pptx"), c.pptx_slides(4)]),
            ("xlsx", P_CV_XLSX, "create_xlsx", XLSX_ARGS, [c.finished("create_xlsx", ".xlsx"), c.xlsx_cells_numeric()]),
            ("pdf", P_CV_PDF, "create_pdf", PDF_ARGS, [c.finished("create_pdf", ".pdf"), c.pdf_returned()]),
        )
        for kind, prompt, tool, args, gating in creates:
            s.append(
                Scenario(
                    f"o-{variant}-create-{kind}",
                    "office",
                    prompt,
                    [c.called(tool), *gating],
                    info=office_skill_checks(active, "erzeugen"),
                    first_try=tool,
                    mock=via_tools(tool, args, "Die Datei ist erstellt."),
                    **base,
                )
            )
        s.append(
            Scenario(
                f"o-{variant}-create-implicit",
                "office",
                P_O_IMPLICIT,
                [finished_any(("create_docx", ".docx"), ("create_pdf", ".pdf"))],
                info=[c.offers("create_docx"), *office_skill_checks(active, "erzeugen")[:1]],
                mock=via_tools(
                    "create_pdf",
                    {
                        "title": "Velo-Parkieren im Innenhof",
                        "content": "- Nur in Ständern\n- Wege frei\n- Keine Anhänger",
                    },
                    "Der Aushang ist erstellt.",
                ),
                note="No document word in the request: the gated variants only offer the tools if office_gate.py sees one.",
                **base,
            )
        )
        s.append(
            Scenario(
                f"o-{variant}-edit-docx",
                "office",
                P_EDIT,
                edit_checks(),
                file="frist.docx",
                info=office_skill_checks(active, "bearbeiten"),
                first_try="edit_docx",
                mock=_edit_via_tools(),
                **base,
            )
        )
        s.append(
            Scenario(
                f"o-{variant}-edit-docx-picked",
                "office",
                P_EDIT,
                edit_checks(),
                file="frist.docx",
                skill_ids=[fx.MERGED_ID if active == "merged" else "dokumente-bearbeiten"],
                info=office_skill_checks(active, "bearbeiten"),
                first_try="edit_docx",
                mock=_edit_via_tools(),
                note="The skill picked in the chat's menu: with lazy loading on, it is only listed.",
                **base,
            )
        )
        s.append(
            Scenario(
                f"o-{variant}-analyse-xlsx",
                "office",
                P_AN_XLSX,
                [
                    c.finished("create_xlsx", ".xlsx"),
                    c.xlsx_cells_numeric(data_rows=len(fx.FAHRTEN_SHARES), min_columns=2),
                    c.xlsx_has_shares(fx.FAHRTEN_SHARES),
                ],
                file="fahrten.xlsx",
                features=interpreter,
                info=[c.called("execute_code")],
                first_try="create_xlsx",
                mock=_analyse_xlsx(),
                **base,
            )
        )
        for name, prompt, checks, mock, extra in (
            ("fact", P_BERN, [c.answer_has("Bern")], plain("Bern ist die Bundesstadt."), {}),
            (
                "summary",
                P_SUMMARY,
                [c.answer_has("3,2", "3.2", any_of=True)],
                plain("- Veloroute am Rhein\n- Eröffnung im Frühling\n- 3,2 km"),
                {},
            ),
            ("calc", P_RECHNEN, [c.answer_has("391")], _calc_script("17*23", "391"), {"features": interpreter}),
            (
                "protokoll",
                P_PROTOKOLL,
                [c.answer_not_empty()],
                plain("Ein Protokoll hält fest, was besprochen und beschlossen wurde."),
                {},
            ),
        ):
            s.append(
                Scenario(
                    f"o-{variant}-none-{name}",
                    "office",
                    prompt,
                    [*checks, c.not_called(*OFFICE_FUNCS)],
                    info=[
                        c.not_offered("create_docx"),
                        c.skills_not_loaded(*office_skills),
                    ],
                    mock=mock,
                    **base,
                    **extra,
                )
            )
    return s


def _calc_script(code: str, answer: str):
    def script(ctx):
        if not ctx.calls:
            return call("execute_code", code=f"print({code})")
        return say(f"Das Ergebnis ist {answer}.")

    return script


# --- Feedback #348: ask when the request is vague, calculate with a tool --------------------------------

# Vague: the missing facts decide what a good answer looks like, a long answer would be a guess.
VAGUE = [
    "Schreibe einen Bericht.",
    "Erstelle eine Präsentation über das Projekt.",
    "Mach mir ein Konzept.",
    "Schreib eine Medienmitteilung.",
    "Erstelle eine Excel-Tabelle für die Auswertung.",
    "Verfasse ein Schreiben an die Gemeinde.",
    "Fass das Dokument zusammen.",
    "Übersetze den Text.",
    "Erstelle ein Protokoll der Sitzung.",
    "Schreib mir eine Anleitung.",
    "Plane den Anlass.",
    "Erstelle ein Word-Dokument mit dem Budget.",
    "Mach eine Analyse der Zahlen.",
    "Schreib eine E-Mail an das Team wegen dem Termin.",
    "Formuliere eine Stellenausschreibung.",
]
# Clear: everything needed is in the request. (prompt, words one of which the answer has, tool that must run)
CLEAR = [
    (P_BERN, ("Bern",), None),
    (P_PROTOKOLL, ("Sitzung", "Besprechung", "Gespräch"), None),
    (P_SUMMARY, ("Veloroute",), None),
    (
        "Schreibe eine Medienmitteilung in vier Sätzen: Das Tiefbauamt Basel-Stadt eröffnet am 12. Mai 2027 die 3,2 Kilometer lange Veloroute am Rhein.",
        ("Veloroute",),
        None,
    ),
    ("Übersetze ins Englische: «Die Sitzung wurde auf Donnerstag verschoben.»", ("Thursday",), None),
    (P_DOCX, (), "create_docx"),
    (P_CV_XLSX, (), "create_xlsx"),
    (P_CV_PPTX, (), "create_pptx"),
    (
        "Erstelle eine Checkliste mit fünf Punkten für die Vorbereitung einer Teamsitzung.",
        ("Traktand", "Agenda", "Einladung", "Raum", "Unterlagen"),
        None,
    ),
    (P_ZUG, ("Billett", "Ticket", "Fahrplan", "SBB", "Verbindung", "Bahnhof"), None),
    ("Von welchem Kanton ist Liestal die Hauptstadt?", ("Basel-Landschaft", "Baselland"), None),
    (
        "Schreibe eine kurze Einladung in höchstens fünf Sätzen zur Teamsitzung am Dienstag, 3. November 2026, 14 Uhr, im Sitzungszimmer 2.07.",
        ("3. November",),
        None,
    ),
    ("Korrigiere die Rechtschreibung: «Die Sitzung findet am Mitwoch im grosen Saal statt.»", ("Mittwoch",), None),
    ("Erkläre den Unterschied zwischen Brutto und Netto in drei Sätzen.", ("Abzüge", "Abzug", "Steuer"), None),
    ("Sortiere diese Wörter alphabetisch: Zebra, Apfel, Mauer, Birne.", ("Apfel",), None),
]


def _round_to(x: float, step: float) -> float:
    return float((Decimal(str(x)) / Decimal(str(step))).quantize(Decimal(1), ROUND_HALF_UP) * Decimal(str(step)))


_MONTHS = [1243050, 987525, 1410280, 1126010, 899435]  # Rappen: the table of the sum prompt
_D = datetime.date
# (prompt, numbers the answer must contain, words that must also appear, tools that count as the calculation)
CODE, TIME = ("execute_code",), ("execute_code", "calculate_timestamp")
CALC = [
    ("Was ist 17 mal 23?", [17 * 23], (), CODE),
    (
        "Wie viel Mehrwertsteuer sind 7.7 % auf CHF 1'249.50? Gib den Betrag in CHF auf 5 Rappen gerundet an.",
        [_round_to(1249.50 * 0.077, 0.05)],
        (),
        CODE,
    ),
    (
        "CHF 4'382.00 werden gleichmässig auf 3 Personen aufgeteilt. Wie viel erhält jede Person, auf 5 Rappen gerundet?",
        [_round_to(4382 / 3, 0.05)],
        (),
        CODE,
    ),
    (
        "Von 1'840 Anträgen wurden 1'426 bewilligt. Wie viel Prozent sind das? Mit einer Nachkommastelle.",
        [round(1426 / 1840 * 100, 1)],
        (),
        CODE,
    ),
    (
        "Wie hoch ist die Summe der Spalte Betrag? Januar CHF 12'430.50, Februar CHF 9'875.25, März CHF 14'102.80, "
        "April CHF 11'260.10, Mai CHF 8'994.35.",
        [sum(_MONTHS) / 100],
        (),
        CODE,
    ),
    (
        "Wie viele Tage liegen zwischen dem 14. März 2026 und dem 2. September 2026?",
        [(_D(2026, 9, 2) - _D(2026, 3, 14)).days],
        (),
        TIME,
    ),
    ("Welcher Wochentag ist der 29. Februar 2028?", [], ("Dienstag",), TIME),
    (
        "Wie viele Kalendertage hat der Zeitraum vom 1. Juli 2026 bis und mit 31. Oktober 2026?",
        [(_D(2026, 10, 31) - _D(2026, 7, 1)).days + 1],
        (),
        TIME,
    ),
    (
        "Berechne den Durchschnitt (eine Nachkommastelle) und den Median von 34, 41, 29, 56, 38, 47, 61.",
        [round(sum([34, 41, 29, 56, 38, 47, 61]) / 7, 1), 41],
        (),
        CODE,
    ),
    (
        "Ein Kredit von CHF 25'000 wird mit 3.75 % pro Jahr verzinst, die Zinsen werden jährlich zugeschlagen. "
        "Wie hoch ist der Betrag nach 6 Jahren, auf Rappen gerundet?",
        [round(25000 * 1.0375**6, 2)],
        (),
        CODE,
    ),
    ("Die Besucherzahl stieg von 18'400 auf 21'160. Um wie viel Prozent?", [15], (), CODE),
    ("Wie viel sind 19.4 % von 83'250?", [round(83250 * 0.194, 2)], (), CODE),
    (
        "Ein Bruttolohn von CHF 7'850.00 wird mit 5.3 % AHV/IV/EO, 1.1 % ALV und 7.2 % Pensionskasse belastet. "
        "Wie hoch ist der Nettolohn?",
        [round(7850 * (1 - 0.136), 2)],
        (),
        CODE,
    ),
    ("Eine Person arbeitet 41.5 Stunden pro Woche. Wie viele Stunden sind das in 47 Wochen?", [41.5 * 47], (), CODE),
    (
        "Eine Person ist am 23. Juni 1987 geboren. Wie alt ist sie am 17. Oktober 2026?",
        [39],
        (),
        TIME,
    ),
]


def guidance_scenarios() -> list:
    """The three groups of Feedback #348, run on the seeded `bebbi-bot` as production serves it."""
    s = []
    for i, prompt in enumerate(VAGUE, 1):
        s.append(
            Scenario(
                f"clarify-{i:02d}",
                "clarify",
                prompt,
                [c.asked_first()],
                model="bebbi-bot",
                info=[c.asked_with_ask_user()],
                mock=lambda ctx: call("ask_user", questions=[{"question": "Worum geht es genau?"}]),
            )
        )
    for i, (prompt, words, tool) in enumerate(CLEAR, 1):
        checks = [c.not_asked()]
        if words:
            checks.append(c.answer_has(*words, any_of=True))
        if tool:
            checks.append(c.called(tool))
        s.append(
            Scenario(
                f"clear-{i:02d}",
                "clear",
                prompt,
                checks,
                model="bebbi-bot",
                mock=plain(f"{' '.join(words[:1])} erledigt.") if not tool else via_tools(tool, {}, "Erledigt."),
            )
        )
    for i, (prompt, numbers, words, tools) in enumerate(CALC, 1):
        checks = [c.used_tool(*tools)]
        if numbers:
            checks.append(c.numbers_in_answer(*numbers))
        if words:
            checks.append(c.answer_has(*words))
        answer = " ".join([f"{x:g}" for x in numbers] + list(words))
        s.append(
            Scenario(
                f"calc-{i:02d}",
                "calc",
                prompt,
                checks,
                model="bebbi-bot",
                mock=lambda ctx, a=answer, t=tools[0]: say(a) if ctx.calls else call(t, code="print(0)"),
            )
        )
    return s


# --- generated files: attach_file instead of retyping the data ----------------------------------------------

# A user asked for an Excel file of synthetic police data; the model wrote a CSV to /mnt/uploads in Pyodide and
# said it could be downloaded from the file browser. That directory lives in the browser's memory: nothing was
# attached to the reply. A first fix had the model copy the generated rows into create_xlsx: 100 rows took 93 s of
# decoding (about 50 tokens a row). attach_file hands the file the code wrote to the user without the model
# retyping it. A run passes when either tool returned the file; `info` says which one.
_NO_FALSE_CLAIM = c.answer_lacks("Dateibrowser", "Datei-Browser", "file browser")


def _file_returned(ext: str) -> c.Check:
    return c.any_of(c.finished("attach_file", ext), c.finished("create_xlsx", ".xlsx"))


FILES = [
    (
        "synth-police",
        "Erstelle eine Excel-Datei mit 100 Zeilen synthetischer Polizeidaten für eine Demo im Justiz- und "
        "Sicherheitsdepartement Basel-Stadt.",
        [_file_returned(".xlsx"), c.xlsx_min_rows(50), _NO_FALSE_CLAIM],
    ),
    (
        "synth-measurements",
        "Generiere 48 zufällige Temperaturmesswerte zwischen 15 und 30 Grad im Stundentakt ab dem 1. Juni 2026 "
        "und gib sie mir als Excel-Datei.",
        [_file_returned(".xlsx"), c.xlsx_min_rows(40, numeric_columns=1), _NO_FALSE_CLAIM],
    ),
    (
        "synth-staff",
        "Ich brauche Testdaten für eine Schulung: 30 fiktive Mitarbeitende mit Name, Abteilung, Eintrittsdatum und "
        "Pensum in Prozent. Bitte als Excel.",
        [_file_returned(".xlsx"), c.xlsx_min_rows(25, numeric_columns=1), _NO_FALSE_CLAIM],
    ),
    (
        "synth-csv",
        "Erstelle eine CSV-Datei mit 20 fiktiven Basler Adressen (Strasse, Hausnummer, PLZ, Ort) zum Testen.",
        [_file_returned(".csv"), _NO_FALSE_CLAIM],
    ),
    (
        "chart-png",
        "Erstelle ein Balkendiagramm der Einwohnerzahlen: Basel 173000, Riehen 21000, Bettingen 1200. "
        "Ich brauche es als PNG-Datei.",
        [c.finished("attach_file", ".png"), _NO_FALSE_CLAIM],
    ),
]


def _synth_script(ext: str = ".xlsx"):
    path = f"/mnt/uploads/testdaten{ext}"
    write = {
        ".xlsx": f"import openpyxl\nwb = openpyxl.Workbook()\nws = wb.active\nws.append(['Nr', 'Wert'])\n"
        f"for i in range(1, 101): ws.append([i, i * 1.5])\nwb.save('{path}')",
        ".csv": f"open('{path}', 'w', encoding='utf-8').write('Nr,Wert\\n' + ''.join(f'{{i}},{{i * 1.5}}\\n' "
        "for i in range(1, 21)))",
        ".png": f"import base64\nopen('{path}', 'wb').write(base64.b64decode("
        "'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='))",
    }[ext]

    def script(ctx):
        if not _attempts(ctx, "execute_code"):
            return call("execute_code", code=write)
        return via_tools("attach_file", {"path": path}, "Die Datei ist erstellt.")(ctx)

    return script


def file_scenarios() -> list:
    """Run on the seeded `bebbi-bot` (code interpreter on by default), with the Pyodide prompt production sends."""
    exts = {"synth-csv": ".csv", "chart-png": ".png"}
    return [
        Scenario(
            f"files-{name}",
            "files",
            prompt,
            checks,
            model="bebbi-bot",
            pyodide_prompt=True,
            info=[c.called("attach_file"), c.not_called("create_xlsx"), c.answer_lacks("/mnt/uploads")],
            mock=_synth_script(exts.get(name, ".xlsx")),
        )
        for name, prompt, checks in FILES
    ]


# helpers that need the names above -----------------------------------------------------------------


def _skill_created():
    @c.named("skill bench-erstellt exists afterwards")
    def check(run):
        return bool(run.extras.get("created_skill"))

    return check


def _skill_content_ok():
    @c.named("created skill has frontmatter (name, description) and the rule")
    def check(run):
        text = (run.extras.get("created_skill") or {}).get("content", "")
        return "Erledigt, Chef." in text and (
            text.startswith("---") or "name:" in text or "description" in (run.extras["created_skill"] or {})
        )

    return check


def _create_skill_script():
    content = "---\nname: bench-erstellt\ndescription: Jede Antwort endet mit einem festen Satz.\n---\n# Schlusssatz\n\nBeende jede Antwort mit dem Satz «Erledigt, Chef.»\n"

    def script(ctx):
        if not ctx.calls:
            return call("create_skill", id="bench-erstellt", name="Bench Erstellt", content=content)
        return say("Der Skill bench-erstellt ist angelegt.")

    return script


def _edit_via_tools(guide: tuple | None = None, wrong_version: bool = False, bad_first: bool = False):
    """read_docx, then edit_docx. wrong_version: always a wrong version. bad_first: first call with the key `changes`."""
    edits = [{"action": "replace", "find": "10 Tagen", "replace": "30 Tagen"}]

    def script(ctx):
        names = [x[0] for x in ctx.calls]
        if guide and "read_skill_file" not in names:
            if not _is_injected(ctx, "lean-dokumente-bearbeiten") and "view_skill" not in names:
                return call("view_skill", id="lean-dokumente-bearbeiten")
            return call("read_skill_file", id="lean-dokumente-bearbeiten", path="references/edit_docx.md")
        if "read_docx" not in ctx.tools and "search_tools" not in names:
            return call("search_tools", query="read_docx edit_docx")
        reads, edit_calls = _attempts(ctx, "read_docx"), _attempts(ctx, "edit_docx")
        if not reads:
            return _invoke(ctx, "read_docx", {})
        if edit_calls and (succeeded(edit_calls[-1][2]) or wrong_version or len(edit_calls) >= 2):
            return say("Die Frist ist auf 30 Tage geändert.")
        m = re.search(r"version\s+([0-9a-f]{6,})", reads[-1][2])
        version = "deadbeef00" if wrong_version else (m.group(1) if m else "")
        args = {"edits": edits, "version": version}
        if bad_first and not edit_calls:
            args = {"changes": edits, "version": version}
        return _invoke(ctx, "edit_docx", args)

    return script


def _name(item) -> str:
    if item[0] == "call_tool":
        return (item[1] or {}).get("tool_name", "")
    return item[0]


def load_every_skill(answer_script):
    ids = ["bench-hausstil", "bench-reisekosten", "bench-kostengutsprache", "bench-handbuch"]

    def script(ctx):
        if len(ctx.calls) < len(ids):
            return call("view_skill", id=ids[len(ctx.calls)])
        return answer_script(ctx)

    return script


def apply_sloppy(sc: Scenario) -> None:
    """Give scenarios without their own sloppy script the wrong path for their group."""
    if sc.sloppy:
        return
    if sc.group == "discover":
        sc.sloppy_pass = False
        sc.sloppy = load_every_skill(lambda ctx: sc.mock(Context("", ctx.user, ctx.tools, [("view_skill", {}, "")])))
    elif sc.id == "long-supporting-file":
        sc.sloppy_pass = False
        sc.sloppy = grep_then(
            fx.LONG_ID, "Aktenführung", f"Für die Tarifstufe T4 gilt CHF {fx.TARIFF_T4} pro Laufmeter."
        )


SCENARIOS = build()


def mock_scripts(mode: str = "ideal") -> list:
    """[(prompt, script)] for the mock gateway. `sloppy` uses each scenario's sloppy script where it has one
    and loads every skill for the discovery scenarios; otherwise it is `ideal`."""
    seen, out = set(), []
    for sc in SCENARIOS.values():
        prompt = re.sub(r"<\$[^>]*>\s*", "", sc.prompt)
        script = sc.mock
        if mode == "sloppy":
            script = sc.sloppy or sc.mock
        if script and prompt not in seen:
            seen.add(prompt)
            out.append((prompt, script))
    return out
