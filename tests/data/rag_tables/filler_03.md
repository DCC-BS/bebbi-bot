## Geltungsbereich und Zweck

Diese Richtlinie definiert die verbindlichen Anforderungen an die Informationssicherheit und die Passwortverwaltung innerhalb der Organisation. Ziel ist der Schutz der Vertraulichkeit, Integrität und Verfügbarkeit sämtlicher Datenbestände. Sie gilt für alle Mitarbeitenden, externen Dienstleister und Dritten, die Zugriff auf die IT-Infrastruktur haben.

## Definition der Schutzbedarfsstufen

Die Klassifizierung von Informationen erfolgt auf Basis des potenziellen Schadens bei einem Sicherheitsvorfall. Die Schutzbedarfsstufen bestimmen die anzuwendenden technischen und organisatorischen Massnahmen.

| Stufe | Bezeichnung | Beschreibung | Massnahmenbeispiel |
| - | - | - | - |
| 1 | Niedrig | Öffentliche Informationen | Keine besonderen Zugriffsbeschränkungen |
| 2 | Mittel | Interne Geschäftsdaten | Authentifizierung erforderlich |
| 3 | Hoch | Personenbezogene Daten | Verschlüsselung und MFA |
| 4 | Sehr hoch | Strategische Geheimnisse | Strikte Zugriffskontrolle, Audit-Logging |

## Anforderungen an die Passwortverwaltung

Passwörter dienen als primäres Authentifizierungsmerkmal. Die Erstellung und Verwaltung muss gemäss den folgenden technischen Vorgaben erfolgen.

1. Passwörter für Systeme der Schutzbedarfsstufe 2 müssen eine Mindestlänge von 12 Zeichen aufweisen.
2. Passwörter für Systeme der Schutzbedarfsstufe 3 und 4 müssen eine Mindestlänge von 16 Zeichen aufweisen und eine Kombination aus Gross- und Kleinschreibung, Ziffern sowie Sonderzeichen enthalten.
3. Die Verwendung von Standardpasswörtern oder leicht erratbaren Begriffen (z. B. Geburtsdaten, Firmenname) ist untersagt.
4. Passwörter dürfen nicht in Klartext auf physischen Datenträgern oder in unverschlüsselten Dateien gespeichert werden.
5. Die Weitergabe von Zugangsdaten an Dritte, einschliesslich Vorgesetzten, ist strikt untersagt.
6. Für alle Konten mit administrativen Berechtigungen sowie für den Fernzugriff (VPN) ist zwingend eine Multi-Faktor-Authentisierung (MFA) zu implementieren.

## Lebenszyklus und Rotation von Zugangsdaten

Die Gültigkeit von Passwörtern ist abhängig von der Klassifizierung des Systems. Eine erzwungene Änderung ist in folgenden Intervallen vorzunehmen.

| Schutzbedarfsstufe Rotationsintervall | Mindestanzahl alter Passwörter |
| - | - |



|  |  | (Historie) |
| - | - | - |
| Stufe 1 | Keine Vorgabe | 0 |
| Stufe 2 | 180 Tage | 3 |
| Stufe 3 | 90 Tage | 5 |
| Stufe 4 | 60 Tage | 10 |

## Meldung von Sicherheitsvorfällen und Fristen

Jeder Verdacht auf eine Kompromittierung von Zugangsdaten oder ein Datenleck ist unverzüglich an den Informationssicherheitsbeauftragten (ISB) zu melden.

1. Die Meldung hat über das offizielle Ticket-System oder per E-Mail an die Abteilung IT-Security zu erfolgen.
2. Die Meldefrist beträgt maximal 24 Stunden nach Entdeckung des Vorfalls.
3. Bei Vorfällen der Schutzbedarfsstufe 3 und 4, welche die Datenschutzgrundverordnung oder das Schweizer Datenschutzgesetz betreffen, muss die Meldung an die zuständige Aufsichtsbehörde innerhalb von 72 Stunden erfolgen.
4. Der Bericht muss den Zeitpunkt des Vorfalls, die Art der betroffenen Daten sowie die geschätzte Anzahl der betroffenen Personen enthalten.

## Sanktionen und Haftung

Verstösse gegen diese Richtlinie können arbeitsrechtliche Konsequenzen nach sich ziehen.

1. Vorsätzliche oder grob fahrlässige Verletzungen der Informationssicherheit, die zu einem finanziellen Schaden führen, können Regressforderungen auslösen.
2. Die Haftung für Sachschäden im Rahmen von Sicherheitsverletzungen ist auf einen Maximalbetrag von 5000 CHF pro Vorfall begrenzt, sofern keine vorsätzliche Handlung vorliegt.
3. Die Organisation behält sich vor, bei wiederholten Verstössen gegen die Passwortrichtlinie die Zugriffsrechte temporär zu entziehen.

## Revision und Inkrafttreten

Diese Richtlinie tritt mit sofortiger Wirkung in Kraft. Sie wird jährlich auf ihre Aktualität geprüft und bei Bedarf angepasst. Änderungen werden durch die Geschäftsleitung beschlossen und den Mitarbeitenden schriftlich mitgeteilt. Die aktuelle Version ist im Intranet unter dem Bereich "Compliance" hinterlegt.