Fiktives Testdokument – Benchmark Checkliste § 8

# Projektinitialisierungsauftrag «Neuer Zahlungsverkehr in SAP S/4HANA»

| | |
|---|---|
| Departement | Finanzdepartement (FD) |
| Dienststelle | Finanzverwaltung |
| Auftraggeberin | Dr. Simone Kägi-Brunner, Leiterin Finanzverwaltung |
| Projektleitung | Marco Stüssi, Finanzverwaltung |
| Methode | HERMES 2022 |
| Version / Status | 1.0, freigegeben am 12. Juni 2026 |

## 1 Ausgangslage

Die Finanzverwaltung wickelt den Zahlungsverkehr der kantonalen Verwaltung zentral ab (rund 1,1 Mio. Zahlungsausgänge und 0,9 Mio. Zahlungseingänge pro Jahr). Die Zahlungsdateien werden heute aus SAP exportiert und über eine separate Bankensoftware an die Banken übermittelt; die Kontoauszüge werden über denselben Weg zurückgeholt und teilweise von Hand verbucht. Die Herstellerunterstützung der Bankensoftware läuft Ende 2029 aus.

Die technische Umstellung des SAP-Finanzsystems auf SAP S/4HANA (Grossratsbeschluss vom 16. März 2022, Ratschlag Nr. 21.1187.01) wurde im Dezember 2025 abgeschlossen; der Zahlungsverkehr war davon ausgenommen. Die Vorstudie «Zahlungsverkehr 2030» (Schlussbericht vom 14. März 2025) empfiehlt, den Zahlungsverkehr in SAP S/4HANA zu integrieren. Mit RRB Nr. 25/19/07 vom 20. Mai 2025 hat der Regierungsrat das Finanzdepartement mit der Initialisierung beauftragt.

## 2 Projektinhalt und -umfang

### 2.1 Projektziele

Übergeordnetes Ziel: Der Zahlungsverkehr der kantonalen Verwaltung läuft ab Februar 2029 standardisiert, automatisiert und sicher in SAP S/4HANA.

| Nr. | Teilziel | Messgrösse |
|---|---|---|
| Z1 | Alle Zahlungsausgänge werden in SAP freigegeben und direkt an die Banken übermittelt. | 100 % der Zahlungsläufe ohne Bankensoftware ab 1.2.2029 |
| Z2 | Zahlungseingänge werden automatisch den offenen Posten zugeordnet. | Zuordnungsquote ≥ 90 % sechs Monate nach Produktivsetzung |
| Z3 | Alle Banken sind über einen standardisierten Cloud-Kanal angebunden. | alle 7 Bankbeziehungen über SAP Multi-Bank Connectivity |
| Z4 | Der Zahlungsverkehr erfüllt die Vorgaben zu Informationssicherheit, Datenschutz und IKS. | ISDS-Konzept abgenommen, Penetrationstest ohne kritische Befunde |
| Z5 | Die Bankensoftware ist vor Ende der Herstellerunterstützung abgelöst. | Stilllegung bis 30.06.2029 |

### 2.2 Fachanforderungen

- Zahlungsformate nach ISO 20022 und Swiss Payment Standards (pain.001, camt.053/054)
- Freigabe nach dem Vier-Augen-Prinzip mit Betragslimiten je Rolle
- regelbasierte Zuordnung der Zahlungseingänge inkl. QR-Referenz und Sammelzahlungen
- Klärungsliste für nicht zuordenbare Positionen mit Zuweisung an die Departemente
- tagesaktuelle Liquiditätsübersicht über alle Bankkonten
- vollständige Protokollierung aller Freigaben und Übermittlungen

### 2.3 SOLL-Prozesse

1. **Zahlungsausgang:** Zahlungsvorschlag in SAP → Prüfung durch Sachbearbeitung → Freigabe durch zweite Person → automatische Übermittlung via Multi-Bank Connectivity → Statusrückmeldung der Bank in SAP.
2. **Zahlungseingang:** Kontoauszug der Bank → automatischer Import → regelbasierte Zuordnung und Verbuchung → Klärungsliste für Ausnahmen.
3. **Liquiditätsmanagement:** Tagesauszüge → Liquiditätsübersicht in SAP → Disposition durch die Tresorerie.

### 2.4 Informationssicherheit und Datenschutz

Schutzbedarf: hoch (Vertraulichkeit und Integrität von Zahlungsdaten). Das ISDS-Konzept wird in der Konzeptphase erstellt und von der ISDS-Verantwortlichen FD sowie von IT BS abgenommen. Die Cloud-Anbindung wird nach den kantonalen Vorgaben zur Cloud-Nutzung geprüft; Personendaten werden nur im Umfang des Zahlungsauftrags übermittelt. Vor der Produktivsetzung wird ein externer Penetrationstest durchgeführt.

### 2.5 IT-Architektur

Kern ist das kantonale SAP S/4HANA (On-Premises, betrieben vom SAP CC im Rechenzentrum von IT BS). Die Banken werden über den SAP-Cloud-Dienst Multi-Bank Connectivity angebunden (verschlüsselte Verbindung, Zertifikatsverwaltung durch IT BS). Die heutige Bankensoftware und die Dateiablage für Zahlungsdateien entfallen.

### 2.6 Lösungsbeschreibung

Eingesetzt werden die SAP-Standardfunktionen für Zahlungsprogramm, Bank Communication Management und elektronischen Kontoauszug. Eigenentwicklungen beschränken sich auf Zuordnungsregeln für kantonsspezifische Referenzen. Die Einführung erfolgt nach einem Pilot mit zwei Dienststellen in einem Schritt für alle Dienststellen.

### 2.7 Lieferobjekte

- Fachkonzept und ISDS-Konzept
- konfiguriertes SAP-System inkl. Bankenanbindung
- Testkonzept und Testprotokolle (Integrationstest mit allen Banken)
- Schulungsunterlagen und Benutzerhandbuch
- Betriebshandbuch und Übergabe an SAP CC / IT BS
- Projektschlussbericht

### 2.8 Abhängigkeiten

- Abschluss der S/4HANA-Umstellung (erledigt Dezember 2025)
- Bereitschaft der Banken für Tests (Testvereinbarungen bis Ende 2027)
- Ausgabenbewilligung durch den Grossen Rat (voraussichtlich Februar 2027)
- Release-Planung des SAP CC

### 2.9 Abgrenzungen

Nicht Teil des Projekts: Lohnzahlungen (SAP-Personalsystem), Steuerbezugssysteme der Steuerverwaltung, selbständige öffentlich-rechtliche Anstalten mit eigener Buchhaltung, Änderungen an der Kreditorenbuchhaltung der Departemente.

## 3 Projektdurchführung

### 3.1 Stakeholder

| Stakeholder | Interesse / Rolle |
|---|---|
| Finanzverwaltung | Hauptnutzerin, Auftraggeberin |
| Departemente (Finanzverantwortliche) | Nutzerinnen der Klärungsliste, Testbeteiligung |
| SAP CC | Realisierung und Betrieb SAP |
| IT BS | Strategie-Konformität, Netzwerk, Zertifikate, Hosting |
| Finanzkontrolle | IKS-Anforderungen |
| Banken | Schnittstellenpartner |
| HR BS | nicht betroffen (keine neuen Stellen, keine Änderung der Stellenprofile) |

### 3.2 Projektorganisation

- **Auftraggeberin:** Dr. Simone Kägi-Brunner, Leiterin Finanzverwaltung
- **Steuerungsausschuss:** Dr. Simone Kägi-Brunner (Vorsitz), Reto Hänggi (Generalsekretär FD), Lea Moser (IT BS), Thomas Imhof (Leiter SAP CC), Claudia Wyss (Vertreterin der Finanzverantwortlichen)
- **Projektleitung:** Marco Stüssi, Finanzverwaltung
- **Teilprojekt Technik:** Daniel Roth, SAP CC
- **ISDS:** Nadine Frey, ISDS-Verantwortliche FD
- **Qualitäts- und Risikomanagement:** externe Fachperson, berichtet direkt dem Steuerungsausschuss

### 3.3 Berichtswesen

Monatlicher Statusbericht der Projektleitung an die Auftraggeberin (Termine, Kosten, Risiken, Ampel); Sitzung des Steuerungsausschusses quartalsweise und an jedem Phasenübergang; Quartalsbericht des Qualitäts- und Risikomanagements an den Steuerungsausschuss; jährliche Berichterstattung im IT-Portfolio des Kantons.

### 3.4 Grobterminplan und Projektphasen

| Phase | Zeitraum |
|---|---|
| Initialisierung | Januar – Juni 2026 |
| Konzept | Mai – Oktober 2027 |
| Realisierung | November 2027 – Juli 2028 |
| Einführung | August 2028 – Januar 2029 |
| Abschluss (inkl. Hypercare) | Februar – Juni 2029 |

### 3.5 Meilensteinplanung

| Meilenstein | Termin |
|---|---|
| M1 Projektinitialisierungsauftrag freigegeben | 12.06.2026 |
| M2 Ausgabenbewilligung rechtskräftig | 30.04.2027 |
| M3 Fach- und ISDS-Konzept abgenommen | 31.10.2027 |
| M4 Integrationstest mit allen Banken bestanden | 31.07.2028 |
| M5 Produktivsetzung | 01.02.2029 |
| M6 Projektabschluss, Bankensoftware stillgelegt | 30.06.2029 |

## 4 Aufwand, Nutzen und Risiken

### 4.1 Aufwand

#### 4.1.1 Einmalige Projektkosten

| Position | Total TCHF | 2027 | 2028 | 2029 |
|---|---|---|---|---|
| Beratung und Implementierung SAP | 1'180 | 640 | 500 | 40 |
| Integration Bankenanbindung | 290 | 150 | 140 | 0 |
| Software-Lizenzen | 260 | 260 | 0 | 0 |
| Informationssicherheit (ISDS, Penetrationstest) | 80 | 30 | 50 | 0 |
| Qualitäts- und Risikomanagement | 90 | 40 | 40 | 10 |
| Risikoreserve | 200 | 80 | 120 | 0 |
| Managementreserve | 40 | 20 | 20 | 0 |
| Befristete externe Unterstützung Fachbereich | 200 | 100 | 90 | 10 |
| Schulung und Einführungsbegleitung | 60 | 0 | 50 | 10 |
| **Total** | **2'400** | **1'320** | **1'010** | **70** |

Davon aktivierbar (Investitionsrechnung): TCHF 2'140; nicht aktivierbar (Erfolgsrechnung): TCHF 260.

#### 4.1.2 Jährliche Betriebskosten

| Position | TCHF pro Jahr ab 2029 |
|---|---|
| Cloud-Dienst SAP Multi-Bank Connectivity | 70 |
| Software-Wartung | 45 |
| Second Level Support SAP CC | 40 |
| Betrieb und Hosting IT BS | 25 |
| **Total** | **180** |

#### 4.1.3 Ausgabenbewilligung

Die Ausgaben sind neu (§ 25 Abs. 1 FHG). Massgebend ist die Summe aus einmaligen und jährlich wiederkehrenden Ausgaben, Fr. 2'580'000 (§ 26 Abs. 2 lit. c FHG). Zuständig ist damit der Grosse Rat (§ 26 Abs. 1 lit. a FHG); der Regierungsrat legt ihm einen Ratschlag vor. Die Mittel sind im Investitionsprogramm 2027–2030 (Investitionsbereich «Informatik») und im Budget 2027 bzw. Finanzplan 2028–2029 der Finanzverwaltung eingestellt.

#### 4.1.4 Aufwand Mitarbeitende

| Organisation | Personentage (gesamte Projektdauer) |
|---|---|
| Finanzverwaltung | 420 |
| SAP CC und IT BS | 180 |
| Departemente (Tests, Schulungen) | 150 |
| **Total** | **750** |

Der Aufwand wird mit dem bestehenden Personal geleistet.

### 4.2 Nutzen

- Effizienzgewinne in der Finanzverwaltung durch weniger manuelle Buchungen beim Abgleich der Kontoauszüge
- weniger Rückfragen der Departemente zu offenen Zahlungseingängen
- höhere Sicherheit: keine Zahlungsdateien auf Dateiablagen, Freigaben nur in SAP
- lückenloses IKS im Zahlungsverkehr, Umsetzung der Empfehlungen der Finanzkontrolle
- tagesaktuelle Liquiditätsübersicht
- Ablösung der Bankensoftware vor Ende der Herstellerunterstützung

### 4.3 Risiken

| Risiko | Wahrscheinlichkeit | Auswirkung (CHF) | Massnahme |
|---|---|---|---|
| Schnittstellen der Banken verspätet oder nicht standardkonform | mittel | 80'000 – 120'000 | Testvereinbarungen, Risikoreserve |
| Zuordnungsregeln aufwendiger als geplant | mittel | 50'000 – 90'000 | Pilot mit zwei Dienststellen |
| Zusätzliche ISDS-Auflagen für die Cloud-Anbindung | gering | 30'000 – 60'000 | ISDS-Konzept in der Konzeptphase |
| Verzögerung der Produktivsetzung | gering | 40'000 – 70'000 | Meilensteinsteuerung durch Steuerungsausschuss |
| Ressourcenengpässe Finanzverwaltung | mittel | 30'000 – 50'000 | Freistellung, befristete externe Unterstützung |

## 5 Anhänge

- A1 Schlussbericht Vorstudie «Zahlungsverkehr 2030» vom 14. März 2025
- A2 RRB Nr. 25/19/07 vom 20. Mai 2025
- A3 Schutzbedarfsanalyse (Entwurf) vom 28. Mai 2026
- A4 Detailkostenschätzung SAP CC vom 2. Juni 2026
