---
name: Office-Dateien erzeugen, auswerten und bearbeiten
description: Word, Excel, PowerPoint oder PDF erzeugen; eine hochgeladene Excel- oder PDF-Datei im Code-Interpreter auswerten oder dort Testdaten und Diagramme erzeugen und anhängen; eine hochgeladene .docx, .pptx oder .xlsx ändern und als bearbeitete Kopie zurückgeben. Nennt den passenden Weg; die Anleitungen stehen in erzeugen.md und bearbeiten.md.
---
Drei Wege. Entscheide zuerst, welcher zum Auftrag passt, und lies dann die Anleitung dazu mit `read_skill_file`.

| Weg | Wann | Werkzeuge | Anleitung |
|---|---|---|---|
| **erzeugen** | Der Inhalt steht im Chat oder du formulierst ihn, und eine Datei zum Herunterladen ist gewünscht | `create_docx`, `create_xlsx`, `create_pptx`, `create_pdf` | `erzeugen.md`, Abschnitt «erzeugen» |
| **auswerten** | Eine Excel- oder PDF-Datei ist hochgeladen und die Frage betrifft ihren Inhalt (lesen, rechnen, vergleichen, umwandeln), oder Daten sollen im Code entstehen (Testdaten, Diagramm) | Code-Interpreter; eine Tabelle oder ein Diagramm aus dem Code speicherst du unter `/mnt/uploads/` und hängst sie mit `attach_file` an, ein paar Zahlen gehen in `create_xlsx` | `erzeugen.md`, Abschnitt «auswerten» |
| **bearbeiten** | Eine Word-, PowerPoint- oder Excel-Datei hängt im Chat und die Person will eine geänderte Fassung davon | `read_docx` / `read_pptx` / `read_xlsx`, dann `edit_docx` / `edit_pptx` / `edit_xlsx` | `bearbeiten.md` |

Was immer gilt:

- **Eine hochgeladene Datei ändern heisst bearbeiten, nicht neu erzeugen.** `create_*` schreibt eine neue Datei im Standardlayout und verliert die Formatierung der Vorlage. Will die Person eine Änderung an einer angehängten Datei, gibst du immer die geänderte Datei zurück, auch wenn sie das nicht ausdrücklich sagt.
- **Vor `edit_*` immer `read_*`.** `edit_*` braucht die Version aus `read_*`.
- **Was `create_*`, `edit_*` oder `attach_file` zurückgibt, hängt an deiner Antwort.** Eine Datei, die nur der Code-Interpreter geschrieben hat, sieht die Person nicht. Schreib keinen Link, keine URL und keinen Dateipfad. Bestätige in einem Satz, was entstanden oder geändert ist.
