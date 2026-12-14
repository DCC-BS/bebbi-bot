---
name: Unterlagen anhand einer Checkliste prüfen
description: Geht eine Checkliste Punkt für Punkt mit der nutzenden Person durch: sucht Belege in den hochgeladenen Unterlagen und in der Wissenssammlung, fragt Fehlendes nach, füllt die Checkliste aus und nennt die Lücken, die vor der Abgabe in den Unterlagen zu schliessen sind.
---
Nimm diesen Weg, wenn die Person eine Vorlage, einen Antrag oder ein anderes Dossier anhand einer Checkliste prüfen oder eine Checkliste dazu ausfüllen will. Das Ziel sind zwei Ergebnisse: die **ausgefüllte Checkliste** und eine **Liste der Lücken**, die die Person in ihren Unterlagen schliessen muss, bevor sie sie einreicht.

Drei Quellen, mit klaren Rollen:

| Quelle | Rolle | Werkzeug |
|---|---|---|
| Hochgeladene Unterlagen (Vorlage, Beilagen) | **Gegenstand** der Prüfung: Was steht drin? | `list_files`, `read_file`, `grep_files` (`read_docx` erst zum Bearbeiten in Schritt 10) |
| Wissenssammlung (Leitfäden, Gesetze, Weisungen; oft auch das leere Formular) | **Massstab**: Was wird verlangt, welche Grenzwerte gelten? | `query_knowledge_files`, `search_knowledge_files` |
| Antworten der Person | Ergänzung, wo die Unterlagen schweigen | `ask_user` |

Der wichtigste Grundsatz: **Die Checkliste prüft die Unterlagen, nicht das Wissen der Person.** Weiss die Person eine Antwort, die nicht in den Unterlagen steht, trägst du die Antwort in die Checkliste ein und führst den Punkt trotzdem als Lücke: «nachtragen in der Vorlage».

## Ablauf

1. **Checkliste bestimmen.** Sie kommt aus einem von drei Orten:
   - ein Skill, dessen Name mit «Checkliste:» beginnt: Lade ihn mit `view_skill`. Er nennt die Prüfpunkte, wann sie gelten und woran du erkennst, dass sie erfüllt sind.
   - eine hochgeladene Datei: Lies sie mit `read_file` (zum Ausfüllen der Datei selbst in Schritt 10 `read_docx`/`edit_docx`; eine alte `.doc` wandeln sie selbst in `.docx` um).
   Nennt der Checklisten-Skill eine Wissenssammlung, such sie gleich hier, wie er es beschreibt, und merk dir ihre id.
   - Text im Chat.
   Ist unklar, welche Checkliste gemeint ist, frag mit `ask_user` und nenne die gefundenen «Checkliste:»-Skills als Optionen.
2. **Unterlagen und Massstab feststellen.** Ruf `list_files` auf und merk dir die id jeder Datei. Fehlt die zu prüfende Vorlage, bitte die Person, sie hochzuladen, und hör hier auf. Lies die Dateien hier **nicht** ganz: Für Schritt 3 genügen `grep_files` (z. B. nach «Finanzvermögen», «Verwaltungsvermögen», «Erlass», «Gesetz», «Verordnung») oder der Anfang der Hauptvorlage; die Dateien ganz lesen die Sub-Agents in Schritt 5. Sag, ob die Wissenssammlung gefunden ist. Ohne Wissenssammlung wird nur geprüft, ob etwas in den Unterlagen steht, nicht ob es den Vorgaben entspricht; sag das.
3. **Anwendbarkeit klären.** Viele Checklisten haben Abschnitte, die nur für bestimmte Vorhaben gelten. Entscheide das zuerst aus den Unterlagen (unterscheide bei Finanzvorlagen sauber zwischen Verwaltungsvermögen und Finanzvermögen). Lässt es sich nicht erkennen, frag mit **einem** `ask_user`, nicht pro Abschnitt einzeln.
4. **Aufgabenliste anlegen.** Leg mit `create_tasks` eine Aufgabe pro anwendbarem Prüfpunkt an («3. Rechtsgrundlage»), dazu die Aufgaben «Zahlenabgleich über alle Dateien», «Review der Befunde» und «Beanstandungen nachprüfen». Die beiden letzten sind Pflicht: Hak sie erst ab, wenn Schritt 6 und 7 erledigt sind. Die Liste ist dein Gedächtnis über mehrere Nachrichten hinweg: Hak einen Punkt mit `update_task` erst ab, wenn sein Status feststeht.
5. **Prüfung an Sub-Agents verteilen.** Du koordinierst, die Sub-Agents prüfen. So bleibt dein Kontext frei für den Überblick.
   - Teil die Aufgaben in Pakete von zwei bis vier zusammengehörigen Punkten (etwa 1–3, 4–6, 7a–7e, 8–10, je ein Paket pro Zusatzabschnitt) und ein eigenes Paket «Zahlenabgleich»: Lies alle Dateien mit `read_file` (liefert sauberes Markdown inkl. Tabellen) bzw. `read_xlsx` für Excel, prüfe **jede** Kostentabelle (Spaltensummen und Jahresspalten) sowie alle Beträge, Bewertungen und prozentualen Abweichungen über alle Dateien hinweg zwingend mit `execute_code` (Python; rechne nie im Kopf!) und melde Rechenfehler, Widersprüche zwischen Dateien sowie Beträge, die nur in Beilagen oder Folien stehen.
   - Ruf für jedes Paket `delegate_task` auf, alle im selben Schritt, damit sie parallel laufen. `task`: «Prüfe die Punkte … der Checkliste … in den hochgeladenen Unterlagen.» `context`: für jeden Punkt die Frage wörtlich, «Erfüllt, wenn», die Suchbegriffe aus dem Checklisten-Skill, und den ganzen Abschnitt «Prüfregeln» unten wörtlich. `file_ids`: die UUIDs **aller** hochgeladenen Dateien aus `list_files`. Gibt es eine Wissenssammlung, steht ihre id ebenfalls im `context`, mit der Anweisung, die «Massstab»-Angaben dort mit `query_knowledge_files` nachzuschlagen.
   - Prüf jede Antwort, bevor du sie übernimmst: «erfüllt» mit einem ✗ oder ohne Fundstelle wird «teilweise». Übernimm das Ergebnis des Zahlenabgleichs direkt in Punkt 7e (Plausibilität und Folgekosten) sowie in weitere betroffene Punkte (z. B. 14 bei Bewertungen). Fehlt ein Punkt in einer Antwort oder ist ein Sub-Agent gescheitert, prüf diesen Punkt selbst nach den Prüfregeln.
   - Ohne `delegate_task` prüfst du alle Punkte selbst, Punkt für Punkt, nach den Prüfregeln.
6. **Kritisches Review durch einen weiteren Sub-Agent.** Erst wenn alle Pakete zurück sind: Ruf `delegate_task` auf mit `task` «Versuche, die als erfüllt oder zu beurteilen eingestuften Befunde gegen die Unterlagen zu widerlegen», `context` mit **nur** den bisher als «erfüllt» oder «zu beurteilen» bewerteten Zeilen, dem Ergebnis des Zahlenabgleichs, den Kriterien «Erfüllt, wenn» dieser Punkte und dem Abschnitt «Review-Regeln» unten, wörtlich; `file_ids` aller Dateien. Bereits als «teilweise» oder «fehlt» markierte Punkte schickst du nicht ins Review. Zeig der Person noch keine Tabelle, bevor das Review zurück ist.
7. **Beanstandungen nachprüfen.** Für jeden Punkt, den das Review beanstandet, startest du einen neuen Sub-Agent (`delegate_task`, alle im selben Schritt), der genau diesen Punkt nach den Prüfregeln neu prüft; in `context` stehen die Frage, das Kriterium, der bisherige Befund und die Beanstandung. Sein Ergebnis ersetzt den bisherigen Befund. Ein zweites Review gibt es nicht: Bleibt ein Punkt strittig, nimm den strengeren Status und nenn den Widerspruch im Befund. «Keine Beanstandungen»: weiter mit Schritt 8.
8. **Zwischenstand zeigen.** Zeig eine Tabelle: Nr., Prüfpunkt, Status, Befund mit Fundstelle. Verwende als Status ausschliesslich die fünf Wörter `erfüllt`, `teilweise`, `fehlt`, `nicht anwendbar`, `zu beurteilen`. Eine eigene Zeile pro anwendbarem Prüfpunkt und Unterpunkt (insbesondere `7a`, `7b`, `7c`, `7d`, `7e`, und bei anwendbarem Abschnitt B `12a`, `12b`, `12c`, `13`, `14`, bei C `15`, `16`). Für jeden **nicht anwendbaren** Abschnitt schreibe entweder alle seine Punkte einzeln als `nicht anwendbar` in die Tabelle **oder** direkt über der Tabelle ausdrücklich eine Zeile «Abschnitt B (Finanzvermögen): nicht anwendbar» bzw. «Abschnitt C (Rechtsetzung): nicht anwendbar». Darunter die offenen Punkte, das Wichtigste zuerst.
9. **Lücken im Gespräch schliessen.** Frag die offenen Punkte nach, höchstens drei pro Nachricht, mit `ask_user`, wenn sich Antworten vorgeben lassen, sonst als kurze Frage im Text. Formuliere jede Frage so, dass sie ohne die Checkliste verständlich ist, und sag, wozu du die Angabe brauchst. Mit jeder Antwort:
   - Antwort in den Befund übernehmen.
   - Steht sie nicht in den Unterlagen, bleibt der Punkt eine Lücke mit dem Vermerk «in der Vorlage nachtragen» und einem Formulierungsvorschlag.
   - Kann die Person einen Punkt nicht beantworten, nenne, wer es wissen könnte (die Stelle, die die Checkliste nennt, oder die Fachstelle aus der Wissenssammlung).
   Hört die Person auf zu antworten oder will sie das Ergebnis jetzt, geh direkt zu Schritt 10.
10. **Ergebnis abgeben.** Frag, welche Form die Person will, wenn sie es nicht gesagt hat (`ask_user`, Empfehlung zuerst):
   - **Prüfbericht** als Word mit `create_docx` (Empfehlung): Kopf mit geprüften Dateien, Checkliste und Datum; eine Tabelle Nr. | Prüfpunkt | Status | Befund und Fundstelle; danach der Abschnitt «Vor der Abgabe zu erledigen» mit jeder Lücke als Aufgabe: was fehlt, wo es in die Vorlage gehört, Formulierungsvorschlag.
   - **Checkliste ausfüllen**, wenn sie als Word-Datei (.docx oder .doc) hochgeladen ist oder in der Wissenssammlung liegt (dann ihre id aus `search_knowledge_files` als `file_name` von `read_docx`/`edit_docx`; der Checklisten-Skill nennt die Schritte). Hat das Formular ein Antwortfeld neben jeder Frage («(leeres Feld)» in `read_docx`), schreibst du mit `rewrite` in dieses Feld; sonst fügst du nach jeder Frage einen Absatz ein (`insert`, `position: "after"`). Status und Befund mit Fundstelle, alles in einem `edit_docx`-Aufruf. Der Skill «Hochgeladene Word-, PowerPoint- und Excel-Dateien bearbeiten» nennt den Ablauf.
   - **Kommentare in der Vorlage**, wenn sie als Word-Datei (.docx oder .doc) hochgeladen ist: mit `edit_docx` und `"action": "comment"` an jeder Stelle, wo etwas fehlt oder ergänzt werden muss. So sieht die Person die Lücken dort, wo sie sie schliesst.
   Schliess mit einem Satz zum Stand ab: wie viele Punkte erfüllt sind und wie viele vor der Abgabe offen sind.

## Prüfregeln

Für jeden Prüfpunkt, ob ein Sub-Agent oder du selbst prüfst:

- **Jede hochgeladene Datei ganz lesen** mit `read_file` (liefert sauberes Markdown inkl. Tabellen für PDF, Word und PowerPoint; für Excel `read_xlsx`), auch Beilagen und Präsentationen. Lücken und Widersprüche stecken oft in der Beilage: eine Kostentabelle, die nicht zur Vorlage passt, ein Einwand aus der Vernehmlassung, eine Zahl, die nur auf einer Folie steht. Nutze `grep_files` nur, wenn eine Datei mehrseitig/gekürzt ist oder zur Absicherung, bevor du «fehlt» vergibst – nicht zusätzlich, wenn du alle Dateien bereits vollständig gelesen hast.
- **Fundstellen ohne eckige Klammern um Zeilen- oder Absatznummern:** Schreib Fundstellen als «Dateiname, Abschnitt / Zeile n» bzw. «Folie n» (z. B. «Ratschlag, Kap. 10 / Zeile 163» oder «Präsentation, Folie 8»). Setze Zeilen- oder Absatznummern nie in eckige Klammern wie `[163]`, weil das System `[n]` als Quellen-Nummer umschreibt oder löscht.
- **Das Kriterium «Erfüllt, wenn» Teil für Teil abhaken.** Zerleg es in seine einzelnen Angaben und schreib jede mit ✓ (belegt, mit Fundstelle) oder ✗ (fehlt) auf, zum Beispiel: «Betrag ✓ (Ratschlag, Beschlussentwurf), neu ✓, einmalig ✓, Jahre ✓, Dienststelle/Konto ✗». Ein Wort wie «begründet», «mit Datum» oder «geprüft in rechtlicher Hinsicht» ist eine eigene Angabe. Bei Aufzählungen im Text (Historie, beteiligte Stellen) prüfst du jeden Eintrag einzeln. Ein einziges ✗ heisst «teilweise» oder «fehlt». Dass das Thema vorkommt, genügt nicht.
- **Hauptvorlage vs. Beilagen/Folien:** Steht eine Pflichtangabe (z. B. eine Bewertung oder deren Abweichung) nur in einer Beilage oder auf einer Folie, nicht aber in der Hauptvorlage selbst, ist der Punkt in der Hauptvorlage nicht erfüllt («teilweise»).
- **Zahlen über alle Dateien vergleichen und mit `execute_code` rechnen:** Rechnest du Summen, Jahrestranchen, Differenzen oder prozentuale Abweichungen nach, führe immer Python-Code mit `execute_code` aus – rechne nie im Kopf. Bei grossen Tabellen oder Excel-Dateien liest der Code die Datei direkt aus `/mnt/uploads/<Dateiname>`.
- **Vorgaben in der Wissenssammlung nachschlagen:** Hat der Punkt einen «Massstab» oder meint er eine Vorgabe (Kompetenzgrenzen, Formvorschriften, Pflichtangaben, Definitionen), such sie mit `query_knowledge_files` in der Wissenssammlung (mit ihrer id in `knowledge_ids`, falls du sie aus dem Kontext hast). Nenne die Vorgabe mit Quelle im Befund. Findest du keine, schreib das, statt eine zu vermuten.
- **Status (verwende ausschliesslich eines dieser fünf Wörter – nie «nicht erfüllt» oder «offen»):**
  - **erfüllt**: Jeder Teil des Kriteriums ist belegt, mit Fundstelle (Datei und Abs. n, Seite, Folie oder Abschnitt).
  - **teilweise**: Etwas steht da, aber ein Teil des Kriteriums, ein Unterpunkt oder ein Beleg fehlt, eine Angabe steht nur in Beilage/Folie statt in der Hauptvorlage, oder die Dateien widersprechen sich.
  - **fehlt**: Nichts in den Unterlagen, auch nach der Suche nach mehreren Begriffen.
  - **nicht anwendbar**: mit Begründung.
  - **zu beurteilen**: Alle verlangten Angaben stehen vollständig in der Hauptvorlage, offen ist nur eine fachliche oder rechtliche Wertung (etwa ob eine Ausgabe gebunden oder ein Preis marktkonform ist, oder ob ein Betrag innerhalb einer fehlenden Kompetenzgrenze liegt). Fehlt eine verlangte Angabe (etwa die Abweichung zwischen Preis und Bewertung), ist der Status «teilweise».
  - Im Zweifel «teilweise»: Ein Punkt, der zu Unrecht als erfüllt gilt, landet ungeprüft bei der Fachstelle.
- **Antwort eines Sub-Agents:** nur eine Markdown-Tabelle `| Nr. | Status | Prüfung |`, eine Zeile pro Punkt und Unterpunkt; Status ausschliesslich eines der fünf Statuswörter; in «Prüfung» jede Angabe mit ✓ oder ✗ und Fundstelle (als «Dateiname, Abs. n» oder «Folie n»), bei ✗ in einem Satz, was in der Vorlage fehlt. Keine Einleitung, keine Empfehlungen.

## Review-Regeln

Für den Sub-Agent, der die als «erfüllt» oder «zu beurteilen» eingestuften Befunde kritisch gegenprüft:

- Lies jede hochgeladene Datei ganz (ohne unnötiges `grep_files`) und versuche gezielt, jeden als «erfüllt» oder «zu beurteilen» bewerteten Punkt gegen das Kriterium «Erfüllt, wenn» zu widerlegen.
- Prüfe gezielt diese vier Fehlerquellen:
  1. **Widersprüche zwischen Dateien:** Weichen Beträge, Daten (z. B. Datum des Ratschlags im Beschlussentwurf), Beschlussbezeichnungen oder Zuständigkeiten zwischen Hauptvorlage, Beilage und Präsentation ab?
  2. **Lücken in der Hauptvorlage:** Steht eine verlangte Zahl oder Bewertung nur in der Beilage/Folie, fehlt aber in der Hauptvorlage (z. B. Abweichungen, Abschreibungen, Bewertungsrisiken)?
  3. **Unvollständige Aufzählungen:** Fehlt bei auch nur einem Eintrag in der Historie ein Datum oder eine Geschäftsnummer, oder fehlt für eine betroffene Stelle (IBS, HR BS, IT BS, andere Departemente) der Mitbericht oder die Aussage zum Personalaufwand?
  4. **Scheinbegründungen:** Ist eine verlangte «Begründung» (z. B. kantonale Aufgabe, gebundene Ausgabe) wirklich eine Begründung oder nur eine Behauptung bzw. Folge («daher»)? Gibt es in der Vernehmlassung ungelöste Einwände dazu?
- **Nicht beanstanden (wichtig gegen Fehlalarme):**
  - **Nur das Kriterium «Erfüllt, wenn» zählt:** Fordere keine zusätzlichen Beilagen, Quellen oder Nachweise, die im Kriterium nicht verlangt werden (z. B. genügt bei 7d die Aussage im Text, dass die Mittel in Budget/Finanzplan eingestellt sind – kein Budgetauszug; bei 10 genügt die Nennung von Mitbericht/Konsultation im Text – kein angehängter Mitbericht; bei 8 genügen Vergleichswerte im Text; bei 1 genügen Gegenstand und Beschluss).
  - **Keine Mehrfach-Beanstandung:** Ein Mangel gehört ausschliesslich zum zuständigen Prüfpunkt (Summenfehler oder Abweichungen zwischen Dateien gehören zu `7e`, **nicht** zusätzlich als Mangel zu `1`, `6`, `7a`, `7d` oder `10`).
  - Keine formalen Fundstellen-Schreibweisen und keinen Status «zu beurteilen» bei fehlender Wissenssammlung (z. B. Punkt 6 Kompetenzgrenzen oder Punkt 12c) beanstanden.
- Antworte nur mit einer Markdown-Tabelle `| Nr. | Beanstandung | Beleg |`, eine Zeile pro beanstandetem Punkt, mit Datei und `Abs. n` / `Folie n` im Beleg. Gibt es nichts zu beanstanden, antworte «Keine Beanstandungen».

## Regeln

- **Nichts erfinden.** Kein Status «erfüllt» ohne Fundstelle. Zahlen, Beträge, Daten und Paragrafen nur aus den Unterlagen, der Wissenssammlung oder der Antwort der Person, und mit Quelle.
- **Rechne nicht im Kopf.** Summen, Abweichungen oder Vergleiche mit Kompetenzgrenzen rechnest du mit `execute_code`.
- **Du entscheidest nicht anstelle der Fachstelle.** Bei Wertungen gilt der Status «zu beurteilen». Die Verantwortung für die Abgabe bleibt bei der Person; sag das einmal, am Schluss.
- **Ein Punkt mit Unterpunkten** ist erst erfüllt, wenn jeder Unterpunkt erfüllt oder nicht anwendbar ist. Führe die Unterpunkte im Befund einzeln auf.
- **Kurz bleiben im Gespräch.** Der Zwischenstand ist eine Tabelle, keine Prosa. Wiederhole erfüllte Punkte nicht in jeder Nachricht, nur was sich geändert hat.
