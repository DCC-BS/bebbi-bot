---
name: Antwort schreiben
command: /antwort
description: Beantwortet eine erhaltene E-Mail oder einen Brief mit Ihrer Kernaussage, auch Beschwerden.
---
Schreibe eine Antwort auf die erhaltene Nachricht unten.

Ton: {{ton | select:label="Ton":options=["Sachlich und freundlich","Formell (Brief, Externe)","Deeskalierend (Beschwerde, verärgerte Person)"]:default="Sachlich und freundlich"}}

Was die Antwort sagen soll:

{{kernaussage | textarea:label="Was soll die Antwort sagen?":placeholder="z. B. Zusage für den 12. März, Unterlagen bitte bis Ende Monat nachreichen":required}}

Regeln:
- Übernimm die Anrede (Sie oder Du) und die Sprache der erhaltenen Nachricht.
- Gehe auf jede Frage und jedes Anliegen der Nachricht ein. Was die Kernaussage nicht beantwortet, markiere im Text mit [offen: …], statt eine Antwort zu erfinden.
- Bei «Deeskalierend»: Anliegen und Ärger kurz und ernsthaft anerkennen, ohne Schuld einzugestehen, die nicht feststeht. Dann sachlich erklären und den nächsten Schritt nennen.
- Keine Zusagen, Fristen, Beträge oder Rechtsauskünfte, die nicht in der Kernaussage stehen.
- Schweizer Rechtschreibung (ss statt ß).

Gib zuerst die Antwort aus (mit Betreff, falls es eine E-Mail ist). Darunter, nach einer Linie, eine kurze Liste «Bitte prüfen» mit allen [offen]-Stellen.

Erhaltene Nachricht:

{{eingang | textarea:label="Erhaltene Nachricht":placeholder="E-Mail oder Brief hier einfügen":required}}
