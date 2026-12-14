Fiktives Testdokument – Benchmark Checkliste § 8

**An den Grossen Rat**

FD/P261342

Basel, 11. November 2026

Regierungsratsbeschluss vom 10. November 2026

# Ratschlag Neuer Zahlungsverkehr in SAP S/4HANA

**Ausgabenbewilligung für die Standardisierung und Automatisierung des kantonalen Zahlungsverkehrs in SAP S/4HANA inklusive Cloud-Anbindung der Banken**

Nr. 26.1342.01

## 1. Summary

Die Finanzverwaltung wickelt für die gesamte kantonale Verwaltung den Zahlungsverkehr ab: rund 1,1 Mio. ausgehende und 0,9 Mio. eingehende Zahlungen pro Jahr. Die heutigen Abläufe beruhen auf einer Bankensoftware ausserhalb von SAP, auf Dateiübertragungen von Hand und auf zahlreichen manuellen Buchungen beim Abgleich der Kontoauszüge. Mit dem Projekt «Neuer Zahlungsverkehr in SAP S/4HANA» werden die Zahlungsprozesse in das kantonale SAP-System integriert, standardisiert und automatisiert. Die Banken werden über einen Cloud-Dienst von SAP direkt angebunden. Gleichzeitig werden die Anforderungen an Informationssicherheit und an ein lückenloses internes Kontrollsystem (IKS) umgesetzt.

Mit diesem Ratschlag beantragt der Regierungsrat dem Grossen Rat, für das Projekt neue Ausgaben von insgesamt Fr. 2'580'000 zu bewilligen. Diese teilen sich wie folgt auf:

| Betrag | Art und Belastung |
|---|---|
| Fr. 2'140'000 | einmalige neue Ausgaben zu Lasten der Investitionsrechnung des Finanzdepartements, Investitionsbereich «Informatik» (Finanzverwaltung, Pos. 4201.200.40012), 2027–2029 |
| Fr. 260'000 | einmalige neue Ausgaben zu Lasten der Erfolgsrechnung des Finanzdepartements, Finanzverwaltung (Kostenstelle 4201000), 2027–2029 |
| Fr. 180'000 | jährlich wiederkehrende neue Ausgaben ab 2029 für Cloud-Dienste, Wartung, Support und Betrieb zu Lasten der Erfolgsrechnung des Finanzdepartements, Finanzverwaltung (Kostenstelle 4201000) |

## 2. Ausgangslage

### 2.1 Heutiger Zahlungsverkehr

Der Kanton Basel-Stadt führt seine Finanzbuchhaltung seit 1998 in SAP. Die Kreditorenzahlungen werden in SAP vorbereitet, aber nicht in SAP an die Banken übermittelt: Die Zahlungsdateien werden exportiert, von Mitarbeitenden der Finanzverwaltung in eine separate Bankensoftware geladen und dort freigegeben. Die elektronischen Kontoauszüge laufen den umgekehrten Weg. Weil die Strukturen der Bankdaten und der SAP-Belege nicht vollständig übereinstimmen, müssen viele Zahlungseingänge von Hand zugeordnet und verbucht werden.

Diese Abläufe haben folgende Nachteile:

- Medienbrüche zwischen SAP, Dateiablage und Bankensoftware, mit entsprechendem Fehlerrisiko
- manuelle Buchungen beim Abgleich der Kontoauszüge, vor allem bei Sammelzahlungen und Teilzahlungen
- Freigaben teilweise ausserhalb von SAP, was die Nachvollziehbarkeit im IKS erschwert
- Abhängigkeit von einer Bankensoftware, deren Herstellerunterstützung Ende 2029 ausläuft
- unterschiedliche Prozesse je Bank und Departement

### 2.2 Historie

| Datum | Beschluss / Dokument | Inhalt |
|---|---|---|
| 16. März 2022 | Grossratsbeschluss zum Ratschlag Nr. 21.1187.01 | Ausgabenbewilligung für die technische Umstellung des kantonalen SAP-Finanzsystems auf SAP S/4HANA. Der Zahlungsverkehr war ausdrücklich ausgeklammert und als Folgeprojekt angekündigt. Die Umstellung wurde im Dezember 2025 abgeschlossen. |
| 14. März 2025 | Schlussbericht Vorstudie «Zahlungsverkehr 2030» | Analyse der Ist-Prozesse und Empfehlung, den Zahlungsverkehr in SAP S/4HANA zu integrieren. Die Vorstudie wurde mit internen Ressourcen der Finanzverwaltung und des SAP Competence Center (SAP CC) erarbeitet; es fielen keine externen Kosten an. |
| 20. Mai 2025 | RRB Nr. 25/19/07 | Der Regierungsrat nimmt die Vorstudie zur Kenntnis und beauftragt das Finanzdepartement mit der Initialisierung des Projekts. |
| 12. Juni 2026 | Projektinitialisierungsauftrag, Version 1.0 | Freigabe durch die Auftraggeberin (Leiterin Finanzverwaltung); Einsetzung des Steuerungsausschusses. |
| 1. September 2026 | Kick-off Steuerungsausschuss | Verabschiedung von Projektauftrag und Ratschlagsentwurf zuhanden des Regierungsrates. |
| 6. Oktober 2026 | Konferenz der Finanzverantwortlichen der Departemente | Konsultation zu den künftigen Prozessen. |
| 14. Oktober 2026 | Mitbericht IT BS | Zustimmung, siehe Kapitel 9. |
| 10. November 2026 | RRB Nr. 26/41/12 | Verabschiedung dieses Ratschlags zuhanden des Grossen Rates. |

Weitere Beschlüsse oder Vorstösse zum Zahlungsverkehr der kantonalen Verwaltung bestehen nicht.

## 3. Rechtsgrundlage und finanzrechtliche Einordnung

Der Zahlungsverkehr ist eine Querschnittsaufgabe der Finanzverwaltung für die gesamte kantonale Verwaltung. Für die Ausgabenbewilligung gilt das Gesetz über den kantonalen Finanzhaushalt (Finanzhaushaltgesetz, FHG; SG 610.100) vom 14. März 2012:

- Die Ausgaben sind **neu** im Sinne von § 25 Abs. 1 FHG. Bezüglich Umfang, Zeitpunkt und Ausgestaltung der Lösung besteht eine verhältnismässig grosse Handlungsfreiheit; der heutige Zahlungsverkehr liesse sich mit einer neuen Bankensoftware ausserhalb von SAP weiterführen.
- Nach § 26 Abs. 2 lit. c FHG ist für die Höhe der Ausgabe die Summe aus den einmaligen Ausgaben (Fr. 2'400'000) und den maximalen jährlichen wiederkehrenden Ausgaben (Fr. 180'000) massgebend, also Fr. 2'580'000.
- Da die neuen Ausgaben Fr. 300'000 übersteigen, ist nach § 26 Abs. 1 lit. a FHG der **Grosse Rat** für die Bewilligung zuständig.
- Weil der Betrag Fr. 1,5 Mio. übersteigt, unterliegt der Beschluss nach § 29 Abs. 1 FHG dem fakultativen Referendum, und der Regierungsrat legt nach § 30 FHG einen Ratschlag vor.

## 4. Beschreibung des Vorhabens

### 4.1 Lösung

Der Zahlungsverkehr wird vollständig in SAP S/4HANA abgebildet:

- **Zahlungsausgang:** Zahlungsläufe, Freigabe nach dem Vier-Augen-Prinzip und Übermittlung an die Banken erfolgen in SAP. Die Bankensoftware entfällt.
- **Zahlungseingang:** Elektronische Kontoauszüge (camt.053/054) werden automatisch eingelesen und mit Regeln den offenen Posten zugeordnet. Nur nicht zuordenbare Positionen landen in einer Klärungsliste.
- **Bankenanbindung:** Die Banken werden über den Cloud-Dienst SAP Multi-Bank Connectivity angebunden. Die Formate folgen ISO 20022 und den Swiss Payment Standards.
- **Liquiditätsübersicht:** Die Kontostände aller Banken stehen tagesaktuell in SAP zur Verfügung.
- **Sicherheit und Compliance:** Rollen und Freigaben werden zentral in SAP verwaltet, alle Schritte sind protokolliert. Die Cloud-Anbindung wird nach den kantonalen Vorgaben zur Informationssicherheit und zum Datenschutz geprüft (ISDS-Konzept, Schutzbedarfsanalyse, Penetrationstest).

### 4.2 Umfang

Das Projekt umfasst alle Dienststellen, deren Zahlungen über die Finanzverwaltung laufen. Nicht Teil des Projekts sind die selbständigen öffentlich-rechtlichen Anstalten mit eigener Buchhaltung, die Lohnzahlungen (über das SAP-Personalsystem) und die Steuerbezugssysteme der Steuerverwaltung.

### 4.3 Vorgehen und Beschaffung

Das Projekt wird nach HERMES geführt. Die Implementierungsleistungen werden über den bestehenden Rahmenvertrag des SAP CC bezogen, die Cloud-Dienste über den kantonalen SAP-Lizenzvertrag. Der Betrieb liegt beim SAP CC und bei IT BS.

## 5. Nutzen des Vorhabens

Ziel des Vorhabens ist ein sicherer, durchgängig digitaler und nachvollziehbarer Zahlungsverkehr für die ganze Verwaltung. Der erwartete Nutzen:

- **Effizienzgewinne in der Finanzverwaltung:** Weil Kontoauszüge automatisch zugeordnet werden, braucht es deutlich weniger manuelle Buchungen. Die Mitarbeitenden können sich auf die Klärung von Ausnahmen und auf die Liquiditätsplanung konzentrieren.
- **Effizienzgewinne in den Departementen:** Rückfragen zu nicht zugeordneten Zahlungseingängen nehmen ab; Debitorenzahlungen sind schneller ausgeglichen.
- **Sicherheit:** Keine Zahlungsdateien mehr auf Dateiablagen, Freigaben ausschliesslich in SAP, verschlüsselte Übermittlung an die Banken.
- **Internes Kontrollsystem:** Lückenlose Protokollierung aller Freigaben; die Empfehlungen der Finanzkontrolle zum Zahlungsverkehr werden umgesetzt.
- **Zukunftssicherheit:** Ablösung der Bankensoftware vor dem Ende der Herstellerunterstützung; Formate nach aktuellem Swiss-Payment-Standard.
- **Transparenz:** Tagesaktuelle Liquiditätsübersicht über alle Bankkonten des Kantons.

## 6. Terminplan

| Phase | Zeitraum | Meilenstein |
|---|---|---|
| Initialisierung | Januar – Juni 2026 | Projektinitialisierungsauftrag freigegeben (12.06.2026) |
| Grossratsbeschluss, Referendumsfrist | Februar – April 2027 | Ausgabenbewilligung rechtskräftig |
| Konzept | Mai – Oktober 2027 | Fachkonzept und ISDS-Konzept abgenommen |
| Realisierung | November 2027 – Juli 2028 | Integrationstest mit allen Banken bestanden |
| Einführung | August 2028 – Januar 2029 | Schulungen, Parallelbetrieb, Produktivsetzung am 1. Februar 2029 |
| Abschluss | Februar – Juni 2029 | Nachbetreuung (Hypercare), Projektabschluss 30.06.2029 |

## 7. Projektorganisation

| Rolle | Person / Stelle |
|---|---|
| Auftraggeberin | Dr. Simone Kägi-Brunner, Leiterin Finanzverwaltung |
| Steuerungsausschuss | Dr. Simone Kägi-Brunner (Vorsitz); Reto Hänggi, Generalsekretär FD; Lea Moser, IT BS, Strategie und Portfoliomanagement; Thomas Imhof, Leiter SAP CC; Claudia Wyss, Vertreterin der Finanzverantwortlichen der Departemente |
| Projektleitung | Marco Stüssi, Finanzverwaltung |
| Teilprojektleitung Technik | Daniel Roth, SAP CC |
| Informationssicherheit und Datenschutz | Nadine Frey, ISDS-Verantwortliche FD |
| Qualitäts- und Risikomanagement | externe Fachperson, berichtet dem Steuerungsausschuss |

## 8. Risiken und Chancen

| Risiko | Wahrscheinlichkeit | Mögliche Mehrkosten | Massnahme |
|---|---|---|---|
| Banken liefern Schnittstellen verspätet oder abweichend vom Standard | mittel | Fr. 80'000 – 120'000 | frühzeitige Testvereinbarungen mit allen Banken, Risikoreserve |
| Zuordnungsregeln für Zahlungseingänge aufwendiger als geplant | mittel | Fr. 50'000 – 90'000 | Pilot mit zwei Dienststellen, iterative Regelpflege |
| Zusätzliche Auflagen aus der ISDS-Prüfung der Cloud-Anbindung | gering | Fr. 30'000 – 60'000 | ISDS-Konzept bereits in der Konzeptphase, enge Begleitung durch IT BS |
| Verzögerung über den 1. Februar 2029 hinaus (Parallelbetrieb der Bankensoftware) | gering | Fr. 40'000 – 70'000 | verbindliche Meilensteine, Steuerung über Steuerungsausschuss |
| Engpässe bei Fachpersonen der Finanzverwaltung | mittel | Fr. 30'000 – 50'000 | Freistellung im Projektplan, befristete externe Unterstützung |

Für diese Risiken ist eine Risikoreserve von Fr. 200'000 und eine Managementreserve von Fr. 40'000 eingerechnet (Kapitel 10.1). Zusätzliche finanzielle Chancen, die sich beziffern liessen, bestehen keine. Als nicht finanzielle Chance kann die SAP-Bankenanbindung später auch für weitere Zahlungsarten (zum Beispiel Rückerstattungen) genutzt werden.

## 9. Auswirkungen auf andere Stellen

- **IT BS:** Der Bereich Strategie und Portfoliomanagement von IT BS hat das Vorhaben auf Konformität mit der Informatik- und Digitalisierungsstrategie und mit den Vorgaben zur Cloud-Nutzung geprüft und im Mitbericht vom 14. Oktober 2026 zugestimmt. Die Betriebsleistungen von IT BS sind in den jährlichen Betriebskosten von Fr. 180'000 enthalten.
- **HR BS:** Für Projekt und Betrieb werden keine neuen Stellen geschaffen, und die Stellenprofile in der Finanzverwaltung ändern sich nicht. HR BS ist nicht betroffen.
- **IBS:** Es sind keine Liegenschaften oder Räume betroffen.
- **Departemente:** Die Departemente nutzen den Zahlungsverkehr der Finanzverwaltung. Sie wurden an der Konferenz der Finanzverantwortlichen vom 6. Oktober 2026 konsultiert und sind im Steuerungsausschuss vertreten. Für sie entstehen keine Kosten; ihr Aufwand für Tests und Schulungen ist in Kapitel 10.4 ausgewiesen.

## 10. Finanzielle Auswirkungen

### 10.1 Einmalige Ausgaben

Die einmaligen Ausgaben betragen Fr. 2'400'000. Sie fallen in der Finanzverwaltung (Finanzdepartement) in den Jahren 2027 bis 2029 an.

| Pos. | Bezeichnung | Total TCHF | 2027 | 2028 | 2029 |
|---|---|---|---|---|---|
| 1 | Beratung und Implementierung SAP (Konzept, Realisierung, Einführung) | 1'180 | 640 | 500 | 40 |
| 2 | Integration Bankenanbindung (Multi-Bank Connectivity, ISO 20022) | 290 | 150 | 140 | 0 |
| 3 | Software-Lizenzen (Erstbeschaffung) | 260 | 260 | 0 | 0 |
| 4 | Informationssicherheit (ISDS-Konzept, Penetrationstest) | 80 | 30 | 50 | 0 |
| 5 | Qualitäts- und Risikomanagement | 90 | 40 | 40 | 10 |
| 6 | Risikoreserve | 200 | 80 | 120 | 0 |
| 7 | Managementreserve | 40 | 20 | 20 | 0 |
| 8 | **Total aktivierbar (Investitionsrechnung)** | **2'140** | **1'220** | **870** | **50** |
| 9 | Befristete externe Unterstützung Fachbereich | 200 | 100 | 90 | 10 |
| 10 | Schulung und Einführungsbegleitung | 60 | 0 | 50 | 10 |
| 11 | **Total nicht aktivierbar (Erfolgsrechnung)** | **260** | **100** | **140** | **20** |
| 12 | **Total einmalige Ausgaben** | **2'400** | **1'320** | **1'010** | **70** |

### 10.2 Wiederkehrende Ausgaben (Folgekosten)

Ab 2029 fallen jährlich wiederkehrende Ausgaben von Fr. 180'000 an, zu Lasten der Erfolgsrechnung der Finanzverwaltung (Kostenstelle 4201000):

| Position | TCHF pro Jahr |
|---|---|
| Cloud-Dienst SAP Multi-Bank Connectivity (Subscription) | 70 |
| Software-Wartung | 45 |
| Second Level Support SAP CC | 40 |
| Betrieb und Hosting IT BS | 25 |
| **Total jährliche Betriebskosten** | **180** |

Zusätzliche Stellen sind für den Betrieb nicht nötig; der Betrieb wird mit dem bestehenden Personal der Finanzverwaltung und des SAP CC sichergestellt.

### 10.3 Budget und Finanzplan

Die einmaligen aktivierbaren Ausgaben von Fr. 2'140'000 sind im Investitionsprogramm 2027–2030 des Finanzdepartements im Investitionsbereich «Informatik» unter dem Vorhaben «Zahlungsverkehr S/4HANA» eingestellt (Budget 2027: Fr. 1'220'000; Finanzplan 2028: Fr. 870'000; Finanzplan 2029: Fr. 50'000). Die nicht aktivierbaren Ausgaben von Fr. 260'000 sind im Budget 2027 und im Finanzplan 2028–2029 der Finanzverwaltung eingestellt. Die wiederkehrenden Ausgaben von Fr. 180'000 sind ab dem Finanzplanjahr 2029 im Globalbudget der Finanzverwaltung berücksichtigt. Eine zusätzliche Finanzierung ist nicht nötig.

### 10.4 Interner Aufwand

Der Aufwand der Mitarbeitenden wird mit dem bestehenden Personal geleistet und ist in den Ausgaben nicht enthalten: Finanzverwaltung rund 420 Personentage, SAP CC und IT BS rund 180 Personentage, Departemente (Tests, Schulungen) rund 150 Personentage über die ganze Projektdauer.

### 10.5 Wirtschaftlichkeit

Die Investition ist nötig, weil die Herstellerunterstützung der heutigen Bankensoftware Ende 2029 ausläuft und der Zahlungsverkehr ohne Unterbruch weiterlaufen muss. Die Integration in SAP S/4HANA führt zu Effizienzgewinnen, weil manuelle Buchungen und Dateiübertragungen wegfallen, und senkt die Fehler- und Missbrauchsrisiken im Zahlungsverkehr.

## 11. Prüfungen

Der Bereich Strategie und Portfoliomanagement von IT BS hat das Vorhaben geprüft (Kapitel 9). Das Finanzdepartement hat den vorliegenden Ratschlag gemäss § 8 des Finanzhaushaltgesetzes überprüft.

## 12. Antrag

Gestützt auf diese Ausführungen beantragen wir dem Grossen Rat die Annahme des nachstehenden Beschlussentwurfes.

Im Namen des Regierungsrates des Kantons Basel-Stadt

Dr. Lukas Gerber, Regierungspräsident

Sandra Meier-Huber, Staatsschreiberin

Beilage: Entwurf Grossratsbeschluss

## Grossratsbeschluss (Entwurf)

**Ratschlag Neuer Zahlungsverkehr in SAP S/4HANA**

**Ausgabenbewilligung für die Standardisierung und Automatisierung des kantonalen Zahlungsverkehrs in SAP S/4HANA inklusive Cloud-Anbindung der Banken**

(vom [Datum eingeben])

Der Grosse Rat des Kantons Basel-Stadt, nach Einsichtnahme in den Ratschlag des Regierungsrates Nr. 26.1342.01 vom 11. November 2026 und nach dem mündlichen Antrag der Finanzkommission vom [Datum eingeben], beschliesst:

Für das Projekt «Neuer Zahlungsverkehr in SAP S/4HANA» werden neue Ausgaben in der Höhe von Fr. 2'580'000 bewilligt. Diese teilen sich wie folgt auf:

1. Fr. 2'140'000 einmalige neue Ausgaben zu Lasten der Investitionsrechnung des Finanzdepartements, Investitionsbereich «Informatik» (Finanzverwaltung, Pos. 4201.200.40012), in den Jahren 2027 bis 2029.
2. Fr. 260'000 einmalige neue Ausgaben zu Lasten der Erfolgsrechnung des Finanzdepartements, Finanzverwaltung (Kostenstelle 4201000), in den Jahren 2027 bis 2029.
3. Fr. 180'000 jährlich wiederkehrende neue Ausgaben ab 2029 für Cloud-Dienste, Software-Wartung, Support und Betrieb zu Lasten der Erfolgsrechnung des Finanzdepartements, Finanzverwaltung (Kostenstelle 4201000).

Dieser Beschluss ist zu publizieren. Er untersteht dem Referendum.
