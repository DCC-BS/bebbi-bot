---
name: Protokoll
command: /protokoll
description: Macht aus Sitzungsnotizen ein Beschlussprotokoll mit Pendenzenliste.
---
Erstelle aus den Notizen unten ein Beschlussprotokoll auf Deutsch.

Sitzung: {{sitzung | text:label="Sitzung, Datum, Teilnehmende (optional)":placeholder="z. B. Teamsitzung Steuerverwaltung, 3.11.2026, AB, CD, EF"}}

Aufbau:
1. **Kopf**: Sitzung, Datum, Teilnehmende, soweit bekannt; sonst [offen].
2. **Traktanden**: pro Traktandum zwei bis vier Sätze zum Ergebnis der Diskussion, nicht zum Verlauf.
3. **Beschlüsse**: nummerierte Liste, jeder Beschluss als vollständiger Satz.
4. **Pendenzen**: Tabelle mit den Spalten Was, Wer, Bis wann.
5. **Offene Fragen**: was besprochen, aber nicht entschieden wurde.

Regeln:
- Nur festhalten, was in den Notizen steht. Fehlt bei einer Pendenz die Person oder die Frist, schreibe [offen].
- Kürzel und Namen so übernehmen, wie sie in den Notizen stehen.
- Sachlich und neutral, kein wörtliches Zitieren einzelner Personen.
- Schweizer Rechtschreibung (ss statt ß).

Notizen:

{{notizen | textarea:label="Notizen oder Transkript":placeholder="Stichworte, Mitschrift oder Transkript hier einfügen":required}}
