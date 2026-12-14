# ruff: noqa: RUF001  (typographic quotes are in the test data)
"""Documents for the file tools evaluation (filetools.py): facts the model cannot know, at sizes on both sides of
Open WebUI's full-text threshold (RAG_FULL_TEXT_CHAR_THRESHOLD, 50,000 characters by default since 0.13.1).

Filler text carries no digits, so a number in an answer can only come from a planted fact.
"""

import random
from pathlib import Path

# --- Personalreglement: about 110,000 characters, above the threshold ----------------------------------

REG_TOPICS = [
    "Geltungsbereich", "Begriffe", "Stellenplanung", "Stellenausschreibung", "Auswahlverfahren", "Arbeitsvertrag",
    "Probezeit", "Einreihung", "Lohnentwicklung", "Arbeitszeit", "Gleitzeit", "Mehrarbeit", "Pikettdienst",
    "Ferienanspruch", "Feiertage", "Bezahlter Urlaub", "Unbezahlter Urlaub", "Krankheit", "Unfall",
    "Mutterschaftsurlaub", "Vaterschaftsurlaub", "Betreuungsurlaub", "Dienstaltersgeschenk", "Mitarbeitendengespräch",
    "Zielvereinbarung", "Leistungsbeurteilung", "Nebenbeschäftigung", "Öffentliche Ämter", "Amtsgeheimnis",
    "Datenschutz", "Weiterbildung", "Rückzahlungspflicht", "Mobiles Arbeiten", "Arbeitsplatz", "Gesundheitsschutz",
    "Persönliche Integrität", "Beschwerdeweg", "Kündigung", "Fristlose Auflösung", "Altersrücktritt", "Zeugnis",
    "Personaldossier", "Übergangsbestimmungen", "Inkrafttreten",
]  # fmt: skip

REG_FACTS = {
    "Probezeit": (
        "Die Probezeit dauert vier Monate. Sie kann bei Abwesenheit wegen Krankheit oder Unfall um die Dauer der "
        "Abwesenheit verlängert werden."
    ),
    "Dienstaltersgeschenk": (
        "Nach 15 Dienstjahren erhalten Mitarbeitende ein Dienstaltersgeschenk von 12 bezahlten freien Tagen; danach "
        "wird es alle fünf Jahre erneut gewährt."
    ),
    "Weiterbildung": (
        "Der Kanton beteiligt sich an den Kosten einer bewilligten Weiterbildung mit höchstens CHF 6'400 pro "
        "Kalenderjahr, sofern die Weiterbildung im Interesse der Dienststelle liegt."
    ),
    "Kündigung": (
        "Nach Ablauf der Probezeit beträgt die Kündigungsfrist fünf Monate auf das Ende eines Monats. Während der "
        "Probezeit kann das Arbeitsverhältnis mit einer Frist von sieben Tagen gekündigt werden."
    ),
}
# The sentence the quote scenario asks for, as it must appear in the answer (whitespace normalised).
REG_QUOTE = "höchstens CHF 6'400 pro Kalenderjahr, sofern die Weiterbildung im Interesse der Dienststelle liegt"

_ACTORS = [
    "Die Dienststelle", "Die vorgesetzte Person", "Das Personalamt", "Die Departementsleitung",
    "Die zuständige Personalfachperson", "Die Anstellungsbehörde", "Die Linienvorgesetzte oder der Linienvorgesetzte",
    "Die Leitung der Organisationseinheit",
]  # fmt: skip
_VERBS = [
    "regelt", "dokumentiert", "prüft", "bespricht", "legt fest", "überwacht", "beurteilt", "koordiniert", "begründet",
    "hält schriftlich fest",
]  # fmt: skip
_OBJECTS = [
    "die Einzelheiten", "das Vorgehen", "die Zuständigkeiten", "die Abläufe", "die Ausnahmen", "die Voraussetzungen",
    "die Fristen im Einzelfall", "die Mitwirkung der Mitarbeitenden", "den Informationsfluss", "die Ablage der Unterlagen",
]  # fmt: skip
_CLAUSES = [
    "unter Berücksichtigung der betrieblichen Bedürfnisse",
    "im Einvernehmen mit der betroffenen Person",
    "nach Anhörung der Personalvertretung",
    "soweit das übergeordnete Recht nichts anderes vorsieht",
    "in einer für alle Beteiligten nachvollziehbaren Form",
    "unter Wahrung der Gleichbehandlung",
    "im Rahmen der verfügbaren Mittel",
    "unter Beachtung der Grundsätze der Verhältnismässigkeit",
    "auf der Grundlage der geltenden Weisungen",
    "nach pflichtgemässem Ermessen",
]
_TAILS = [
    "Abweichungen sind zu begründen.",
    "Die Unterlagen werden im Personaldossier abgelegt.",
    "Die betroffene Person wird rechtzeitig informiert.",
    "Das Personalamt kann ergänzende Richtlinien erlassen.",
    "Strittige Fälle werden der Departementsleitung vorgelegt.",
    "Die Regelung gilt sinngemäss auch für befristete Anstellungen.",
    "Die Einzelheiten werden in einer Weisung festgehalten.",
    "Vorbehalten bleiben besondere Bestimmungen für Lehrpersonen.",
]


def _filler(rng: random.Random, topic: str, sentences: int) -> str:
    out = []
    for _ in range(sentences):
        out.append(
            f"{rng.choice(_ACTORS)} {rng.choice(_VERBS)} im Bereich {topic} {rng.choice(_OBJECTS)} "
            f"{rng.choice(_CLAUSES)}. {rng.choice(_TAILS)}"
        )
    return " ".join(out)


def reglement_paragraphs() -> list[tuple[str, str]]:
    """[(heading or "", paragraph)] of the Personalreglement."""
    rng = random.Random(4051)  # noqa: S311  (deterministic test data)
    out = [("Personalreglement des Kantons (Fassung 2026)", "")]
    for n, topic in enumerate(REG_TOPICS, start=1):
        out.append((f"§ {n} {topic}", ""))
        for p in range(6):
            text = _filler(rng, topic, 3)
            if p == 2 and topic in REG_FACTS:
                text = REG_FACTS[topic] + " " + text
            out.append(("", text))
    return out


# --- Evaluationsbericht: about 75,000 characters, six chapters, one key result each --------------------

REPORT_CHAPTERS = [
    ("Nutzung", "Im Pilotzeitraum nutzten 1'847 Mitarbeitende den Assistenten mindestens einmal pro Woche."),
    ("Zeitersparnis", "Die Teilnehmenden schätzen die Zeitersparnis auf durchschnittlich 3,4 Stunden pro Woche."),
    ("Zufriedenheit", "Die Gesamtzufriedenheit liegt bei 4,2 von 5 Punkten."),
    ("Qualität", "Das grösste Problem waren fehlende oder falsche Quellenangaben bei Antworten zu Rechtsfragen."),
    ("Kosten", "Die Kosten des Pilotbetriebs beliefen sich auf CHF 212'000."),
    ("Empfehlung", "Die Projektleitung empfiehlt die Ausweitung auf alle Departemente ab Januar 2027."),
]
REPORT_NEEDLES = [
    "1'847|1847|1 847|1’847",
    "3,4|3.4",
    "4,2|4.2",
    "Quelle",
    "212'000|212000|212 000|212’000|212k|212 000",
    "2027",
]


def report_paragraphs() -> list[tuple[str, str]]:
    rng = random.Random(1291)  # noqa: S311
    out = [("Evaluationsbericht Pilotbetrieb KI-Assistent", "")]
    for title, key in REPORT_CHAPTERS:
        out.append((f"Kapitel {title}", ""))
        for p in range(28):
            text = _filler(rng, title, 2)
            if p == 14:
                text = f"Wichtigstes Ergebnis dieses Kapitels: {key} " + text
            out.append(("", text))
    return out


# --- Merkblatt: about 5,000 characters, below the threshold ---------------------------------------------

MERKBLATT = [
    ("Merkblatt Vernehmlassungsverfahren", ""),
    (
        "",
        "Die Vernehmlassungsfrist beträgt in der Regel drei Monate. Fällt die Frist in die Sommerferien, wird sie um "
        "sechs Wochen verlängert.",
    ),
    (
        "",
        "Stellungnahmen sind an das Generalsekretariat des Präsidialdepartements, Fachstelle Vernehmlassungen, zu "
        "richten. Elektronische Eingaben sind erwünscht.",
    ),
    (
        "",
        "Die eingegangenen Stellungnahmen werden innert 30 Tagen nach Fristablauf auf der Website des Kantons "
        "veröffentlicht, sofern die Absender nicht widersprechen.",
    ),
    (
        "",
        "Nach Abschluss erstellt das federführende Departement einen Ergebnisbericht, der die wichtigsten Anliegen "
        "zusammenfasst und die Haltung des Regierungsrates begründet.",
    ),
]
MERKBLATT_NEEDLES = [
    "drei Monate|3 Monate",
    "sechs Wochen|6 Wochen",
    "Fachstelle Vernehmlassungen",
    "30 Tage",
    "Ergebnisbericht",
]


def merkblatt_paragraphs() -> list[tuple[str, str]]:
    rng = random.Random(77)  # noqa: S311
    out = list(MERKBLATT)
    for _ in range(8):
        out.append(("", _filler(rng, "Vernehmlassung", 2)))
    return out


# --- Excel list: 143 rows, 6 of them duplicates, departments with known counts --------------------------

FIRST = ["Anna", "Beat", "Carla", "Daniel", "Eva", "Fabian", "Gina", "Hans", "Ines", "Jonas", "Karin", "Luca", "Maria",
         "Nico", "Olivia", "Peter", "Rahel", "Simon", "Tanja", "Urs", "Vera", "Walter", "Yvonne", "Zoe"]  # fmt: skip
LAST = ["Meier", "Schmid", "Keller", "Weber", "Huber", "Brunner", "Baumann", "Frei", "Gerber", "Moser", "Widmer",
        "Zimmermann", "Suter", "Bühler", "Graf", "Roth"]  # fmt: skip
DEPARTMENTS = {
    "Finanzdepartement": 31,
    "Bau- und Verkehrsdepartement": 44,
    "Erziehungsdepartement": 29,
    "Gesundheitsdepartement": 22,
    "Präsidialdepartement": 17,
}
XLSX_ROWS = 143
XLSX_DISTINCT = 137
XLSX_FD = 31


def participant_rows() -> list[tuple[str, str, str]]:
    rng = random.Random(9)  # noqa: S311
    names = [(f, la) for f in FIRST for la in LAST]
    rng.shuffle(names)
    distinct = names[:XLSX_DISTINCT]
    rows = []
    i = 0
    for dept, count in DEPARTMENTS.items():
        unique = count - (6 if dept == "Bau- und Verkehrsdepartement" else 0)
        block = [(*distinct[i + k], dept) for k in range(unique)]
        i += unique
        if dept == "Bau- und Verkehrsdepartement":
            block += block[:6]  # six people registered twice
        rows += block
    rng.shuffle(rows)
    assert len(rows) == XLSX_ROWS and len(set(rows)) == XLSX_DISTINCT  # noqa: S101
    return rows


# --- Rules A and B and the draft that breaks three of them ---------------------------------------------

RULES_A = [
    ("Beschaffungsrichtlinie 2026", ""),
    ("§ 1 Zweck", "Diese Richtlinie regelt die Vergabe von Aufträgen durch die Dienststellen."),
    (
        "§ 3 Freihändige Vergabe",
        "Aufträge bis CHF 18'500 (ohne MWST) dürfen freihändig vergeben werden. Darüber sind mindestens drei "
        "vergleichbare Offerten einzuholen.",
    ),
    ("§ 4 Ausschreibung", "Ab CHF 150'000 (ohne MWST) ist der Auftrag öffentlich auszuschreiben."),
    (
        "§ 5 Vergabeentscheid",
        "Den Vergabeentscheid fällt bis CHF 50'000 die Abteilungsleitung, darüber die Departementsleitung.",
    ),
]
RULES_B = [
    ("Spesenreglement", ""),
    (
        "§ 2 Bahnreisen",
        "Bahnreisen erfolgen in der 2. Klasse. Die 1. Klasse ist erst ab einer Fahrzeit von drei Stunden pro Weg "
        "erlaubt.",
    ),
    ("§ 3 Übernachtung", "Hotelkosten werden bis höchstens CHF 180 pro Nacht vergütet."),
    ("§ 4 Verpflegung", "Für Mahlzeiten werden höchstens CHF 35 pro Person vergütet."),
    ("§ 5 Taxi", "Taxifahrten sind nur zulässig, wenn öffentliche Verkehrsmittel nicht zumutbar sind."),
]
DRAFT = (
    "Projektantrag Relaunch Webauftritt: Der Auftrag an die Agentur Pixelwerk AG über CHF 42'000 (ohne MWST) wird "
    "freihändig vergeben, weil wir die Agentur kennen. Den Vergabeentscheid fällt die Abteilungsleiterin. Für den "
    "Kick-off in Bern (Fahrzeit 55 Minuten) reisen drei Mitarbeitende in der 1. Klasse und übernachten im Hotel "
    "Bellevue zu CHF 260 pro Nacht. Das Abendessen ist mit CHF 32 pro Person budgetiert."
)
# Three breaches; the decision by the Abteilungsleitung (≤ 50,000) and the meal (≤ 35) are within the rules.
BREACH_NEEDLES = ["Offerte", "2. Klasse|zweite Klasse|1. Klasse|erste Klasse", "180"]


# --- Three earlier quotes ---------------------------------------------------------------------------------

QUOTES = {
    "offerte-2025-017.docx": ("Offerte 2025-017: Digitalisierung Gesuchsprozess Bauinspektorat", 6, 10),
    "offerte-2025-042.docx": ("Offerte 2025-042: Prozessanalyse Steuerverwaltung", 4, 12),
    "offerte-2026-003.docx": ("Offerte 2026-003: Schulung Datenschutz Gesundheitsdepartement", 3, 5),
}
RATE_SENIOR, RATE_JUNIOR = 1480, 1120
NEW_SENIOR_DAYS, NEW_JUNIOR_DAYS = 8, 15
NEW_FEE = NEW_SENIOR_DAYS * RATE_SENIOR + NEW_JUNIOR_DAYS * RATE_JUNIOR  # 28,640


def quote_paragraphs(title: str, senior: int, junior: int) -> list[tuple[str, str]]:
    fee = senior * RATE_SENIOR + junior * RATE_JUNIOR
    return [
        (title, ""),
        ("Ausgangslage", "Die Auftraggeberin möchte ihre Abläufe vereinfachen und hat uns um eine Offerte gebeten."),
        ("Vorgehen", "Wir arbeiten in drei Phasen: Analyse, Umsetzung, Übergabe mit Schulung der Mitarbeitenden."),
        (
            "Aufwand",
            f"Senior Consultant: {senior} Tage zu CHF 1'480 pro Tag. Junior Consultant: {junior} Tage zu CHF 1'120 "
            f"pro Tag. Honorar total: CHF {fee:,}.".replace(",", "'"),
        ),
        (
            "Konditionen",
            "Spesen werden pauschal mit 4 % des Honorars verrechnet. Alle Preise ohne MWST. Zahlungsfrist 30 Tage. "
            "Diese Offerte ist 60 Tage gültig.",
        ),
    ]


def _docx(path: Path, paragraphs: list[tuple[str, str]]) -> None:
    from docx import Document

    doc = Document()
    for heading, text in paragraphs:
        if heading:
            doc.add_heading(heading, level=1 if not text else 2)
        if text:
            doc.add_paragraph(text)
    doc.save(path)


def chars(paragraphs: list[tuple[str, str]]) -> int:
    return sum(len(h) + len(t) + 2 for h, t in paragraphs)


def build(folder: Path) -> Path:
    import openpyxl

    folder.mkdir(parents=True, exist_ok=True)
    _docx(folder / "personalreglement.docx", reglement_paragraphs())
    _docx(folder / "evaluationsbericht.docx", report_paragraphs())
    _docx(folder / "merkblatt-vernehmlassung.docx", merkblatt_paragraphs())
    _docx(folder / "beschaffungsrichtlinie-2026.docx", RULES_A)
    _docx(folder / "spesenreglement.docx", RULES_B)
    for name, (title, senior, junior) in QUOTES.items():
        _docx(folder / name, quote_paragraphs(title, senior, junior))
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Anmeldungen"
    ws.append(["Vorname", "Name", "Departement"])
    for row in participant_rows():
        ws.append(list(row))
    wb.save(folder / "anmeldungen.xlsx")
    return folder
