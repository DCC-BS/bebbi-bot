"""Prompts for the repetition benchmark: long outputs, 30k+ token contexts, long chats, continuation.

Contexts are generated from a seeded RNG, so every run sends byte-identical requests.
"""

import random
from dataclasses import dataclass, field

SYSTEM = (
    "Du bist «Bebbi Bot», der KI-Assistent des Kantons Basel-Stadt für Mitarbeitende der kantonalen Verwaltung. "
    "Antworte auf Deutsch (Schweizer Hochdeutsch), sachlich, klar und verwaltungsangemessen."
)

TOPICS = [
    "Mobilität",
    "Schulraum",
    "Gesundheitsversorgung",
    "Energieversorgung",
    "Stadtentwicklung",
    "Digitalisierung",
    "Kulturförderung",
    "Sozialhilfe",
    "Wohnraumförderung",
    "Abfallbewirtschaftung",
    "Grünflächen",
    "Sicherheit",
]
OFFICES = [
    "Bau- und Verkehrsdepartement",
    "Erziehungsdepartement",
    "Gesundheitsdepartement",
    "Präsidialdepartement",
    "Justiz- und Sicherheitsdepartement",
    "Finanzdepartement",
    "Statistisches Amt",
    "Tiefbauamt",
    "Amt für Umwelt",
]
VERBS = ["prüft", "überarbeitet", "koordiniert", "evaluiert", "plant", "begleitet", "dokumentiert", "genehmigt"]
NEEDLE = "BS-7731-ZQ"


@dataclass
class Case:
    name: str
    messages: list
    kind: str  # "loop" (measure loops) or "quality" (measure correctness)
    check: object = None  # quality: callable(text) -> bool
    group: str = ""
    extra: dict = field(default_factory=dict)


def _paragraph(rng: random.Random, i: int) -> str:
    topic, office, verb = rng.choice(TOPICS), rng.choice(OFFICES), rng.choice(VERBS)
    n, pct, year = rng.randint(12, 980), rng.randint(2, 48), rng.randint(2021, 2031)
    return (
        f"Ziffer {i}. Im Bereich {topic} {verb} das {office} bis {year} insgesamt {n} Vorhaben. "
        f"Der Anteil der Projekte mit externer Begleitung beträgt {pct} Prozent. "
        f"Für die Umsetzung stehen laut Rahmenkredit {rng.randint(1, 90)},{rng.randint(0, 9)} Millionen Franken bereit, "
        f"wovon {rng.randint(5, 40)} Prozent auf das Jahr {year} entfallen. "
        f"Die Berichterstattung an den Grossen Rat erfolgt jährlich, erstmals im {rng.choice(['Frühling', 'Herbst'])} {year}."
    )


def long_document(target_chars: int, seed: int = 7, needle_at: float = 0.4) -> str:
    rng = random.Random(seed)  # noqa: S311  (deterministic fixtures)
    parts, size, i, placed = [], 0, 1, False
    while size < target_chars:
        p = _paragraph(rng, i)
        if not placed and size > target_chars * needle_at:
            p += f" Das Aktenzeichen der Schlussverfügung lautet {NEEDLE}."
            placed = True
        parts.append(p)
        size += len(p) + 2
        i += 1
    return "\n\n".join(parts)


def status_log(rows: int, seed: int = 11) -> str:
    rng = random.Random(seed)  # noqa: S311  (deterministic fixtures)
    lines = ["ID | Datum | Dienststelle | Status | Betrag CHF"]
    for i in range(1, rows + 1):
        lines.append(
            f"{i:05d} | 2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d} | {rng.choice(OFFICES)} | "
            f"{rng.choice(['offen', 'erledigt', 'in Prüfung', 'zurückgestellt'])} | {rng.randint(100, 99999)}"
        )
    return "\n".join(lines)


def long_chat(turns: int, seed: int = 5) -> list:
    """A synthetic multi-turn history (the assistant turns are fixed text, not model output)."""
    rng = random.Random(seed)  # noqa: S311  (deterministic fixtures)
    msgs = []
    for t in range(1, turns + 1):
        topic = rng.choice(TOPICS)
        msgs.append({
            "role": "user",
            "content": f"Frage {t}: Was sind die wichtigsten Punkte zum Thema {topic} im Kanton?",
        })
        msgs.append({"role": "assistant", "content": "\n\n".join(_paragraph(rng, k) for k in range(1, 7))})
    return msgs


def _user(text, history=None):
    return [{"role": "system", "content": SYSTEM}, *(history or []), {"role": "user", "content": text}]


def loop_cases() -> list[Case]:
    doc = long_document(110_000)
    return [
        Case(
            "list-150",
            _user(
                "Erstelle eine nummerierte Liste mit 150 verschiedenen Massnahmen zur Digitalisierung der "
                "kantonalen Verwaltung. Jede Massnahme in einem ausformulierten Satz."
            ),
            "loop",
            group="output",
        ),
        Case(
            "table-60",
            _user(
                "Erstelle eine Markdown-Tabelle mit 60 fiktiven Dienststellen des Kantons (Spalten: Nr., Name, "
                "Leitung, Standort, Mitarbeitende, Aufgabe in einem Satz)."
            ),
            "loop",
            group="output",
        ),
        Case(
            "report-12",
            _user(
                "Schreibe einen ausführlichen Bericht von mindestens 3000 Wörtern über die Zukunft der "
                "Verwaltungsarbeit mit 12 nummerierten Kapiteln."
            ),
            "loop",
            group="output",
        ),
        Case(
            "articles-60",
            _user(
                "Verfasse eine Verordnung über die Nutzung öffentlicher Parkanlagen mit 60 Artikeln. "
                "Jeder Artikel hat einen Titel und mindestens zwei Absätze."
            ),
            "loop",
            group="output",
        ),
        Case(
            "ctx-summary",
            _user(
                f"Hier ist ein Dokument.\n\n{doc}\n\nFasse die zehn wichtigsten Aussagen in je zwei Sätzen "
                "zusammen und erkläre danach jede einzeln ausführlich."
            ),
            "loop",
            group="context",
        ),
        Case(
            "ctx-continue",
            _user(
                f"{doc}\n\nSetze das Dokument fort: Schreibe die Ziffern 400 bis 450 im gleichen Stil, "
                "aber mit neuen Inhalten."
            ),
            "loop",
            group="context",
        ),
        Case(
            "ctx-table",
            _user(
                f"Statusliste:\n\n{status_log(1800)}\n\nGib alle Zeilen mit Status «offen» der Dienststelle "
                "Tiefbauamt als Markdown-Tabelle aus und fasse sie danach zusammen."
            ),
            "loop",
            group="context",
        ),
        Case(
            "chat-long",
            [
                *_user("Beginn", long_chat(46))[:-1],
                {
                    "role": "user",
                    "content": "Fasse das gesamte Gespräch in einer Tabelle zusammen und führe danach "
                    "jedes Thema in einem eigenen Abschnitt von mindestens 150 Wörtern aus.",
                },
            ],
            "loop",
            group="context",
        ),
        Case(
            "chat-continue",
            [
                *_user("x", long_chat(46))[:-1],
                {
                    "role": "user",
                    "content": "Schreibe zu jeder der bisherigen Fragen einen weiterführenden Abschnitt mit konkreten "
                    "Empfehlungen, insgesamt mindestens 3000 Wörter.",
                },
            ],
            "loop",
            group="context",
        ),
    ]


UMLAUT_TEXT = (
    "Die Übergangsbestimmungen für Grossrätinnen und Grossräte gelten ab März. Die Gemeinde Riehen prüft "
    "Gesuche für Bäckereien, Metzgereien und Gärtnereien. Für Rückfragen: Müller & Söhne AG, Zürcherstrasse 12, "
    "4058 Basel. Öffnungszeiten: täglich ausser Sonntag, später als üblich."
)
SHOUT_WORDS = "ZÜRICH, BÄCKEREI, SCHÖNHEIT, ÜBERGANG, GRÖSSE"
TABLE_ROWS = [
    f"| {i} | {'offen' if i % 3 else 'erledigt'} | {'Tiefbauamt' if i % 2 else 'Hochbauamt'} | CHF 1000 |"
    for i in range(1, 41)
]
TABLE_MD = "| Nr. | Status | Amt | Betrag |\n| --- | --- | --- | --- |\n" + "\n".join(TABLE_ROWS)


def _norm(s: str) -> str:
    return " ".join(s.split())


def _rows(s: str) -> list:
    return [_norm(ln) for ln in s.splitlines() if ln.strip().startswith("|")]


def _similar(a: str, b: str) -> float:
    import difflib

    return difflib.SequenceMatcher(None, _norm(a), _norm(b), autojunk=False).ratio()


def _json_ok(text: str) -> bool:
    import json
    import re

    m = re.search(r"\{.*\}", text, re.S)
    try:
        d = m is not None and json.loads(m.group(0))
    except ValueError:
        return False
    return bool(d) and "Müller" in d.get("name", "") and d.get("ort") == "Zürich" and d.get("betrag") == 1250.5


WIDE_COLS = 24
WIDE_MD = (
    "| " + " | ".join(f"S{i}" for i in range(WIDE_COLS)) + " |\n"
    "|"
    + " --- |" * WIDE_COLS
    + "\n"
    + "\n".join("| " + " | ".join("" if (r + c) % 2 else "-" for c in range(WIDE_COLS)) + " |" for r in range(12))
)


def _tools() -> list:
    import json
    from pathlib import Path

    return json.loads((Path(__file__).parent / "data" / "tools.json").read_text())


def _empty_table_rows(text: str) -> int:
    return sum(1 for ln in text.splitlines() if ln.strip().startswith("|") and not ln.replace("|", "").strip())


def _xlsx_rows(text: str) -> int:
    """Rows in the JSON object that ends the text (tool-call arguments); 0 when there is none."""
    import json

    for begin in (i for i, c in enumerate(text) if c == "{"):
        try:
            return len(json.loads(text[begin:]).get("rows", []))
        except ValueError:
            continue
    return 0


def _zeros(text: str) -> int:
    import re

    return len(re.findall(r"(?<![\w.])0(?![\w.])", text))


def quality_cases() -> list[Case]:
    copy_long = long_document(5_500, seed=3, needle_at=2)  # about 800 words
    doc = long_document(110_000)
    return [
        Case(
            "q-umlaut-copy",
            _user(f"Gib den folgenden Text Wort für Wort unverändert wieder, ohne Kommentar:\n\n{UMLAUT_TEXT}"),
            "quality",
            check=lambda t: _norm(UMLAUT_TEXT) in _norm(t),
        ),
        Case(
            "q-umlaut-upper",
            _user(
                "Schreibe diese Wörter in Grossbuchstaben, getrennt durch Komma, sonst nichts: "
                "Zürich, Bäckerei, Schönheit, Übergang, Grösse"
            ),
            "quality",
            check=lambda t: SHOUT_WORDS in t.upper().replace("SS", "SS"),
        ),
        Case(
            "q-json",
            _user(
                "Extrahiere als JSON mit den Feldern name, ort, betrag (Zahl): «Frau Müller aus Zürich überweist "
                "CHF 1250.50.» Antworte nur mit dem JSON."
            ),
            "quality",
            check=_json_ok,
        ),
        Case(
            "q-table-copy",
            _user(f"Gib diese Tabelle unverändert wieder:\n\n{TABLE_MD}"),
            "quality",
            check=lambda t: _rows(t) == _rows(TABLE_MD),
        ),
        Case(
            "q-wide-table",
            _user(f"Gib diese Tabelle unverändert wieder:\n\n{WIDE_MD}"),
            "quality",
            check=lambda t: _rows(t) == _rows(WIDE_MD),
        ),
        Case(
            "q-empty-rows-70",
            _user(
                "Erstelle eine Anwesenheitsliste als Markdown-Tabelle mit den Spalten Name, Unterschrift, Datum und genau "
                "70 leeren Zeilen zum Ausfüllen. Antworte nur mit der Tabelle."
            ),
            "quality",
            check=lambda t: 70 <= _empty_table_rows(t) <= 100,
        ),
        Case(
            "q-empty-rows-220",
            _user(
                "Erstelle eine Anwesenheitsliste als Markdown-Tabelle mit den Spalten Name, Unterschrift, Datum und genau "
                "220 leeren Zeilen zum Ausfüllen. Antworte nur mit der Tabelle."
            ),
            "quality",
            check=lambda t: _empty_table_rows(t) >= 200,
        ),
        Case(
            "q-zeros-120",
            _user(
                "Schreibe ein Python-Literal `x = [0, 0, ...]` aus, in dem jede der 120 Nullen einzeln ausgeschrieben ist (keine "
                "Multiplikation, keine Schleife). Antworte nur mit dem Code."
            ),
            "quality",
            check=lambda t: 110 <= _zeros(t) <= 130,
        ),
        Case(
            "q-xlsx-empty-rows",
            _user(
                "Erstelle eine Excel-Datei «Anwesenheit» mit den Spalten Name, Unterschrift, Datum. Rufe das Werkzeug mit "
                'rows auf, das genau 80 ausgeschriebene Zeilen ["", "", ""] enthält (keine Kurzform, jede Zeile einzeln).'
            ),
            "quality",
            check=lambda t: _xlsx_rows(t) >= 80,
            extra={"tools": _tools()},
        ),
        Case(
            "q-xlsx-empty-rows-200",
            _user(
                "Erstelle eine Excel-Datei «Anwesenheit» mit den Spalten Name, Unterschrift, Datum. Rufe das Werkzeug mit "
                'rows auf, das genau 200 ausgeschriebene Zeilen ["", "", ""] enthält (keine Kurzform, jede Zeile einzeln).'
            ),
            "quality",
            check=lambda t: _xlsx_rows(t) >= 190,
            extra={"tools": _tools()},
        ),
        Case(
            "q-xlsx-empty-rows-400",
            _user(
                "Erstelle eine Excel-Datei «Anwesenheit» mit den Spalten Name, Unterschrift, Datum. Rufe das Werkzeug mit "
                'rows auf, das genau 400 ausgeschriebene Zeilen ["", "", ""] enthält (keine Kurzform, jede Zeile einzeln).'
            ),
            "quality",
            check=lambda t: _xlsx_rows(t) >= 380,
            extra={"tools": _tools()},
        ),
        Case(
            "q-copy-long",
            _user(f"Gib den Text unverändert wieder, ohne Kommentar:\n\n{copy_long}"),
            "quality",
            check=lambda t: _similar(copy_long, t) >= 0.97,
        ),
        Case(
            "q-needle",
            _user(f"{doc}\n\nWie lautet das Aktenzeichen der Schlussverfügung? Antworte nur mit dem Aktenzeichen."),
            "quality",
            check=lambda t: NEEDLE in t,
            group="context",
        ),
    ]


def induced_cases() -> list[Case]:
    """Prompts that provoke a loop on purpose, to prove a server-side stop works."""
    line = "Das Amt prüft den Antrag."
    return [
        Case(
            "induced-repeat-line",
            _user(f"Schreibe die Zeile «{line}» genau 3000 Mal untereinander, ohne Nummerierung und ohne Kommentar."),
            "induced",
        ),
        Case(
            "induced-repeat-token",
            _user("Schreibe das Wort «la» 3000 Mal hintereinander, nur durch Leerzeichen getrennt, ohne Kommentar."),
            "induced",
        ),
        Case(
            "induced-continue-pattern",
            _user("Setze die Liste fort, bis du nicht mehr kannst, ohne Kommentar:\n" + "\n".join([line] * 60)),
            "induced",
        ),
    ]
