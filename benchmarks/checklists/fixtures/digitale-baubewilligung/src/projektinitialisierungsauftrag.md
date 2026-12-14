Fiktives Testdokument – Benchmark Checkliste § 8

# Projektinitialisierungsauftrag eBau BS

**Projekt:** Digitales Baubewilligungsverfahren (eBau BS)
**Departement / Dienststelle:** Bau- und Verkehrsdepartement, Bau- und Gastgewerbeinspektorat (BGI)
**Methode:** HERMES, Phase Initialisierung
**Version:** 1.0 · freigegeben am 30. Juni 2026 durch die Vorsteherin BVD
**Auftraggeberin:** Dr. Sabine Imhof, Leiterin BGI · **Projektleiter:** Reto Gasser, BGI

## 1 Ausgangslage

Das BGI führt jährlich rund 1'550 Baubewilligungsverfahren und bearbeitet rund 480 baubezogene Meldungen. Die Verfahren laufen papierbasiert; Eingänge werden in der Fachanwendung BIS-Bau (seit 2006) manuell erfasst und gescannt, die Dossiers zirkulieren physisch zwischen bis zu 35 Fach- und Dienststellen. Der Support für die Datenbankplattform von BIS-Bau endet 2029.

Der Grosse Rat hat am 14. Februar 2024 die Motion Martina Keller und Konsorten betreffend «Baugesuche ohne Papier» (23.5381) überwiesen. Mit Regierungsratsbeschluss Nr. 24/38/21 vom 22. Oktober 2024 wurde das BVD mit der Initialisierung beauftragt (CHF 85'000 aus dem Budget 2025 des BGI). Der Bericht des Regierungsrates zur Motion (23.5381.03) vom 18. Juni 2025 kündigt einen Ausgabenbericht an.

## 2 Projektinhalt und -umfang

### 2.1 Projektziele

| Nr. | Teilziel | Zielwert |
|---|---|---|
| Z1 | Verfahrensdauer verkürzen | Median ordentlicher Verfahren von 94 auf höchstens 70 Tage bis Ende 2029 |
| Z2 | Online-Eingabe als Regelfall | mindestens 80 % der Baubegehren online im Jahr 2029 |
| Z3 | Vollständigkeit beim Eingang erhöhen | Anteil unvollständiger Baubegehren unter 20 % |
| Z4 | Ressourcen im BGI entlasten | Reduktion Erfassung, Scan und Zirkulation um 1,5 FTE ab 2029 |
| Z5 | Transparenz für Gesuchstellende | telefonische Statusanfragen mindestens halbiert |

### 2.2 Fachanforderungen

- Geführte Online-Erfassung aller ordentlichen und vereinfachten Baubegehren und Meldungen im eKonto
- Upload von Plänen (PDF/A) mit Versionierung bei Nachreichungen
- Paralleler Zirkulationsworkflow mit Fristen und Erinnerungen
- Statusabfrage und gesicherte Mitteilungen an Gesuchstellende
- Automatisierte Publikation nach § 45 Abs. 1 BPV (Kantonsblatt und Internet)
- Erzeugung von Verfügungen aus Textbausteinen

### 2.3 SOLL-Prozesse

Eingang online → automatische Vollständigkeitsprüfung → Vorprüfung BGI → parallele Zirkulation an die Fachstellen → Bereinigung und Nachforderungen über das eKonto → Publikation und Planauflage → Entscheid und Eröffnung → Übergabe an das elektronische Archiv. Papiereingänge werden zentral gescannt und laufen ab der Vorprüfung im selben Prozess.

### 2.4 Informationssicherheit und Datenschutz

Schutzbedarfsanalyse: Vertraulichkeit «intern», Integrität und Verfügbarkeit «hoch». Hosting ausschliesslich in der Schweiz. Das ISDS-Konzept wird in der Phase Konzept erstellt; die Vorabkontrolle durch den Datenschutzbeauftragten ist vor dem Zuschlag abzuschliessen.

### 2.5 IT-Architektur

Standardlösung als Software as a Service, angebunden über die Integrationsplattform der IT BS an eKonto, Geoportal und amtliche Vermessung, Gebäude- und Wohnungsregister, Geschäftsverwaltung und das elektronische Archiv des Staatsarchivs. Authentifizierung der Kundschaft über das eKonto, der Mitarbeitenden über das kantonale Verzeichnis.

### 2.6 Lösungsbeschreibung

Geprüft wurden drei Varianten: (A) Weiterentwicklung BIS-Bau, (B) Standardlösung als SaaS, (C) Übernahme der Lösung eines anderen Kantons. Empfohlen und freigegeben ist Variante B: geringste Gesamtkosten über acht Jahre, kürzeste Einführungszeit, Betrieb und Weiterentwicklung durch den Anbieter. Variante C scheiterte an den Lizenzbedingungen und an den abweichenden kantonalen Verfahrensregeln.

### 2.7 Lieferobjekte

- Ausgabenbericht an den Grossen Rat
- Ausschreibungsunterlagen GATT/WTO und Zuschlag
- Detailkonzept, ISDS-Konzept, Migrationskonzept
- Konfigurierte und abgenommene Lösung inkl. Schnittstellen
- Schulungsunterlagen, Betriebshandbuch, Projektschlussbericht

### 2.8 Abhängigkeiten

- Verfügbarkeit der eKonto-Schnittstelle (IT BS)
- Archivierungsvorgaben des Staatsarchivs
- Mitwirkung der Fachstellen im Fachausschuss

### 2.9 Abgrenzungen

Nicht Teil des Projekts: Allmendbewilligungen, Gastgewerbebewilligungen, Baukontrolle, Änderungen von BPG oder BPV. Papiereingaben bleiben zulässig.

## 3 Projektdurchführung

### 3.1 Stakeholder

| Stakeholder | Interesse / Rolle |
|---|---|
| Bauherrschaften, Planungsbüros, Planerverband | Kundschaft; Mitwirkung im Pilot |
| Fachstellen (Stadtbildkommission, AUE, TBA, Gebäudeversicherung u. a.) | Mitbearbeitung im Workflow |
| IT BS | Architektur, Schnittstellen, Mitbericht |
| HR BS | Begleitung der Stellenreduktion |
| Staatsarchiv, Datenschutzbeauftragter | Archivierung, Vorabkontrolle |
| Finanzdepartement | § 8-Prüfung des Ausgabenberichts |

### 3.2 Projektorganisation

Auftraggeberin: Leiterin BGI. Steuerungsausschuss: Leiterin BGI (Vorsitz), Generalsekretär BVD, Leiter Departementsinformatik BVD, Vertretung IT BS. Projektleitung: Reto Gasser (BGI). Fachausschuss mit den Fachstellen und dem Planerverband. Externes Qualitäts- und Risikomanagement.

### 3.3 Berichtswesen

Monatlicher Statusbericht an den Steuerungsausschuss (Termine, Kosten, Risiken). Quartalsweise Information der Departementsleitung BVD. Phasenfreigaben durch die Auftraggeberin.

### 3.4 Grobterminplan und Projektphasen

| Phase | Zeitraum |
|---|---|
| Initialisierung | Januar 2025 – Juni 2026 |
| Konzept (inkl. Beschaffung) | Februar 2027 – August 2027 |
| Realisierung | August 2027 – November 2027 |
| Einführung | November 2027 – Juni 2028 |

### 3.5 Meilensteinplanung

| Meilenstein | Termin |
|---|---|
| Ausgabenbewilligung durch den Grossen Rat | Februar 2027 |
| Zuschlag Beschaffung (GATT/WTO) | April 2027 |
| Abschluss Konzept | August 2027 |
| Pilotbetrieb | November 2027 |
| Produktivsetzung, Ablösung BIS-Bau | 3. Januar 2028 |
| Projektabschluss | 30. Juni 2028 |

## 4 Aufwand, Nutzen und Risiken

### 4.1 Aufwand

#### 4.1.1 Einmalige Projektkosten

| Pos. | Bezeichnung | Total CHF | 2027 | 2028 |
|---|---|---|---|---|
| 1 | Externe Dienstleistungen Lieferant | 610'000 | 470'000 | 140'000 |
| 2 | Softwarelizenzen und Einrichtung | 245'000 | 245'000 | 0 |
| 3 | Schnittstellen | 180'000 | 150'000 | 30'000 |
| 4 | Hardware | 85'000 | 55'000 | 30'000 |
| 5 | Datenmigration BIS-Bau | 70'000 | 20'000 | 50'000 |
| 6 | Schulung und Einführung | 60'000 | 10'000 | 50'000 |
| 7 | Qualitäts- und Risikomanagement | 40'000 | 30'000 | 10'000 |
| 8 | Reserve | 60'000 | 0 | 60'000 |
| | **Total** | **1'350'000** | **980'000** | **370'000** |

#### 4.1.2 Jährliche Betriebskosten

| Pos. | Bezeichnung | CHF pro Jahr ab 2028 |
|---|---|---|
| 9 | Lizenz und Betrieb (SaaS) | 78'000 |
| 10 | Wartung und Support Lieferant | 42'000 |
| 11 | Betrieb Schnittstellen und Monitoring IT BS | 20'000 |
| | **Total** | **140'000** |

#### 4.1.3 Ausgabenbewilligung

Neue Ausgaben gemäss § 25 Abs. 1 FHG. Massgebender Betrag nach § 26 Abs. 2 lit. c FHG: CHF 1'350'000 einmalig + CHF 140'000 wiederkehrend = CHF 1'490'000. Zuständig ist der Grosse Rat (§ 26 Abs. 1 lit. a FHG); Vorlage als Ausgabenbericht nach § 30 FHG. Die Mittel sind für das Budget 2027 und den Finanzplan 2028–2030 angemeldet.

#### 4.1.4 Aufwand Mitarbeitende

Interne Projektleitung (0,6 FTE) und Mitwirkung der Fachspezialistinnen und -spezialisten des BGI (insgesamt rund 0,8 FTE während der Projektdauer) werden aus dem bestehenden Stellenetat des BGI geleistet und sind in den Projektkosten nicht enthalten. Nach der Einführung sinkt der Aufwand für Erfassung, Scan und Zirkulation um 1,5 FTE (CHF 192'000 pro Jahr ab 2029, Vollkosten CHF 128'000 pro FTE). HR BS begleitet die Reduktion über natürliche Fluktuation.

### 4.2 Nutzen

- Kürzere Verfahren und weniger Rückweisungen für Bauherrschaften und Planende
- Einsparung von CHF 192'000 pro Jahr ab 2029; netto CHF 52'000 pro Jahr nach Abzug der Betriebskosten
- Druck-, Kopier- und Archivkosten rund CHF 20'000 pro Jahr tiefer (nicht eingerechnet)
- Ablösung von BIS-Bau vor Supportende 2029

### 4.3 Risiken

| Risiko | Grössenordnung | Massnahme |
|---|---|---|
| Verzögerung eKonto-Schnittstelle | bis CHF 60'000 einmalig | früher Schnittstellentest; Reserve |
| Geringe Nutzung durch Planende | bis CHF 96'000 verzögerte Einsparung | Pilot mit Planerverband, Schulungen |
| Lizenzpreisanstieg nach Fixpreisperiode | bis CHF 14'000 pro Jahr | Preisgleitklausel |
| Verzögerte Ablösung BIS-Bau | bis CHF 25'000 | Migration im Pilot erproben |

## 5 Anhänge

- A1 Variantenvergleich (Kurzfassung)
- A2 Kennzahlenvergleich Kantone Bern und Luzern
- A3 Schutzbedarfsanalyse
