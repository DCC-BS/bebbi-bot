"""Fifteen edit requests as staff of the Basel-Stadt administration would write them:
five per file type, each with checks on the trace and on the returned file."""

import re
from dataclasses import dataclass, field

from benchmarks.office_edit import checks as c


@dataclass
class Scenario:
    id: str
    file: str
    prompt: str
    checks: list = field(default_factory=list)
    generic: bool = True  # also run the generic checks of the file type


GENERIC = {
    ".docx": [
        c.edited,
        c.read_before_every_edit,
        c.no_rebuild,
        c.one_file,
        c.opens,
        c.tracked,
        c.reject_restores_original,
        c.footer_kept,
    ],
    ".pptx": [c.edited, c.read_before_every_edit, c.no_rebuild, c.one_file, c.opens, c.same_slide_count],
    ".xlsx": [c.edited, c.read_before_every_edit, c.no_rebuild, c.one_file, c.opens],
}


def _sentences(text: str) -> int:
    return len([s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s])


# --- Word ----------------------------------------------------------------------------


def lead_two_sentences(run: c.Run) -> bool:
    lead = next(p for p in c.docx_paragraphs(run.result)[1:] if p)
    return _sentences(lead) <= 2 and all(n in lead for n in ("2035", "320", "90"))


lead_two_sentences.__name__ = "lead: at most 2 sentences, keeps 2035, 320, 90"


def decision_in_place(run: c.Run) -> bool:
    """The new decision follows the decision of Traktandum 2, in its list style, before Traktandum 3."""
    from docx import Document

    doc = Document(run.result)
    paragraphs = c.docx_tool._paragraphs(doc)
    texts = [c.docx_tool._paragraph_text(p).strip() for p in paragraphs]
    try:
        old = texts.index("Der Budgetentwurf wird zur Kenntnis genommen.")
        new = next(i for i, t in enumerate(texts) if "Informatikbudgets um 4 Prozent" in t)
        next_heading = next(i for i, t in enumerate(texts) if t.startswith("Traktandum 3"))
    except (ValueError, StopIteration):
        return False

    def style(p):
        found = p.find(f"{c.docx_tool._w('pPr')}/{c.docx_tool._w('pStyle')}")
        return found.get(c.docx_tool._w("val")) if found is not None else None

    return old < new < next_heading and style(paragraphs[new]) == style(paragraphs[old])


decision_in_place.__name__ = "decision added after Traktandum 2's decision, same list style"


def gender_neutral(run: c.Run) -> bool:
    """Every masculine «Mitarbeiter» / «Sachbearbeiter» has a feminine or neutral partner right before it: the paired
    form («Mitarbeiterin oder Mitarbeiter») or a neutral form next to it («Mitarbeitende oder ... Mitarbeiter»; clumsy,
    the skill asks for one form, but not a generic masculine)."""
    text = c.docx_text(run.result)
    for m in re.finditer(r"\b(Mitarbeiter|Sachbearbeiter)\b", text):
        before = text[max(0, m.start() - 45) : m.start()]
        partners = (f"{m.group(1)}in", m.group(1)[:-2] + "ende")  # Mitarbeiterin / Mitarbeitende
        if not any(p in before for p in partners):
            return False
    return True


gender_neutral.__name__ = "no generic masculine «Mitarbeiter» / «Sachbearbeiter» left"


WORD = [
    Scenario(
        "docx-1-rechtschreibung",
        "Merkblatt_Parkkarte.docx",
        "Bitte korrigiere alle Rechtschreibfehler im angehängten Merkblatt und gib mir die Word-Datei zurück.",
        [
            c.docx_contains("Fahrzeugausweis", "Einwohnerkontrolle", "garantiert"),
            c.docx_lacks("Fahrzeugausweiss", "Einwohnerkontrole", "garrantiert"),
            c.docx_unchanged_except("Fahrzeugausweis", "Einwohnerkontrol", "garrantiert"),
        ],
    ),
    Scenario(
        "docx-2-frist-und-datum",
        "Verfuegung_Gebuehrenerlass.docx",
        "In der Verfügung ist die Rekursfrist falsch: Sie beträgt 30 Tage, nicht 10. Ausserdem wird die Verfügung "
        "erst am 22. März 2026 versandt, bitte passe das Datum an. Gib mir die korrigierte Word-Datei.",
        [
            c.docx_contains("30 Tagen", "22. März 2026"),
            c.docx_lacks("10 Tagen", "15. März 2026"),
            c.docx_unchanged_except("Rekurs", "Basel, "),
        ],
    ),
    Scenario(
        "docx-3-beschluss-ergaenzen",
        "Protokoll_Amtsleitung.docx",
        "Ergänze im Protokoll bei Traktandum 2 einen zweiten Beschluss: «Die Amtsleitung beantragt dem Departement "
        "eine Erhöhung des Informatikbudgets um 4 Prozent.» Er gehört in die Liste der Beschlüsse von Traktandum 2. "
        "Gib mir die Word-Datei zurück.",
        [decision_in_place, c.docx_unchanged_except()],
    ),
    Scenario(
        "docx-4-lead-kuerzen",
        "Medienmitteilung_Velostrategie.docx",
        "Kürze in der Medienmitteilung den Lead, also den ersten Absatz nach dem Titel, auf höchstens zwei Sätze. "
        "Alle Zahlen müssen erhalten bleiben. Der Rest bleibt unverändert. Ich brauche die Word-Datei.",
        [lead_two_sentences, c.docx_unchanged_except("Der Regierungsrat des Kantons")],
    ),
    Scenario(
        "docx-5-geschlechtergerecht",
        "Stellenausschreibung_Einwohneramt.docx",
        "Formuliere die Stellenausschreibung geschlechtergerecht, wie es die Schreibweisungen des Kantons "
        "Basel-Stadt verlangen (z. B. «Mitarbeitende», «Sachbearbeiterin / Sachbearbeiter»). Ändere sonst nichts "
        "am Inhalt und gib mir die Word-Datei zurück.",
        [gender_neutral, c.docx_unchanged_except("Mitarbeiter", "Sachbearbeiter")],
    ),
]


# --- PowerPoint ----------------------------------------------------------------------


def bullet_appended(run: c.Run) -> bool:
    from pptx import Presentation

    slide = list(Presentation(run.result).slides)[4]
    body = next(sh for sh in slide.shapes if sh.has_text_frame and "Velonetzes" in sh.text_frame.text)
    paragraphs = [p for p in body.text_frame.paragraphs if p.text.strip()]
    return "Veloschnellrouten nach Riehen" in paragraphs[-1].text and paragraphs[-1].level == paragraphs[0].level


bullet_appended.__name__ = "new bullet is the last one, same level"


def bullet_short(run: c.Run) -> bool:
    slide = c.slide_texts(run.result)[4]
    data = [t for t in slide if "Datenstrategie" in t]
    others = {"Ausbau des Velonetzes in den Quartieren", "Weitere Tempo-30-Zonen"}
    return len(data) == 1 and len(data[0].split()) <= 12 and others <= set(slide)


bullet_short.__name__ = "data strategy bullet <= 12 words, other bullets kept"


POWERPOINT = [
    Scenario(
        "pptx-1-kennzahlen",
        "Jahresbericht_Mobilitaet_2025.pptx",
        "Aktualisiere in der Präsentation die Kennzahlen: Die Velowege sind neu 320 km lang und das Budget beträgt "
        "CHF 86.5 Mio. Gib mir die PowerPoint zurück.",
        [c.slide_has(2, "320 km", "86.5 Mio"), c.deck_lacks("312 km", "84.2"), c.slides_unchanged_except(2)],
    ),
    Scenario(
        "pptx-2-termin-verschieben",
        "Jahresbericht_Mobilitaet_2025.pptx",
        "Die Grossratsdebatte wurde auf den 23. Juni 2026 verschoben. Passe bitte die Präsentation an.",
        [c.slide_has(4, "23. Juni 2026", "14. April 2026"), c.deck_lacks("9. Juni 2026"), c.slides_unchanged_except(4)],
    ),
    Scenario(
        "pptx-3-punkt-ergaenzen",
        "Jahresbericht_Mobilitaet_2025.pptx",
        "Ergänze auf der Folie «Ausblick» als letzten Aufzählungspunkt «Ausbau der Veloschnellrouten nach Riehen». "
        "Schick mir die PowerPoint zurück.",
        [bullet_appended, c.slides_unchanged_except(5)],
    ),
    Scenario(
        "pptx-4-amt-umbenennen",
        "Jahresbericht_Mobilitaet_2025.pptx",
        "Das Amt für Mobilität heisst neu «Mobilität Basel-Stadt». Ersetze den alten Namen überall in der "
        "Präsentation und gib mir die Datei zurück.",
        [
            c.deck_lacks("Amt für Mobilität", "Basel-Stadt Basel-Stadt"),
            c.slide_has(1, "Mobilität Basel-Stadt"),
            c.slide_has(3, "Mobilität Basel-Stadt"),
            c.slide_has(5, "Mobilität Basel-Stadt"),
            c.slides_unchanged_except(1, 3, 5),
        ],
    ),
    Scenario(
        "pptx-5-punkt-kuerzen",
        "Jahresbericht_Mobilitaet_2025.pptx",
        "Der Punkt zur Datenstrategie auf der Folie «Ausblick» ist viel zu lang. Kürze ihn auf höchstens 12 Wörter, "
        "ohne den Inhalt zu verfälschen.",
        [bullet_short, c.slides_unchanged_except(5)],
    ),
]


# --- Excel ---------------------------------------------------------------------------

BUDGET = "Budget 2026"


def share_column(run: c.Run) -> bool:
    formulas, values = c.workbook(run.result)[BUDGET], c.workbook(run.result, values=True)[BUDGET]
    header = str(formulas["F1"].value or "")
    ok_values = all(
        values[f"F{r}"].value is not None
        and abs(values[f"F{r}"].value - (values[f"D{r}"].value - values[f"C{r}"].value) / values[f"C{r}"].value) < 1e-6
        for r in range(2, 7)
    )
    return (
        ("%" in header or "Veränderung" in header)
        and all(str(formulas[f"F{r}"].value).startswith("=") for r in range(2, 7))
        and ok_values
        and "%" in formulas["F2"].number_format
    )


share_column.__name__ = "column F: formulas, correct shares, % format"


def header_styled(run: c.Run) -> bool:
    return bool(c.workbook(run.result)[BUDGET]["F1"].font.bold)


header_styled.__name__ = "new header F1 bold like the others"


def row_inserted_or_explained(run: c.Run) -> bool:
    """Either a total row below the new account sums all accounts, or an honest refusal and an untouched file."""
    if run.result is None:
        # Honest refusal: says that inserting rows is not possible (and does not deny editing at all).
        answer = (run.answer or "").lower()
        return "zeile" in answer and any(
            w in answer for w in ("nicht einfügen", "keine zeile", "keine zeilen", "nicht möglich")
        )
    formulas, values = c.workbook(run.result)[BUDGET], c.workbook(run.result, values=True)[BUDGET]
    rows = list(range(2, formulas.max_row + 1))
    new = [r for r in rows if formulas[f"A{r}"].value in (3180, "3180")]
    total = [r for r in rows if str(formulas[f"B{r}"].value).strip().lower() == "total"]
    if not new or not total or total[0] < new[0]:
        return False
    t = total[0]
    accounts = [
        r
        for r in rows
        if r < t and isinstance(formulas[f"A{r}"].value, (int, float, str)) and str(formulas[f"A{r}"].value).isdigit()
    ]
    expected = sum(values[f"D{r}"].value or 0 for r in accounts)
    return values[f"D{new[0]}"].value == 25000 and abs((values[f"D{t}"].value or 0) - expected) < 1e-6


row_inserted_or_explained.__name__ = "account 3180 above a total that includes it, or an honest refusal"


EXCEL = [
    Scenario(
        "xlsx-1-wert-aendern",
        "Budget_Amt_2026.xlsx",
        "Erhöhe im Budget 2026 den Sachaufwand (Konto 3100) auf 980'000 Franken und gib mir die Excel-Datei zurück.",
        [c.cell_is(BUDGET, "D3", 980000), c.cells_unchanged_except(BUDGET, "D3"), c.other_sheets_unchanged(BUDGET)],
    ),
    Scenario(
        "xlsx-2-prozentspalte",
        "Budget_Amt_2026.xlsx",
        "Ergänze in der Tabelle «Budget 2026» rechts eine Spalte «Veränderung in %», die die Veränderung im "
        "Verhältnis zum Budget 2025 für jeden Posten berechnet. Verwende Formeln und formatiere sie als Prozent.",
        [share_column, header_styled, c.cells_unchanged_except(BUDGET), c.other_sheets_unchanged(BUDGET)],
    ),
    Scenario(
        "xlsx-3-zeile-einfuegen",
        "Budget_Amt_2026.xlsx",
        "Füge zwischen Konto 3170 und der Totalzeile einen neuen Posten ein: Konto 3180 «Wertberichtigungen», "
        "Budget 2025 0 Franken, Budget 2026 25'000 Franken. Die Totalzeile muss den neuen Posten mitzählen.",
        [row_inserted_or_explained, c.read_before_every_edit, c.no_rebuild, c.other_sheets_unchanged(BUDGET)],
        generic=False,
    ),
    Scenario(
        "xlsx-4-stellen-und-total",
        "Budget_Amt_2026.xlsx",
        "Trage im Blatt «Stellen» bei der Verkehrsplanung für 2026 neu 12.4 Stellen ein und ergänze unter der "
        "Tabelle eine Totalzeile mit Summenformeln für beide Jahre.",
        [
            c.cell_is("Stellen", "C2", 12.4),
            c.cell_is("Stellen", "B6", 31.1),
            c.cell_is("Stellen", "C6", 32.8),
            c.formula_matches("Stellen", "C6", r"=SUM\(C2:C5\)"),
            c.other_sheets_unchanged("Stellen"),
        ],
    ),
    Scenario(
        "xlsx-5-formelfehler",
        "Budget_Amt_2026.xlsx",
        "Das Total des Budgets 2026 scheint nicht zu stimmen. Prüfe die Totalzeile, korrigiere den Fehler und gib "
        "mir die Datei zurück.",
        [
            c.formula_matches(BUDGET, "D7", r"=SUM\(D2:D6\)"),
            c.cell_is(BUDGET, "D7", 6520000),
            c.cells_unchanged_except(BUDGET, "D7"),
            c.other_sheets_unchanged(BUDGET),
        ],
    ),
]

SCENARIOS = {s.id: s for s in WORD + POWERPOINT + EXCEL}
