---
name: Zusammenfassung
command: /zusammenfassung
description: Fasst einen Text oder ein angehängtes Dokument zusammen, für Vorgesetzte, Kolleginnen oder Sie selbst.
---
Fasse den Text unten zusammen. Ist das Feld leer, fasse die angehängten Dokumente zusammen.

Für: {{zweck | select:label="Für wen?":options=["Vorgesetzte (Management Summary)","Kolleginnen und Kollegen (Kurzinfo)","Mich selbst (Stichworte zum Nachschlagen)"]:default="Vorgesetzte (Management Summary)"}}
Länge: {{laenge | select:label="Länge":options=["3 Sätze","Eine halbe Seite","Eine Seite"]:default="Eine halbe Seite"}}
Schwerpunkt, falls angegeben: {{fokus | text:label="Worauf achten? (optional)":placeholder="z. B. Kosten, Fristen, Auswirkungen auf unsere Abteilung"}}

So aufbauen:
- Management Summary: zuerst das Ergebnis oder die Empfehlung in einem Satz, dann die Gründe, dann was zu entscheiden oder zu tun ist.
- Kurzinfo: das Wichtigste in Fliesstext, danach Fristen und Zuständigkeiten als Liste, falls vorhanden.
- Stichworte: gegliederte Stichwortliste mit Zwischentiteln, Zahlen und Fristen beibehalten.

Regeln:
- Nur was im Text steht. Keine eigenen Bewertungen, ausser der Text enthält sie; dann als Aussage des Textes kennzeichnen.
- Zahlen, Daten, Beträge und Namen genau übernehmen.
- Widersprüche oder Lücken im Text am Schluss in einem Satz erwähnen.
- Schweizer Rechtschreibung (ss statt ß).

Text:

{{text | textarea:label="Text (leer lassen, wenn ein Dokument angehängt ist)":placeholder="Text hier einfügen"}}
