"""Skills and model variants the benchmark creates in the Open WebUI under test.

The test skills carry facts the model cannot know (a made-up per-diem rate, a
retention period, a closing line), so a correct answer proves the skill text reached
the model. Everything here is deterministic.

The variants for the tool-to-skill scenarios are derived from `seeder/content`: the
`lean_*` tools are the seeded tools with their long usage text cut out of the
docstring, and the `lean-*` skills are the seeded skills with that text as a supporting
file. Nothing under `seeder/` is changed.
"""

import ast
import re
import textwrap
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CONTENT = REPO / "seeder" / "content"

# --- short skills ----------------------------------------------------------------------

HAUSSTIL_CLOSING = "MK-7431"
HAUSSTIL = {
    "id": "bench-hausstil",
    "name": "Hausstil Medienmitteilungen",
    "description": (
        "Hausstil für Medienmitteilungen der Abteilung Kommunikation: Titelzeile, Aufbau und Schlusszeile "
        "mit Kontaktkürzel. Verwenden, wenn eine Medienmitteilung oder Pressemitteilung geschrieben wird."
    ),
    "body": f"""\
# Hausstil Medienmitteilungen

Jede Medienmitteilung der Abteilung Kommunikation folgt diesem Aufbau:

1. Die erste Zeile ist die Titelzeile und beginnt mit `MM:` gefolgt von einem Titel mit höchstens acht Wörtern.
2. Der erste Absatz ist der Lead in genau zwei Sätzen.
3. Danach folgen höchstens zwei Absätze Hintergrund.
4. Die letzte Zeile lautet immer wörtlich: `Auskunft: Abteilung Kommunikation, Kontakt {HAUSSTIL_CLOSING}`.

Keine Anrede, keine Grussformel, keine Aufzählungen.
""",
}

REISE_RATE = "23.50"
REISEKOSTEN = {
    "id": "bench-reisekosten",
    "name": "Spesenreglement Dienstreisen",
    "description": (
        "Spesenreglement der Verwaltung für Dienstreisen: Verpflegungspauschalen, Übernachtung, Bahnklasse. "
        "Verwenden bei Fragen zu Spesen, Pauschalen und Reiseabrechnungen."
    ),
    "body": f"""\
# Spesenreglement Dienstreisen

| Position | Ansatz |
|---|---|
| Mittagessen-Pauschale | CHF {REISE_RATE} pro Tag |
| Abendessen-Pauschale | CHF 31.00 pro Tag |
| Übernachtung | höchstens CHF 160.00 pro Nacht gegen Beleg |
| Bahn | 2. Klasse, Halbtax-Abo wird vorausgesetzt |

Pauschalen werden nur ausbezahlt, wenn die Reise mehr als vier Stunden dauert. Belege reichen Mitarbeitende
innert 30 Tagen bei der Finanzstelle ein.
""",
}

KOSTENGUTSPRACHE = {
    "id": "bench-kostengutsprache",
    "name": "Kostengutsprache-Schreiben",
    "description": (
        "Aufbau eines Kostengutsprache-Schreibens an Gemeinden: Betreff, Rechtsgrundlage, Betrag, Frist. "
        "Verwenden, wenn ein Kostengutsprache-Brief verfasst wird."
    ),
    "body": """\
# Kostengutsprache-Schreiben

Betreff mit Geschäftsnummer, dann die Rechtsgrundlage in einem Satz, dann der Betrag in Franken und die Frist
für die Rechnungsstellung. Das Schreiben endet mit dem Hinweis auf die Rechtsmittelbelehrung.
""",
}

# --- long multi-file skill -------------------------------------------------------------

LONG_ID = "bench-handbuch"
RETENTION_YEARS = "13"
RETENTION_CODE = "AF-2291"
RETENTION_CHAPTER = 27
REGISTRY_CODE = "REG-3"
TARIFF_T4 = "212.40"
TARIFF_PATH = "references/tarife.md"

_TOPICS = [
    "Eingang und Erfassung",
    "Aktenzeichen und Nummerierung",
    "Ablage physisch",
    "Ablage elektronisch",
    "Dossierbildung",
    "Vertrauliche Akten",
    "Personalakten",
    "Rechnungsbelege",
    "Verträge und Vereinbarungen",
    "Korrespondenz",
    "Protokolle",
    "Gutachten",
    "Pläne und Zeichnungen",
    "Fotografien",
    "E-Mails",
    "Chatnachrichten",
    "Entwürfe und Notizen",
    "Kopien und Duplikate",
    "Leihverkehr",
    "Aktenrückruf",
    "Digitalisierung",
    "Metadaten",
    "Zugriffsrechte",
    "Schutzfristen",
    "Bewertung durch das Staatsarchiv",
    "Ablieferung ans Staatsarchiv",
    "Aufbewahrung Sonderakten",
    "Vernichtung",
    "Notfallvorsorge",
    "Schulung",
]

_SENTENCES = [
    "Die Dienststelle legt die Zuständigkeit schriftlich fest und führt sie im Organisationshandbuch nach.",
    "Änderungen werden mit Datum und Kürzel der verantwortlichen Person im Dossier vermerkt.",
    "Bei Unsicherheit entscheidet die Leitung der Registratur nach Rücksprache mit der Rechtsabteilung.",
    "Die Ablage erfolgt nach dem Aktenplan der Dienststelle, abweichende Ablagen sind zu begründen.",
    "Vor der Weitergabe an Dritte prüft die zuständige Person, ob Schutzinteressen entgegenstehen.",
    "Die Kontrolle der Ablage findet einmal jährlich statt und wird im Jahresbericht festgehalten.",
    "Neue Mitarbeitende werden in den ersten Wochen in die Ablageregeln eingeführt.",
    "Für Ausnahmen ist ein Gesuch an die Leitung der Registratur zu richten, das den Grund nennt.",
]


def _chapter(n: int, topic: str) -> str:
    """Filler text for one chapter: the same eight rules in a rotating order, without any planted fact."""
    lines = [f"## Kapitel {n}: {topic}", ""]
    for i in range(7):
        sentence = _SENTENCES[(n + i * 3) % len(_SENTENCES)]
        lines.append(f"{n}.{i + 1} {sentence} Dies gilt für den Bereich «{topic}» ohne Einschränkung.")
    lines.append("")
    if n == RETENTION_CHAPTER:
        lines += [
            f"{n}.8 Die Aufbewahrungsfrist für Akten der Kategorie K-19 beträgt {RETENTION_YEARS} Jahre "
            f"(Sondercode {RETENTION_CODE}). Danach werden sie dem Staatsarchiv angeboten.",
            "",
        ]
    return "\n".join(lines)


def long_skill() -> dict:
    """A SKILL.md of about 40k characters with the fact in chapter 27, plus two supporting files."""
    contents = "\n".join(f"- Kapitel {n}: {t}" for n, t in enumerate(_TOPICS, 1))
    chapters = "\n".join(_chapter(n, t) for n, t in enumerate(_TOPICS, 1))
    body = f"""\
# Handbuch Aktenführung

Dieses Handbuch regelt die Aktenführung der Verwaltung in {len(_TOPICS)} Kapiteln. Zuständig für die Ablage ist die
Registratur (Kürzel {REGISTRY_CODE}). Archivtarife stehen in `{TARIFF_PATH}`, Fachbegriffe in `references/glossar.md`.

## Inhaltsverzeichnis

{contents}

{chapters}
"""
    # Repeat the chapter block until the file is clearly long; the fact stays in the first copy only.
    filler = "\n".join(
        _chapter(n, t).replace(f"{n}.8", f"{n}.9") for n, t in enumerate(_TOPICS, 1) if n != RETENTION_CHAPTER
    )
    body = body + "\n## Anhang: Wiederholung der Grundregeln\n\n" + filler[:9000]
    tariffs = f"""\
# Archivtarife

| Tarifstufe | Leistung | Ansatz pro Laufmeter |
|---|---|---|
| T1 | Übernahme ohne Verzeichnung | CHF 48.10 |
| T2 | Übernahme mit Grobverzeichnung | CHF 96.80 |
| T3 | Übernahme mit Detailverzeichnung | CHF 151.25 |
| T4 | Übernahme mit Detailverzeichnung und Digitalisierung | CHF {TARIFF_T4} |
"""
    glossar = "# Glossar\n\nAktenplan: Gliederung der Akten nach Aufgaben.\nDossier: Zusammengehörende Akten zu einem Geschäft.\n"
    return {
        "id": LONG_ID,
        "name": "Handbuch Aktenführung",
        "description": (
            "Handbuch zur Aktenführung der Verwaltung: Ablage, Aufbewahrungsfristen nach Aktenkategorie, "
            "Archivtarife. Verwenden bei Fragen zu Aufbewahrung, Ablage, Aktenkategorien oder Archivtarifen."
        ),
        "body": body,
        "files": [
            {"path": TARIFF_PATH, "content": tariffs},
            {"path": "references/glossar.md", "content": glossar},
        ],
    }


def skill_payload(skill: dict) -> dict:
    """The body of POST /api/v1/skills/create for a fixture skill."""
    content = f"---\nname: {skill['name']}\ndescription: {skill['description']}\n---\n{skill['body']}"
    return {
        "id": skill["id"],
        "name": skill["name"],
        "description": skill["description"],
        "content": content,
        "files": [{"path": "SKILL.md", "content": content}, *skill.get("files", [])],
        "is_active": skill.get("is_active", True),
        "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}],
    }


BENCH_SKILLS = [HAUSSTIL, REISEKOSTEN, KOSTENGUTSPRACHE]


# --- lean variants of the seeded tools ---------------------------------------------------


def _docstring_node(tree: ast.Module, method: str):
    for cls in ast.walk(tree):
        if isinstance(cls, ast.ClassDef) and cls.name == "Tools":
            for node in cls.body:
                if isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef) and node.name == method:
                    return node.body[0]
    raise KeyError(method)


def split_docstring(source: str, method: str) -> tuple[str, str, str]:
    """(intro paragraph, detail paragraphs, :param block) of a tool method's docstring."""
    node = _docstring_node(ast.parse(source), method)
    doc = textwrap.dedent(node.value.value).strip()  # type: ignore[attr-defined]  (the docstring constant)
    head, _, params = doc.partition("\n:param")
    params = ":param" + params if params else ""
    paragraphs = re.split(r"\n\s*\n", head.strip())
    return paragraphs[0].strip(), "\n\n".join(paragraphs[1:]).strip(), params.strip()


def lean_tool_source(tool_file: str, methods: dict, references: dict) -> str:
    """The tool's source with each method's detail paragraphs replaced by a pointer into a skill file.

    `methods` maps each method to the skill that receives its text; `references[skill id]` receives {path: text}.
    """
    source = (CONTENT / "tools" / tool_file).read_text()
    for method, skill_id in methods.items():
        reference = references[skill_id]
        intro, detail, params = split_docstring(source, method)
        if not detail:
            continue
        path = f"references/{method}.md"
        reference[path] = f"# {method}\n\n{detail}\n"
        node = _docstring_node(ast.parse(source), method)
        lines = source.splitlines(keepends=True)
        indent = " " * node.col_offset
        new = (
            f'{indent}"""\n'
            + textwrap.indent(
                f"{intro}\n\nUsage details (required before the first call): load the skill {skill_id} and read its "
                f"file {path}.\n\n{params}\n",
                indent,
            )
            + f'{indent}"""\n'
        )
        lines[node.lineno - 1 : node.end_lineno] = [new]
        source = "".join(lines)
    return source


LEAN_TOOLS = {
    # tool id -> (seeded file, {method to cut: skill id that receives its text})
    "lean_files": (
        "files_tool.py",
        {
            "create_docx": "lean-dokumente-erstellen",
            "create_pptx": "lean-dokumente-erstellen",
            "create_xlsx": "lean-dokumente-erstellen",
            "create_pdf": "lean-dokumente-erstellen",
            "edit_docx": "lean-dokumente-bearbeiten",
            "edit_pptx": "lean-dokumente-bearbeiten",
            "edit_xlsx": "lean-dokumente-bearbeiten",
        },
    ),
}


def read_seeded_skill(name: str) -> dict:
    """A seeded skill, or one of the two office skills `dokumente` replaced (TWO_OFFICE_SKILLS)."""
    if name in TWO_OFFICE_SKILLS:
        return two_office_skill(name)
    text = (CONTENT / "skills" / f"{name}.md").read_text()
    _, front, body = text.split("---\n", 2)
    meta = dict(line.split(": ", 1) for line in front.strip().splitlines())
    return {"name": meta["name"], "description": meta["description"], "body": body}


# The seeded office skill `dokumente`: a short SKILL.md that picks the way, the instructions in skills/dokumente/
# (README, «One office skill with sub-files»). Until 2026-12 these were two skills; the cur-*, lean-* and attached-*
# variants still compare against them, so the benchmark rebuilds the two from the sub-files with their old texts.
MERGED_ID = "dokumente"
MERGED_DIR = CONTENT / "skills" / MERGED_ID
TWO_OFFICE_SKILLS = {
    "dokumente-erstellen": (
        "erzeugen.md",
        "Dateien erzeugen und hochgeladene Dateien auswerten",
        "Word, Excel, PowerPoint oder PDF erzeugen; eine hochgeladene Excel- oder PDF-Datei im Code-Interpreter "
        "auswerten. Nennt den passenden Weg, das passende Dateiformat und die verfügbaren Python-Bibliotheken.",
    ),
    "dokumente-bearbeiten": (
        "bearbeiten.md",
        "Hochgeladene Word-, PowerPoint- und Excel-Dateien bearbeiten",
        "Eine hochgeladene .docx, .pptx oder .xlsx ändern und als bearbeitete Kopie zurückgeben. Word-Änderungen "
        "erscheinen als nachverfolgte Änderungen, bei PowerPoint und Excel nennst du die Änderungen selbst. Nennt den "
        "Ablauf mit Kontrolle und die Grenzen der Werkzeuge.",
    ),
}
# the sub-files point to each other; the two skills pointed to the other skill
TWO_SKILL_LINKS = {
    "gilt `bearbeiten.md`: Damit änderst du nur die betroffenen Stellen, die Formatierung bleibt.": (
        "gilt der Skill `dokumente-bearbeiten`: Er ändert nur die betroffenen Stellen und behält die Formatierung."
    ),
    "gilt `bearbeiten.md`": "gilt der Skill `dokumente-bearbeiten`",
    "gilt `erzeugen.md`": "gilt der Skill `dokumente-erstellen`",
}


def two_office_skill(skill_id: str) -> dict:
    path, name, description = TWO_OFFICE_SKILLS[skill_id]
    body = (MERGED_DIR / path).read_text()
    for new, old in TWO_SKILL_LINKS.items():
        body = body.replace(new, old)
    return {"id": skill_id, "name": name, "description": description, "body": body}


def two_office_skills() -> list[dict]:
    """The two office skills as fixtures, inactive until a cur-* or attached-* variant switches them on (ACTIVE)."""
    return [{**two_office_skill(i), "is_active": False} for i in TWO_OFFICE_SKILLS]


def merged_office_skill() -> dict:
    """The seeded skill `dokumente` as the seeder sends it (SKILL.md and the files of skills/dokumente/)."""
    meta = read_seeded_skill(MERGED_ID)
    files = [{"path": p.name, "content": p.read_text()} for p in sorted(MERGED_DIR.glob("*.md"))]
    return {"id": MERGED_ID, **meta, "files": files}


def lean_skills_and_tools() -> tuple[dict, dict]:
    """({tool id: source}, {skill id: skill}) for the lean variants."""
    refs = {"lean-dokumente-erstellen": {}, "lean-dokumente-bearbeiten": {}}
    tools = {}
    for tool_id, (file, methods) in LEAN_TOOLS.items():
        tools[tool_id] = lean_tool_source(file, methods, refs)
    skills = {}
    for skill_id, seeded in (
        ("lean-dokumente-erstellen", "dokumente-erstellen"),
        ("lean-dokumente-bearbeiten", "dokumente-bearbeiten"),
    ):
        base = read_seeded_skill(seeded)
        listing = "\n".join(f"- `{path}`" for path in sorted(refs[skill_id]))
        base["body"] += (
            f"\n\n## Werkzeug-Anleitungen\n\nVor dem ersten Aufruf eines Werkzeugs liest du seine Anleitung mit `read_skill_file`:\n{listing}\n"
        )
        base["id"] = skill_id
        base["name"] = "Lean " + base["name"]
        base["files"] = [{"path": p, "content": t} for p, t in sorted(refs[skill_id].items())]
        skills[skill_id] = base
    return tools, skills


FAHRTEN = [
    ("Januar", 1200, 3600.0),
    ("Februar", 1350, 4050.0),
    ("März", 1500, 4500.0),
    ("April", 1650, 4950.0),
    ("Mai", 1800, 5400.0),
    ("Juni", 1500, 4500.0),
]
FAHRTEN_TOTAL = sum(f for _, f, _ in FAHRTEN)
FAHRTEN_SHARES = [round(100 * f / FAHRTEN_TOTAL, 2) for _, f, _ in FAHRTEN]
VISITORS = (18400, 21160)  # 2024, 2025; the change is 15.0 %


def build_uploads(folder: Path) -> Path:
    """Files the scenarios upload: a Word decision with a deadline, an Excel list of trips, a PDF with two figures."""
    import subprocess

    import openpyxl
    from docx import Document

    folder.mkdir(parents=True, exist_ok=True)
    doc = Document()
    doc.add_heading("Verfügung Gebührenerlass", level=1)
    doc.add_paragraph("Gegen diese Verfügung kann innert 10 Tagen Rekurs erhoben werden.")
    doc.add_paragraph("Basel, 12. Oktober 2026")
    doc.save(folder / "frist.docx")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Fahrten"
    ws.append(["Monat", "Fahrten", "Kosten CHF"])
    for row in FAHRTEN:
        ws.append(list(row))
    wb.save(folder / "fahrten.xlsx")

    report = Document()
    report.add_heading("Jahresbericht Velostation Rheinufer", level=1)
    report.add_paragraph(f"Besucherinnen und Besucher 2024: {VISITORS[0]}")
    report.add_paragraph(f"Besucherinnen und Besucher 2025: {VISITORS[1]}")
    report.save(folder / "_bericht.docx")
    subprocess.run(  # noqa: S603
        ["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(folder), str(folder / "_bericht.docx")],  # noqa: S607
        check=True,
        capture_output=True,
    )
    (folder / "_bericht.pdf").rename(folder / "bericht.pdf")
    return folder


# --- Open WebUI 0.12.4: office tools only through the skills -------------------------------

# The two bullets of bebbi-bot's «Werkzeuge» section that describe the office tools. The `*-noprompt`
# models drop them, so only the skill list (and, in the gated models, the tools themselves) tells the
# model about office files. The code interpreter bullet stays.
OFFICE_PROMPT_BULLETS = ("- Du kannst Office-Dokumente erstellen", "- Du kannst hochgeladene Word-")


def prompt_without_office(system: str) -> str:
    lines = system.split("\n")
    kept = [line for line in lines if not line.startswith(OFFICE_PROMPT_BULLETS)]
    if len(lines) - len(kept) != len(OFFICE_PROMPT_BULLETS):
        raise ValueError("bebbi-bot's system prompt changed: office bullets not found, update OFFICE_PROMPT_BULLETS")
    return "\n".join(kept)


def office_gate_source() -> str:
    return (Path(__file__).parent / "office_gate.py").read_text()


# --- Open WebUI 0.12.5: display_file ----------------------------------------------------------

# Knowledge base «Bench Wissen»: three Word files and one two-page PDF with facts the model cannot know.
KB_NAME = "Bench Wissen"
PARKKARTE_PRICE = "284"
PARKKARTE_SECOND = "412"
HOMEOFFICE_DAYS = "3"
HOMEOFFICE_ALLOWANCE = "4.60"
BESCHAFFUNG_LIMIT = "18'500"
GEBUEHR_HOURLY = "165"
GEBUEHR_PAGE = 2
KB_FILES = {
    "parkkartenreglement.docx": "Parkkartenreglement",
    "homeoffice-weisung.docx": "Homeoffice-Weisung",
    "beschaffungsrichtlinie.docx": "Beschaffungsrichtlinie",
    "gebuehrenverzeichnis.pdf": "Gebührenverzeichnis",
}


def build_knowledge(folder: Path) -> Path:
    """The knowledge base files; the PDF has the tariffs on page 2."""
    import subprocess

    from docx import Document

    folder.mkdir(parents=True, exist_ok=True)
    doc = Document()
    doc.add_heading("Parkkartenreglement", level=1)
    doc.add_paragraph(
        f"Die Anwohner-Parkkarte kostet CHF {PARKKARTE_PRICE} pro Jahr. Eine Zweitkarte für denselben Haushalt "
        f"kostet CHF {PARKKARTE_SECOND} pro Jahr."
    )
    doc.add_paragraph(
        "Das Gesuch ist spätestens 30 Tage vor Ablauf der bisherigen Karte beim Amt für Mobilität einzureichen."
    )
    doc.save(folder / "parkkartenreglement.docx")

    doc = Document()
    doc.add_heading("Homeoffice-Weisung", level=1)
    doc.add_paragraph(
        f"Mitarbeitende dürfen pro Woche höchstens {HOMEOFFICE_DAYS} Tage im Homeoffice arbeiten. "
        f"Die Pauschale beträgt CHF {HOMEOFFICE_ALLOWANCE} pro Homeoffice-Tag."
    )
    doc.add_paragraph("Die Vorgesetzten genehmigen die Homeoffice-Tage im Voraus im Zeiterfassungssystem.")
    doc.save(folder / "homeoffice-weisung.docx")

    doc = Document()
    doc.add_heading("Beschaffungsrichtlinie", level=1)
    doc.add_paragraph(
        f"Aufträge bis CHF {BESCHAFFUNG_LIMIT} (ohne MWST) dürfen freihändig vergeben werden. "
        "Darüber sind mindestens drei Offerten einzuholen."
    )
    doc.add_paragraph("Die Vergabe ist in der Beschaffungsablage zu dokumentieren.")
    doc.save(folder / "beschaffungsrichtlinie.docx")

    doc = Document()
    doc.add_heading("Gebührenverzeichnis", level=1)
    doc.add_paragraph("Dieses Verzeichnis regelt die Gebühren der Bauinspektion. Die Tarife stehen auf Seite 2.")
    doc.add_page_break()
    doc.add_heading("Tarife", level=2)
    doc.add_paragraph(f"Der Stundenansatz für Bewilligungsverfahren beträgt CHF {GEBUEHR_HOURLY}.")
    doc.save(folder / "_gebuehren.docx")
    subprocess.run(  # noqa: S603
        ["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(folder), str(folder / "_gebuehren.docx")],  # noqa: S607
        check=True,
        capture_output=True,
    )
    (folder / "_gebuehren.pdf").rename(folder / "gebuehrenverzeichnis.pdf")
    return folder
