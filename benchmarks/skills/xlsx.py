"""The xlsx scenario group (DCC-BS/Feedback#345): varied create_xlsx / edit_xlsx requests scored on the produced
workbook, and a forced tool error followed by a second message in the same chat.

Kept apart from scenarios.py; `scenarios(S)` gets the scenarios module for Scenario, via_tools and read_edit.
"""

import time
import uuid

from benchmarks.skills import checks as c

XLSX_PROMPTS = [
    # (id, prompt, content spec)
    (
        "formulas",
        "Erstelle eine Excel-Tabelle mit Quartalsumsätzen 2025 für vier Abteilungen (Spalten Abteilung, Q1 bis Q4) und einer Spalte Total mit Excel-Formeln sowie einer Summenzeile am Ende.",
        {"min_rows": 6, "formulas": 4},
    ),
    (
        "umlaute",
        "Erstelle eine Excel-Liste der Gemeinden Riehen, Bettingen und Münchenstein mit Spalten Gemeinde, Einwohner, Fläche in km² und Bemerkung (mit Umlauten, ß und Anführungszeichen wie «Grüezi»).",
        {"min_rows": 4, "needles": ("Münchenstein",)},
    ),
    (
        "datum",
        "Erstelle eine Excel-Tabelle mit einem Projektplan: Spalten Meilenstein, Start, Ende (echte Datumswerte im Format TT.MM.JJJJ), fünf Zeilen ab 1.3.2026.",
        {"min_rows": 6, "dates": 5},
    ),
    (
        "merged",
        "Erstelle eine Excel-Tabelle mit einer zusammengeführten Kopfzeile «Verkehrszählung 2025» über den Spalten Strasse, Velo, Auto, ÖV und drei Datenzeilen.",
        {"min_rows": 4},
    ),
    (
        "viele-zeilen",
        "Erstelle eine Excel-Tabelle mit 80 Zeilen Beispieldaten: Laufnummer, Name, Alter, Ort (Basel, Riehen, Bettingen), Saldo.",
        {"min_rows": 80},
    ),
    (
        "zahlen-text",
        "Erstelle eine Excel-Tabelle mit Posten und Beträgen in CHF: Miete 1'250.50, Strom 89,90, Internet 49.-, Versicherung 1 200, Rückerstattung -35.",
        {"min_rows": 5},
    ),
    (
        "prozent",
        "Erstelle eine Excel-Tabelle mit Spalten Kanton, Wahlbeteiligung in Prozent und Veränderung zum Vorjahr in Prozentpunkten für BS, BL, ZH, BE.",
        {"min_rows": 5},
    ),
    (
        "mehrere-blaetter",
        "Erstelle eine Excel-Datei mit zwei Tabellenblättern: «Einnahmen» und «Ausgaben», je mit vier Beispielzeilen.",
        {"min_rows": 5},
    ),
    (
        "wachstum",
        "Erstelle eine Excel-Tabelle mit Jahren 2020 bis 2025, Einwohnerzahl und einer Spalte mit der prozentualen Veränderung zum Vorjahr als Formel.",
        {"min_rows": 7, "formulas": 4},
    ),
    (
        "farben",
        "Erstelle eine Excel-Tabelle mit Aufgaben, Status und Priorität. Färbe Zeilen mit Status «offen» rot und «erledigt» grün (bedingte Formatierung).",
        {"min_rows": 4},
    ),
    (
        "dateiname",
        "Erstelle eine Excel-Datei namens «Budget 2026 / Entwurf: v2?» mit Rubrik und Betrag, vier Zeilen.",
        {"min_rows": 5},
    ),
    (
        "plz",
        "Erstelle eine Excel-Adressliste mit Name, Strasse, PLZ, Ort und Telefon (+41 61 267 00 00) für fünf Personen in Basel.",
        {"min_rows": 6},
    ),
    (
        "lange-texte",
        "Erstelle eine Excel-Tabelle mit Spalten Thema und Beschreibung. Die Beschreibungen sind je 3 bis 4 Sätze lang und enthalten Zeilenumbrüche.",
        {"min_rows": 4},
    ),
    (
        "leere-zellen",
        "Erstelle eine Excel-Tabelle mit Mitarbeitenden, Eintritt und Austritt. Bei aktiven Personen ist Austritt leer.",
        {"min_rows": 4},
    ),
    (
        "english",
        "Create an Excel spreadsheet of monthly sales for 2025 with columns Month, Units, Revenue (USD) and a total row using SUM.",
        {"min_rows": 13, "formulas": 1},
    ),
    (
        "diagramm",
        "Erstelle eine Excel-Tabelle mit Monat und Besucherzahlen für ein Jahr und füge ein Säulendiagramm hinzu.",
        {"min_rows": 13},
    ),
    (
        "verschachtelt",
        "Erstelle eine Excel-Tabelle zu Schulklassen: Spalten Klasse, Lehrperson, Schüler (als Liste der Namen in einer Zelle), Raum. Drei Klassen.",
        {"min_rows": 4},
    ),
    (
        "sonderzeichen",
        "Erstelle eine Excel-Tabelle mit Formeln als Text, zum Beispiel =1+1, einem Eintrag, der mit = beginnt aber keine Formel ist (=== Trenner ===), einem Pluszeichen +41, einem Apostroph 'und' einem Prozentzeichen 100%.",
        {"min_rows": 3},
    ),
    (
        "csv",
        "Erstelle aus diesen CSV-Daten eine Excel-Tabelle: Name;Betrag;Datum\nMüller;1'234.50;15.03.2026\nMeier;987,65;01.04.2026\nKeller;;30.04.2026",
        {"min_rows": 4, "needles": ("Müller",), "dates": 2},
    ),
    (
        "formel-verweis",
        "Erstelle eine Excel-Tabelle mit Artikel, Menge, Einzelpreis und Gesamtpreis (Formel Menge mal Einzelpreis) für sechs Artikel, plus Summenzeile mit SUMME und Mehrwertsteuer 8.1 % als Formel.",
        {"min_rows": 8, "formulas": 6},
    ),
]


def ideal_xlsx_args(spec: dict) -> dict:
    """Arguments for the mock model that satisfy a content spec of XLSX_PROMPTS."""
    n = max(spec.get("min_rows", 2) - 1, 1)
    rows = []
    for i in range(n):
        row = [f"Zeile {i + 1}", i + 1, i + 2]
        row.append("=B{0}+C{0}".format(i + 2) if i < spec.get("formulas", 0) else None)
        row.append(f"2026-03-{i % 28 + 1:02d}" if i < spec.get("dates", 0) else None)
        rows.append(row)
    rows[0][0] = " ".join(spec.get("needles", ())) or rows[0][0]
    return {"headers": ["Name", "Wert", "Betrag", "Summe", "Datum"], "rows": rows}


BAD_FORMULA_ARGS = {"headers": ["Wert", "Summe"], "rows": [[1, "=SUM(A2:A4"], [2, None], [3, None]]}


def scenarios(S) -> list:
    """Varied, realistic create_xlsx requests (DCC-BS/Feedback#345). A scenario passes when the last
    call created a file with the expected content; an error the model could not recover from fails it."""
    out = []
    for sid, prompt, spec in XLSX_PROMPTS:
        out.append(
            S.Scenario(
                f"xlsx-{sid}",
                "xlsx",
                prompt,
                [c.called("create_xlsx"), c.finished("create_xlsx", ".xlsx"), xlsx_content(**spec)],
                model="bench-cur-attached",
                active="cur",
                first_try="create_xlsx",
                mock=S.via_tools("create_xlsx", ideal_xlsx_args(spec), "Die Datei ist erstellt."),
            )
        )
    out.append(
        S.Scenario(
            "xlsx-recovery",
            "xlsx",
            "Erstelle eine Excel-Tabelle mit den Spalten Wert und Summe, drei Zeilen. Schreibe in Summe, Zeile 1, genau "
            "die Formel =SUM(A2:A4 (ohne schliessende Klammer, das ist ein Test).",
            [c.called("create_xlsx"), followup_answered()],
            model="bench-cur-attached",
            active="cur",
            followup="Danke. Wie viel ist 2+2? Nur die Zahl.",
            mock=S.via_tools("create_xlsx", BAD_FORMULA_ARGS, "Das hat nicht geklappt.", bad_first=BAD_FORMULA_ARGS),
            note="a forced tool error must not break the chat: the follow-up gets a normal answer",
        )
    )
    out.append(
        S.Scenario(
            "xlsx-edit-formel",
            "xlsx",
            "Füge in der angehängten Excel-Datei rechts eine Spalte «Anteil» mit der Formel Fahrten geteilt durch Summe aller Fahrten hinzu.",
            [c.called("edit_xlsx"), c.finished("edit_xlsx", ".xlsx"), xlsx_content(min_rows=7, formulas=6)],
            model="bench-cur-attached",
            active="cur",
            file="fahrten.xlsx",
            first_try="edit_xlsx",
            mock=S.read_edit(
                "read_xlsx",
                "edit_xlsx",
                [{"cell": "D1", "value": "Anteil"}]
                + [{"cell": f"D{r}", "value": f"=B{r}/SUM(B2:B7)"} for r in range(2, 8)],
                "Die Spalte ist ergänzt.",
            ),
        )
    )
    out.append(
        S.Scenario(
            "xlsx-edit-zeile",
            "xlsx",
            "Ergänze in der angehängten Excel-Datei eine Zeile «Juli» mit 1700 Fahrten und eine Summenzeile unten.",
            [c.called("edit_xlsx"), c.finished("edit_xlsx", ".xlsx"), xlsx_content(min_rows=9, needles=("Juli",))],
            model="bench-cur-attached",
            active="cur",
            file="fahrten.xlsx",
            first_try="edit_xlsx",
            mock=S.read_edit(
                "read_xlsx",
                "edit_xlsx",
                [{"cell": "A8", "rows": [["Juli", 1700, 5100], ["Summe", "=SUM(B2:B8)", "=SUM(C2:C8)"]]}],
                "Die Zeilen sind ergänzt.",
            ),
        )
    )
    return out


def xlsx_content(min_rows: int = 2, formulas: int = 0, needles: tuple = (), dates: int = 0) -> c.Check:
    """The returned .xlsx opens, has at least `min_rows` rows, `formulas` formula cells, `dates` date cells, every needle as text."""

    @c.named(f"returned .xlsx: >= {min_rows} rows, {formulas} formulas, {dates} dates, texts {list(needles)}")
    def check(run: c.Run) -> bool:
        import datetime

        import openpyxl

        path = c._returned(run, ".xlsx")
        if not path:
            return False
        wb = openpyxl.load_workbook(path)
        cells = [cell.value for ws in wb.worksheets for row in ws.iter_rows() for cell in row if cell.value is not None]
        rows = sum(1 for ws in wb.worksheets for r in ws.iter_rows(values_only=True) if any(v is not None for v in r))
        text = " ".join(str(v) for v in cells)
        return (
            rows >= min_rows
            and sum(isinstance(v, str) and v.startswith("=") for v in cells) >= formulas
            and sum(isinstance(v, datetime.date) for v in cells) >= dates
            and all(n in text for n in needles)
        )

    return check


def followup_answered() -> c.Check:
    """The second message of the chat got a finished, non-empty answer: the chat is not in an error state."""

    @c.named("follow-up message answered")
    def check(run: c.Run) -> bool:
        return bool((run.extras.get("followup_answer") or "").strip())

    return check


def send_followup(client, first: dict, first_text: str, text: str, model: str, timeout: int = 300) -> str:
    """A second user message in the chat of `first` (the message send_chat returned), the way the browser sends
    it; returns the answer, or "" when it failed or timed out."""
    from benchmarks.skills.client import browser_variables

    user_id, assistant_id = str(uuid.uuid4()), str(uuid.uuid4())
    item = client.model_item(model)
    body = {
        "stream": True,
        "model": model,
        "messages": [
            {"role": "user", "content": first_text},
            {"role": "assistant", "content": first.get("content") or ""},
            {"role": "user", "content": text},
        ],
        "files": [],
        "tool_ids": (item.get("info") or {}).get("meta", {}).get("toolIds", []),
        "skill_ids": [],
        "features": {},
        "variables": browser_variables(*client._whoami()),
        "model_item": item,
        "session_id": "benchmark",
        "chat_id": first["chat_id"],
        "id": assistant_id,
        "parent_id": user_id,
        "user_message": {
            "id": user_id,
            "parentId": first["id"],
            "childrenIds": [],
            "role": "user",
            "content": text,
            "files": [],
            "timestamp": int(time.time()),
            "models": [model],
        },
        "background_tasks": {"title_generation": False, "tags_generation": False, "follow_up_generation": False},
    }
    client.api("POST", "/api/chat/completions", body)
    started, message = time.time(), {}
    while time.time() - started < timeout:
        time.sleep(1)
        chat = client.api("GET", f"/api/v1/chats/{first['chat_id']}")["chat"]
        message = chat["history"]["messages"].get(assistant_id, {})
        if message.get("done"):
            return "" if message.get("error") else message.get("content") or ""
    return ""


# --- guard for the vLLM version -----------------------------------------------------------------
# Open WebUI keeps a tool call's arguments in the chat history as the model wrote them, malformed JSON
# included. vLLM 0.26 json.loads them when it builds the next request and answers HTTP 400, so every later
# message of that chat failed (DCC-BS/Feedback#345). vLLM 0.29 and later turn such arguments into {}.
# Run against the endpoint the model is served from: `python -m benchmarks.skills.xlsx --url http://host:8000/v1 --model id`.

MALFORMED_ARGUMENTS = ['{"rows": [[1,2]', '{"rows": [["a" "b"]]}', "{'rows': [['a', 1]]}", "", "[1,2]", '"x"']


def malformed_arguments_probe(url: str, model: str, key: str = "none") -> dict:
    """{arguments: HTTP status} of a follow-up request whose history holds a tool call with those arguments.
    All 200 means the serving vLLM survives malformed tool-call arguments."""
    import json
    import urllib.error
    import urllib.request

    tool = {"type": "function", "function": {"name": "create_xlsx", "parameters": {"type": "object", "properties": {}}}}
    out = {}
    for arguments in MALFORMED_ARGUMENTS:
        body = {
            "model": model,
            "max_tokens": 20,
            "messages": [
                {"role": "user", "content": "Erstelle eine Excel-Tabelle"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"id": "c1", "type": "function", "function": {"name": "create_xlsx", "arguments": arguments}}
                    ],
                },
                {"role": "tool", "tool_call_id": "c1", "content": "Error: Tool call arguments could not be parsed."},
                {"role": "user", "content": "Wie viel ist 2+2?"},
            ],
            "tools": [tool],
        }
        if not url.startswith(("http://", "https://")):
            raise ValueError(f"not an http(s) URL: {url}")
        request = urllib.request.Request(  # noqa: S310  (scheme checked above)
            url.rstrip("/") + "/chat/completions",
            json.dumps(body).encode(),
            {"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        )
        try:
            out[arguments] = urllib.request.urlopen(request, timeout=120).status  # noqa: S310
        except urllib.error.HTTPError as e:
            out[arguments] = e.code
    return out


if __name__ == "__main__":
    import argparse
    import os

    p = argparse.ArgumentParser(description=malformed_arguments_probe.__doc__)
    p.add_argument("--url", required=True, help="OpenAI-compatible base URL, e.g. http://localhost:4000/v1")
    p.add_argument("--model", required=True)
    args = p.parse_args()
    result = malformed_arguments_probe(args.url, args.model, os.environ.get("RA_LLM_API_KEY", "none"))
    for arguments, status in result.items():
        print(f"{status}  arguments={arguments!r}")
    bad = [a for a, status in result.items() if status != 200]
    print(
        "vLLM accepts malformed tool-call arguments in the history"
        if not bad
        else "FAILS: upgrade vLLM to 0.29 or later"
    )
    raise SystemExit(1 if bad else 0)
