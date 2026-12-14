---
name: Checkliste: Leitfaden § 8-Prüfung
shared: false
description: Prüfpunkte der § 8-Prüfung für Vorhaben mit finanziellen Auswirkungen, im Finanzvermögen und für Rechtsetzungsvorlagen (Verfassung, Gesetze, Verordnungen, Erlasse). Wird mit dem Skill «Unterlagen anhand einer Checkliste prüfen» abgearbeitet.
---
Diese Checkliste arbeitest du nach dem Skill «Unterlagen anhand einer Checkliste prüfen» ab. Lade ihn mit `view_skill`, falls er nicht schon geladen ist.

Gegenstand ist eine Vorlage (Ratschlag, Bericht, Regierungsratsbeschluss) mit ihren Beilagen. Der Massstab steht im Leitfaden § 8-Prüfung, in den Finanzvorschriften und in den weiteren Unterlagen der Wissenssammlung **«Finanzverwaltung»**.

## Wissenssammlung «Finanzverwaltung»

Sie ist der Massstab dieser Checkliste und enthält auch das leere Formular. So findest du sie:

- **Ist eine Wissenssammlung angehängt** (etwa im Fachmodell der Finanzverwaltung): `list_knowledge` zeigt sie mit ihrer id. Suche darin mit `query_knowledge_files` (Inhalt) und `search_knowledge_files` (Dateinamen).
- **Sonst:** `search_knowledge_bases` mit «Finanzverwaltung» liefert ihre id. Gib diese id bei jedem `query_knowledge_files` in `knowledge_ids` mit.
- **Findest du sie nicht** (die Person hat keinen Zugriff oder im Chat ist nur eine andere Sammlung angehängt), sag es der Person: Sie soll das Fachmodell der Finanzverwaltung nehmen oder die Sammlung «Finanzverwaltung» mit `#` anhängen. Ohne sie prüfst du nur, ob etwas in den Unterlagen steht, nicht ob es den Vorgaben entspricht.

Gib die id der Wissenssammlung jedem Sub-Agent im `context` mit, zusammen mit der Anweisung, die Vorgaben seiner Punkte dort mit `query_knowledge_files` nachzuschlagen.

**Recherche pro Punkt.** Bei jedem Punkt mit «Massstab» schlägst du in der Wissenssammlung nach, bevor du ihn bewertest: eine Suche pro Frage, mit den Begriffen aus «Massstab». Nenne im Befund die Vorgabe mit Quelle (Datei, Paragraf oder Seite). Findest du keine Vorgabe, schreib das in den Befund und erfinde keine.

**Das Formular.** Das leere Formular «Leitfaden § 8-Prüfung» liegt in der Wissenssammlung als `ChecklisteParagraph8Pruefung.docx`. Füllt die Person die Checkliste aus, holst du es dort, statt sie um einen Upload zu bitten:

1. `search_knowledge_files` mit «ChecklisteParagraph8Pruefung» liefert die id der Datei. Findest du sie nicht, versuch «Checkliste»; fehlt sie ganz, bitte die Person, das Formular hochzuladen.
2. `read_docx` mit dieser id als `file_name`. Rechts neben jeder Frage steht ein leeres Antwortfeld, angezeigt als «(leeres Feld)».
3. Ein einziger `edit_docx`-Aufruf mit derselben id als `file_name` und einem `rewrite` pro Antwortfeld: `{"action": "rewrite", "paragraph": <Nummer des leeren Felds>, "text": "<Status>: <Befund mit Fundstelle>"}`. Bei Punkt 7 alle Unterpunkte im selben Feld («7a erfüllt: …; 7b teilweise: …»). Bei einem nicht anwendbaren Abschnitt in jedes Feld «nicht anwendbar: <Grund>». Bei einer Lücke den Vermerk «in der Vorlage nachtragen».
4. Die ausgefüllte Kopie wird dem Chat angehängt, das Formular in der Wissenssammlung bleibt unverändert.

Hat die Person ihr eigenes Formular hochgeladen, füllst du dieses auf dieselbe Weise aus.

## Anwendbarkeit

| Abschnitt | Punkte | Gilt für |
|---|---|---|
| A. Allgemein | 1–11 | jede Vorlage |
| B. Finanzvermögen | 12–14 | Vorhaben, die Investitionen, Käufe oder Verkäufe im **Finanzvermögen** auslösen (Kapitalanlage, Landreserve, Renditeliegenschaften). Investitionen im **Verwaltungsvermögen** (z. B. Informatik, Schulbauten, Infrastruktur für öffentliche Aufgaben) gehören **nicht** zu Abschnitt B, sondern nur zu A. |
| C. Rechtsetzung | 15–16 | Vorlagen, die eine Verfassungsänderung, ein Gesetz, eine Verordnung oder einen anderen Erlass enthalten |

Erkennst du B oder C nicht aus der Vorlage, frag mit einem `ask_user`: «Betrifft das Vorhaben das Finanzvermögen, enthält es einen Erlass, beides oder keines?»

## A. Allgemein

**1. Was ist der Inhalt der Vorlage?**
- Erfüllt, wenn: Gegenstand und beantragter Beschluss sind in wenigen Sätzen klar beschrieben.
- Suchen: Einleitung, «Begehren», «Antrag», «Ausgangslage», Zusammenfassung.

**2. Was ist der Nutzen / das Ziel der Vorlage?**
- Erfüllt, wenn: Ziel und erwarteter Nutzen sind ausdrücklich genannt, nicht nur die Massnahme.
- Suchen: «Ziel», «Nutzen», «Wirkung», «Zweck».

**3. Was ist die Rechtsgrundlage?**
- Erfüllt, wenn: der Erlass und die Bestimmung (Paragraf, Absatz) sind genannt.
- Massstab: Steht der genannte Erlass in der Wissenssammlung, prüf, ob die Bestimmung die Vorlage trägt und so lautet wie zitiert.
- Suchen: «§», «Gesetz», «Verordnung», «gestützt auf», «Rechtsgrundlage», SG-Nummern.

**4. Finanzrechtlich: neu oder gebunden? Falls gebunden, Begründung vorhanden?**
- Erfüllt, wenn: die Vorlage die Ausgabe als neu oder gebunden bezeichnet und eine gebundene Ausgabe begründet.
- Status «zu beurteilen», wenn die Begründung da ist: Ob sie trägt, entscheidet die Fachstelle.
- Massstab: Begriffe «neue Ausgabe» und «gebundene Ausgabe» im Finanzhaushaltgesetz und im Leitfaden. Zitiere die Definition im Befund, damit die Fachstelle die Begründung daran messen kann.
- Suchen: «gebunden», «neue Ausgabe», «Ausgabenbewilligung».

**5. Ist die Historie richtig und vollständig aufgeführt?**
- Erfüllt, wenn: **jeder einzelne** im Text erwähnte frühere Beschluss, Kredit, Vorstoss und jede Vorlage zum selben Vorhaben mit Datum oder Geschäftsnummer genannt ist und mit Beilagen/Folien übereinstimmt. Liste jeden Eintrag einzeln auf (`Eintrag | Datum/Nr. | ✓/✗`); fehlt Datum und Geschäftsnummer auch nur bei einem Eintrag (z. B. ein «Projektierungskredit» ohne Datum/Nummer), ist der Status «teilweise».
- Rückfrage: ob es frühere Beschlüsse gibt, die nicht aufgeführt sind.
- Suchen: «Ausgangslage», «Vorgeschichte», «bisher», «RRB», «GRB», Geschäftsnummern, Jahreszahlen.

**6. Sind die finanziellen Ausgabenkompetenzen eingehalten?**
- Erfüllt, wenn: der Betrag und das beschliessende Organ genannt sind und der Betrag in dessen Kompetenz liegt.
- Massstab: Ausgabenkompetenzen (Grenzbeträge für Regierungsrat und Grosser Rat, Referendum) aus der Wissenssammlung. Vergleiche Betrag und Grenze mit `execute_code`. Ohne Wissenssammlung: Status «zu beurteilen» und die Grenze erfragen.
- Suchen: «Kompetenz», «Grosser Rat», «Regierungsrat», «Franken», «CHF», «Fr.».

**7. Werden alle finanziellen, personellen und wirtschaftlichen Belange transparent und plausibel ausgewiesen (Ausgaben und Erträge)?**
Jeder Unterpunkt wird einzeln beurteilt:
- 7a. Wo und wann fallen die finanziellen Auswirkungen an? Erfüllt, wenn: Dienststelle oder Konto und Jahre genannt sind.
- 7b. Gibt es zusätzliche Chancen und Risiken (mindestens Grössenordnung)? Erfüllt, wenn: Chancen und Risiken mit einer Grössenordnung genannt sind, oder ausdrücklich steht, dass es keine gibt.
- 7c. Können mit dem Vorhaben Einsparungen erzielt werden (finanziell, personell)? Erfüllt, wenn: Einsparungen beziffert sind oder ausdrücklich steht, dass es keine gibt.
- 7d. Sind die Auswirkungen im Budget und Finanzplan berücksichtigt? Erfüllt, wenn: steht, ob und wo sie eingestellt sind; falls nicht, wie sie finanziert werden.
- 7e. Plausibilität und Folgekosten (immer als eigene Zeile `7e` aufführen): Erfüllt, wenn (1) alle Summen, Teilbeträge und Beträge über **alle** hochgeladenen Dateien hinweg übereinstimmen (`execute_code`) und (2) die Folgekosten (Betrieb, Unterhalt, Personal) genannt sind. Ein Rechenfehler, ein Widerspruch zwischen Dateien (auch zu einer Folie oder Beilage) oder fehlende Folgekosten bedeuten «teilweise».
- Massstab: was der Leitfaden unter «finanzielle Auswirkungen» verlangt (Pflichtangaben, Darstellung von Folgekosten).
- Suchen: «Finanzielle Auswirkungen», «Budget», «Finanzplan», «Folgekosten», «Stellen», «FTE», «Risiken», «Einsparung», «Ertrag».

**8. Liegt ein Benchmarking vor?**
- Erfüllt, wenn: ein Vergleich mit anderen Kantonen, Gemeinden oder Angeboten vorliegt, oder begründet ist, warum keiner möglich ist.
- Suchen: «Vergleich», «Benchmark», «andere Kantone», «Zürich», «Bern».

**9. Werden die finanziellen Beschlüsse formell richtig dargestellt?**
- Erfüllt, wenn: der Beschlussentwurf Betrag, Art der Ausgabe (neu/gebunden, einmalig/wiederkehrend), Zeitraum und Konto bzw. Dienststelle nennt und mit dem Text der **Hauptvorlage** übereinstimmt (Widersprüche zu Beilagen oder Folien gehören zu 7e).
- Massstab: Formvorgaben aus der Wissenssammlung; ohne sie prüfst du nur die Übereinstimmung mit dem Text der Hauptvorlage.
- Suchen: «Beschluss», «Antrag», «bewilligt», Beschlussentwurf am Ende der Vorlage.

**10. Hat das Vorhaben finanzielle oder personelle Konsequenzen für IBS, HR BS, IT BS oder andere Departemente? Wenn ja, wurden diese involviert?**
- Erfüllt, wenn: die Vorlage für betroffene Stellen (IBS, HR BS, IT BS oder weitere Departemente) finanzielle oder personelle Auswirkungen klärt und deren Einbindung (Mitbericht, Konsultation, Stellungnahme) belegt – die blosse Nennung in der Projektorganisation ohne Aussage zu den Auswirkungen/zur Einbindung genügt nicht. Ist eine Stelle ausdrücklich als «nicht betroffen» bzw. ohne Konsequenzen bezeichnet, ist für sie **kein** Mitbericht und keine weitere Begründung nötig.
- Rückfrage: ob Liegenschaften, Personal oder Informatik betroffen sind, falls die Vorlage schweigt.
- Suchen: «IBS», «Immobilien», «HR», «Personal», «IT BS», «Informatik», «Mitbericht», «konsultiert».

**11. Weitere Bemerkungen?**
- Kein Prüfpunkt im engeren Sinn. Trag hier ein, was dir bei der Prüfung sonst auffällt: Widersprüche zwischen Text und Beschluss, fehlende Beilagen, auf die der Text verweist.

## B. Zusätzliche Prüfpunkte für Vorhaben im Finanzvermögen

**12. Werden mit dem Vorhaben Investitionen in das Finanzvermögen getätigt? Sind diese Investitionen in der Planung enthalten? Ist die Einhaltung der Vorgabe für die wertvermehrenden Investitionen gewährleistet oder muss eine Kompensation erfolgen?**
- 12a. Investitionen genannt, mit Betrag.
- 12b. In der Planung enthalten (Investitionsplanung, Finanzplan).
- 12c. Vorgabe für wertvermehrende Investitionen eingehalten, oder Kompensation genannt. Die Vorgabe steht in der Wissenssammlung (Suche «wertvermehrende Investitionen Finanzvermögen»); ohne sie: «zu beurteilen».
- Suchen: «Finanzvermögen», «Investition», «wertvermehrend», «Kompensation», «Investitionsplanung».

**13. Werden die Auswirkungen auf die Bruttoschulden transparent ausgewiesen?**
- Erfüllt, wenn: die Auswirkung auf die Bruttoschulden beziffert oder ausdrücklich verneint ist.
- Massstab: Vorgaben zu Schuldenbremse und Bruttoschulden in der Wissenssammlung.
- Suchen: «Bruttoschulden», «Verschuldung», «Schulden».

**14. Bei Käufen/Verkäufen: Ist der Preis marktkonform? Sind der Preis, externe und interne Bewertung, sofern vorhanden, sowie allfällige Abweichungen transparent ausgewiesen?**
- Nur bei Käufen und Verkäufen; sonst «nicht anwendbar».
- Massstab: Vorgaben zur Bewertung von Liegenschaften im Finanzvermögen in der Wissenssammlung.
- Status **«teilweise»**, wenn Preis, vorhandene externe oder interne Bewertungen oder die Abweichungen zwischen ihnen (in CHF oder %) **in der Hauptvorlage selbst** fehlen – auch dann, wenn ein Wert in einer Beilage oder auf einer Folie steht. Abweichungen rechnest du mit `execute_code` nach.
- Nur wenn Preis, alle vorhandenen Bewertungen **und** die Abweichungen in der Hauptvorlage selbst ausgewiesen sind, gilt Status **«zu beurteilen»** (weil «marktkonform» eine Wertung der Fachstelle ist).
- Suchen: «Kaufpreis», «Verkaufspreis», «Bewertung», «Gutachten», «Verkehrswert», «Marktwert».

## C. Zusätzliche Prüfpunkte für Rechtsetzungsvorlagen

**15. Handelt es sich um eine kommunale oder kantonale Aufgabe?**
- Erfüllt, wenn: die Vorlage die Aufgabe als kantonal oder kommunal einordnet **und sachlich begründet** (Rechtsgrundlage oder Abgrenzung zu den Gemeinden Riehen und Bettingen). Eine blosse Behauptung oder Folge («ist eine kantonale Aufgabe; regelt daher abschliessend …») ist **keine** Begründung -> «teilweise». Prüfe auch Beilagen (insbesondere Vernehmlassungsberichte) auf Einwände der Gemeinden zur Zuständigkeit oder Kostenaufteilung.
- Massstab: Aufgabenteilung zwischen Kanton und Gemeinden, soweit die Wissenssammlung sie enthält.
- Suchen: «kantonale Aufgabe», «kommunal», «Gemeinde», «Einwohnergemeinde», «Riehen», «Bettingen».

**16. Hat das JSD den Erlass gemäss § 4 Publikationsgesetz in rechtlicher sowie in redaktioneller und gesetzestechnischer Hinsicht geprüft?**
- Erfüllt, wenn: die Vorlage die Prüfung durch das JSD erwähnt, beide Hinsichten abdeckt und das Ergebnis berücksichtigt ist.
- Massstab: § 4 Publikationsgesetz, falls in der Wissenssammlung; zitiere, was er verlangt.
- Rückfrage: ob und wann der Erlass dem JSD vorgelegt wurde, falls die Vorlage schweigt. Fehlt die Prüfung, ist sie vor der Abgabe nachzuholen.
- Suchen: «JSD», «Justiz- und Sicherheitsdepartement», «Publikationsgesetz», «gesetzestechnisch», «redaktionell».
