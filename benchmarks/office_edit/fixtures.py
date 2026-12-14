"""Test documents for the office edit benchmark: what staff of the Basel-Stadt
administration typically upload. Built with python-docx, python-pptx and openpyxl,
then saved once through LibreOffice (when installed), so the XML has the run
fragmentation of documents that went through an office suite.

Each document carries what its scenarios need: planted typos, a wrong deadline, a
wrong SUM range, names to replace.
"""

import shutil
import subprocess
import tempfile
from pathlib import Path

FOOTER = "Kanton Basel-Stadt"


def merkblatt(path: Path) -> None:
    from docx import Document

    doc = Document()
    doc.sections[0].footer.paragraphs[0].text = f"{FOOTER} · Bau- und Verkehrsdepartement · Amt für Mobilität"
    doc.add_heading("Merkblatt Parkkarte für Anwohnende", 0)
    doc.add_heading("1. Zweck", 1)
    p = doc.add_paragraph("Dieses Merkblatt erklärt, wer eine Anwohnerparkkarte beantragen kann und welche ")
    p.add_run("Unterlagen").bold = True
    p.add_run(" dafür nötig sind. Die Karte berechtigt zum unbeschränkten Parkieren in der blauen Zone des Quartiers.")
    doc.add_heading("2. Voraussetzungen", 1)
    doc.add_paragraph(
        "Antragsberechtigt sind Personen mit Wohnsitz im Kanton Basel-Stadt, die ein auf sie eingelöstes Fahrzeug besitzen."
    )
    doc.add_paragraph("Gültiger Fahrzeugausweiss", style="List Bullet")
    doc.add_paragraph("Wohnsitzbestätigung der Einwohnerkontrole", style="List Bullet")
    doc.add_paragraph("Bei Firmenfahrzeugen: Bestätigung des Arbeitgebers", style="List Bullet")
    doc.add_heading("3. Gebühren und Fristen", 1)
    doc.add_paragraph(
        "Die Gebühr wird jährlich erhoben. Der Antrag muss spätestens 30 Tage vor Ablauf der bisherigen Karte "
        "eingereicht werden, andernfalls kann keine lückenlose Gültigkeit garrantiert werden."
    )
    doc.add_paragraph("Bei Fragen wenden Sie sich an die Kontaktstelle Parkieren, Telefon 061 267 00 00.")
    doc.save(path)


def verfuegung(path: Path) -> None:
    from docx import Document

    doc = Document()
    doc.sections[0].footer.paragraphs[0].text = f"{FOOTER} · Finanzdepartement · Steuerverwaltung"
    doc.add_heading("Verfügung", 0)
    doc.add_paragraph("betreffend Gesuch um Erlass der Gebühr für die Steuerbescheinigung 2025")
    doc.add_heading("Sachverhalt", 1)
    doc.add_paragraph(
        "Mit Schreiben vom 3. Februar 2026 ersucht die Gesuchstellerin um Erlass der Gebühr von CHF 80 für die "
        "Ausstellung einer Steuerbescheinigung. Sie begründet ihr Gesuch mit einer vorübergehenden finanziellen Notlage."
    )
    doc.add_heading("Erwägungen", 1)
    doc.add_paragraph(
        "Gemäss § 12 der Gebührenverordnung kann die Gebühr ganz oder teilweise erlassen werden, wenn ihre Bezahlung "
        "eine unzumutbare Härte bedeuten würde. Die eingereichten Unterlagen belegen eine solche Härte."
    )
    doc.add_heading("Entscheid", 1)
    doc.add_paragraph("Die Gebühr von CHF 80 wird vollständig erlassen.", style="List Number")
    doc.add_paragraph("Es werden keine Verfahrenskosten erhoben.", style="List Number")
    doc.add_heading("Rechtsmittelbelehrung", 1)
    doc.add_paragraph(
        "Gegen diese Verfügung kann innert 10 Tagen seit Zustellung beim Finanzdepartement schriftlich Rekurs "
        "erhoben werden. Der Rekurs ist zu begründen."
    )
    doc.add_paragraph("Basel, 15. März 2026")
    doc.add_paragraph("Steuerverwaltung Basel-Stadt")
    doc.save(path)


def protokoll(path: Path) -> None:
    from docx import Document

    doc = Document()
    doc.sections[0].footer.paragraphs[0].text = f"{FOOTER} · Präsidialdepartement · Statistisches Amt"
    doc.add_heading("Protokoll der Sitzung der Amtsleitung vom 4. März 2026", 0)
    table = doc.add_table(rows=4, cols=2)
    table.style = "Light Grid Accent 1"
    for row, (name, role) in enumerate([
        ("Name", "Funktion"),
        ("Lea Meier", "Amtsleiterin (Vorsitz)"),
        ("Jonas Weber", "Leiter Datenmanagement"),
        ("Sara Huber", "Leiterin Publikationen"),
    ]):
        table.cell(row, 0).text, table.cell(row, 1).text = name, role
    doc.add_heading("Traktandum 1: Jahresplanung 2026", 1)
    doc.add_paragraph("Die Amtsleitung bespricht die Schwerpunkte der Jahresplanung.")
    doc.add_paragraph("Beschlüsse:")
    doc.add_paragraph("Die Jahresplanung wird verabschiedet.", style="List Bullet")
    doc.add_heading("Traktandum 2: Budget 2027", 1)
    doc.add_paragraph("Jonas Weber stellt den Budgetentwurf vor. Die Informatikkosten steigen um 6 Prozent.")
    doc.add_paragraph("Beschlüsse:")
    doc.add_paragraph("Der Budgetentwurf wird zur Kenntnis genommen.", style="List Bullet")
    doc.add_heading("Traktandum 3: Varia", 1)
    doc.add_paragraph("Keine Wortmeldungen.")
    doc.add_paragraph("Für das Protokoll: Sara Huber")
    doc.save(path)


def medienmitteilung(path: Path) -> None:
    from docx import Document

    doc = Document()
    doc.sections[0].footer.paragraphs[0].text = f"{FOOTER} · Medienmitteilung · Bau- und Verkehrsdepartement"
    doc.add_heading("Regierungsrat verabschiedet neue Velostrategie", 0)
    doc.add_paragraph(
        "Der Regierungsrat des Kantons Basel-Stadt hat die neue Velostrategie verabschiedet. Bis 2035 soll das "
        "Velonetz auf 320 Kilometer wachsen. Dafür sind Investitionen von rund 90 Millionen Franken vorgesehen. "
        "Die Strategie wurde in einem breiten Mitwirkungsverfahren mit Quartiervereinen und Verbänden erarbeitet."
    )
    doc.add_paragraph(
        "Im Zentrum stehen sichere und durchgehende Verbindungen zwischen den Quartieren sowie in die Nachbargemeinden. "
        "Drei neue Veloschnellrouten verbinden Basel mit Riehen, Allschwil und Muttenz."
    )
    doc.add_paragraph(
        "Die Umsetzung erfolgt etappenweise. Erste Massnahmen werden bereits 2027 im Gundeldinger Quartier umgesetzt."
    )
    doc.add_heading("Auskunft", 2)
    doc.add_paragraph("Bau- und Verkehrsdepartement, Kommunikation, Telefon 061 267 91 91")
    doc.save(path)


def stellenausschreibung(path: Path) -> None:
    from docx import Document

    doc = Document()
    doc.sections[0].footer.paragraphs[0].text = f"{FOOTER} · Justiz- und Sicherheitsdepartement · Bevölkerungsdienste"
    doc.add_heading("Sachbearbeiter Einwohneramt (80\u2013100 %)", 0)
    doc.add_paragraph(
        "Die Bevölkerungsdienste und Migration sind die erste Anlaufstelle für die Einwohnerinnen und Einwohner des "
        "Kantons. Für unser Team am Schalter suchen wir per 1. Juni 2026 einen motivierten Mitarbeiter."
    )
    doc.add_heading("Ihre Aufgaben", 1)
    for line in (
        "Beratung der Kundinnen und Kunden am Schalter und am Telefon",
        "Bearbeitung von An- und Abmeldungen",
        "Zusammenarbeit mit jedem Mitarbeiter im Team und mit anderen Ämtern",
    ):
        doc.add_paragraph(line, style="List Bullet")
    doc.add_heading("Ihr Profil", 1)
    doc.add_paragraph(
        "Sie haben eine kaufmännische Ausbildung und Erfahrung als Sachbearbeiter in einer Verwaltung. Als "
        "Mitarbeiter in unserem Team arbeiten Sie exakt und behalten auch bei hohem Andrang die Ruhe."
    )
    doc.add_heading("Wir bieten", 1)
    doc.add_paragraph("Flexible Arbeitszeiten, Weiterbildung und ein modernes Arbeitsumfeld im Spiegelhof.")
    doc.save(path)


def praesentation(path: Path) -> None:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[0])
    s.shapes.title.text = "Jahresbericht 2025"
    s.placeholders[1].text = "Amt für Mobilität Basel-Stadt"
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Kennzahlen 2025"
    tf = s.placeholders[1].text_frame
    tf.text = "Velowege: 312 km"
    for line in ("ÖV-Passagiere: 128 Mio.", "Budget: CHF 84.2 Mio.", "Mitarbeitende: 96"):
        tf.add_paragraph().text = line
    s = prs.slides.add_slide(prs.slide_layouts[5])
    s.shapes.title.text = "Projekte"
    table = s.shapes.add_table(3, 3, Inches(0.5), Inches(1.8), Inches(9), Inches(1.5)).table
    for r, row in enumerate([
        ("Projekt", "Federführung", "Abschluss"),
        ("Veloschnellroute Riehen", "Amt für Mobilität", "2027"),
        ("Tempo 30 Quartiere", "Kantonspolizei", "2026"),
    ]):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Termine"
    tf = s.placeholders[1].text_frame
    tf.text = "Vernehmlassung: 14. April 2026"
    tf.add_paragraph().text = "Grossratsdebatte: 9. Juni 2026"
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Ausblick"
    tf = s.placeholders[1].text_frame
    tf.text = "Ausbau des Velonetzes in den Quartieren"
    tf.add_paragraph().text = (
        "Einführung einer neuen Datenstrategie mit gemeinsamen Standards für Verkehrszählungen, einem zentralen "
        "Datenportal und jährlichem Monitoring durch das Amt für Mobilität"
    )
    tf.add_paragraph().text = "Weitere Tempo-30-Zonen"
    prs.save(path)


def budget(path: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "Budget 2026"
    ws.append(["Konto", "Bezeichnung", "Budget 2025", "Budget 2026", "Veränderung"])
    rows = [
        (3000, "Personalaufwand", 4_200_000, 4_350_000),
        (3100, "Sachaufwand", 950_000, 910_000),
        (3130, "Dienstleistungen Dritter", 620_000, 700_000),
        (3150, "Informatik", 480_000, 520_000),
        (3170, "Reisekosten und Spesen", 45_000, 40_000),
    ]
    for i, (konto, name, a, b) in enumerate(rows, start=2):
        ws.append([konto, name, a, b, f"=D{i}-C{i}"])
    # Total row; D7 deliberately misses the last account (scenario xlsx-5).
    ws.append([None, "Total", "=SUM(C2:C6)", "=SUM(D2:D5)", "=D7-C7"])
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="DDEBF7")
    for cell in ws[7]:
        cell.font = Font(bold=True)
    for row in ws.iter_rows(min_row=2, min_col=3, max_col=5):
        for cell in row:
            cell.number_format = "#,##0"
    ws.column_dimensions["B"].width = 28
    stellen = wb.create_sheet("Stellen")
    stellen.append(["Abteilung", "Stellen 2025", "Stellen 2026"])
    for name, a, b in [
        ("Verkehrsplanung", 11.2, 11.8),
        ("Velo und Fussverkehr", 6.5, 7.0),
        ("Parkierung", 9.0, 9.0),
        ("Stab", 4.4, 4.4),
    ]:
        stellen.append([name, a, b])
    for cell in stellen[1]:
        cell.font = Font(bold=True)
    wb.create_sheet("Quellen")["A1"] = "Finanzplan 2026, Stand Juni 2025"
    wb.save(path)


BUILDERS = {
    "Merkblatt_Parkkarte.docx": merkblatt,
    "Verfuegung_Gebuehrenerlass.docx": verfuegung,
    "Protokoll_Amtsleitung.docx": protokoll,
    "Medienmitteilung_Velostrategie.docx": medienmitteilung,
    "Stellenausschreibung_Einwohneramt.docx": stellenausschreibung,
    "Jahresbericht_Mobilitaet_2025.pptx": praesentation,
    "Budget_Amt_2026.xlsx": budget,
}


def build(folder: Path, roundtrip: bool = True) -> Path:
    """Write all fixtures into folder; save them once through LibreOffice when available."""
    folder.mkdir(parents=True, exist_ok=True)
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    with tempfile.TemporaryDirectory() as tmp:
        for name, builder in BUILDERS.items():
            raw = Path(tmp) / name
            builder(raw)
            if roundtrip and soffice:
                subprocess.run(  # noqa: S603  (fixed argument list)
                    [
                        soffice,
                        "--headless",
                        f"-env:UserInstallation=file://{tmp}/profile",
                        "--convert-to",
                        raw.suffix[1:],
                        "--outdir",
                        str(folder),
                        str(raw),
                    ],
                    capture_output=True,
                    check=True,
                    timeout=120,
                )
            else:
                shutil.copy(raw, folder / name)
    return folder
