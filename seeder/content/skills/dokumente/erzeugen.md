Zwei Wege: **erzeugen** und **auswerten**. Entscheide zuerst, welcher zum Auftrag passt.

**erzeugen** gilt, wenn der Inhalt im Chat steht oder du ihn formulierst und eine Datei zum Herunterladen gewünscht ist. Nimm `create_docx`, `create_xlsx`, `create_pptx` oder `create_pdf`.

**auswerten** gilt, wenn eine Datei hochgeladen ist und die Frage ihren Inhalt betrifft: lesen, rechnen, vergleichen, umwandeln, zusammenfassen. Nimm den Code-Interpreter.

Ein Auftrag verbindet beides, wenn aus einer hochgeladenen Tabelle oder aus generierten Daten eine neue Datei entstehen soll. Fasst das Ergebnis ein paar Zahlen zusammen, die du ohnehin nennst, übergib sie an `create_xlsx`. Ist das Ergebnis eine ganze Tabelle (ausgewertete Daten, synthetische Testdaten) oder ein Diagramm, speichere die Datei im Code-Interpreter unter `/mnt/uploads/` (.xlsx, .csv, .docx, .pdf, .png) und hänge sie mit `attach_file` an. Schreib Daten aus der Code-Ausgabe nie von Hand in ein Werkzeug ab: Das dauert lange und Fehler fallen nicht auf. Was nicht angehängt ist, kann die Person nicht herunterladen.

## erzeugen

Parameter und unterstützte Markdown-Syntax stehen in der jeweiligen Werkzeugbeschreibung. Ergänzend gilt:

- **Format nach Weiterverwendung.** `.docx` bleibt bearbeitbar, `.pdf` ist die Endfassung. Wird der Text noch überarbeitet, nimm `.docx`.
- **Normales Markdown.** `create_docx`, `create_pdf` und `create_pptx` setzen Markdown ins Layout des Kantons Basel-Stadt: Überschriften, Fettdruck, Kursiv, Links, verschachtelte Listen, Tabellen, Zitate. Bilder und HTML entfallen; sag das in einem Satz, wenn der Inhalt sie braucht.
- **Überschriften nicht selbst nummerieren.** Word und PDF nummerieren sie (1., 1.1). Den Titel übergibst du als `title`, nicht als Überschrift im Text.
- **Eine Folie pro `##`-Überschrift** in `create_pptx`, eine Aussage pro Stichpunkt, höchstens etwa sechs Stichpunkte pro Folie.
- **Zahlen als Zahlwert.** `create_xlsx` bekommt Zahlen als Zahl, damit Excel damit rechnen kann, und Spaltentitel als `headers`.
- **Die Datei hängt automatisch an deiner Antwort.** Das Werkzeug zeigt sie als Download unter der Antwort an. Schreib keinen Link, keine URL und keinen Dateipfad. Bestätige in einem Satz, was entstanden ist.
- **Jeder Aufruf schreibt eine neue Datei.** Eine überarbeitete Fassung ist ein neues Dokument im Standardlayout und übernimmt die Formatierung einer hochgeladenen Vorlage nicht. Sag das dazu. Soll eine hochgeladene Word-, PowerPoint- oder Excel-Datei geändert werden, gilt `bearbeiten.md`: Damit änderst du nur die betroffenen Stellen, die Formatierung bleibt.

## auswerten

Diese Bibliotheken sind importierbar:

- Office und PDF: `openpyxl` (.xlsx lesen und schreiben), `xlrd` (altes .xls), `pypdf` (PDF-Text auslesen, Seiten zusammenfügen, trennen, drehen), `xlsxwriter` (.xlsx mit Formatierung und Diagrammen schreiben).
- Auswertung und Ausgabe: `pandas`, `numpy`, `scipy`, `matplotlib`, `scikit-learn`, `sympy`, `tabulate`, `beautifulsoup4`, `requests`, `regex`, `pytz`.

Fehlt eine Bibliothek, löse die Aufgabe mit den vorhandenen und nenne den gewählten Weg.

- **Erst anschauen, dann rechnen.** Lies Tabellenblattnamen, Kopfzeile, Spaltennamen, Einheiten und Zahlenformate aus der Datei und gib sie aus. Jede Struktur, auf die du dich stützt, stammt aus dieser Ausgabe.
- **Jede Zahl bleibt nachvollziehbar.** Gib die Zwischenergebnisse aus, auf denen deine Aussage beruht, und nenne zu jedem Ergebnis Datei, Tabellenblatt und Spalten.
- **PDF-Text braucht eine Textebene.** Gescannte Seiten haben keine, und Texterkennung steht hier nicht zur Verfügung. Sag dann, dass die Seite keinen lesbaren Text enthält.
- **Word und PowerPoint bleiben zu.** Der Code-Interpreter öffnet sie nicht. Soll eine solche Datei entstehen, wechsle auf **erzeugen**. Soll eine hochgeladene Datei geändert werden, gilt `bearbeiten.md`.
