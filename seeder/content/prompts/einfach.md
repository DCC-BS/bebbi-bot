---
name: Einfache Sprache
command: /einfach
description: Schreibt einen Text in Einfache Sprache (B1) oder Leichte Sprache (A2) um.
---
Schreibe den Text unten um in: {{niveau | select:label="Sprachniveau":options=["Einfache Sprache (etwa B1)","Leichte Sprache (etwa A2)"]:default="Einfache Sprache (etwa B1)"}}
Zielgruppe, falls angegeben: {{zielgruppe | text:label="Für wen? (optional)":placeholder="z. B. Eltern von Schulkindern, Mieterinnen und Mieter"}}

Regeln für beide Niveaus:
- Den Inhalt vollständig und richtig wiedergeben. Nichts weglassen, was die Person wissen muss, um zu handeln oder zu entscheiden. Nichts hinzufügen.
- Was die Person tun muss, bis wann und wo, steht klar und früh im Text.
- Häufige Wörter, aktive Sätze, konkrete statt abstrakte Formulierungen. Anrede «Sie».
- Fachbegriffe vermeiden. Wo einer nötig ist (z. B. ein Formularname), beim ersten Mal kurz erklären.
- Schweizer Rechtschreibung (ss statt ß).

Zusätzlich bei Einfacher Sprache: kurze Sätze mit einem Gedanken pro Satz, Zwischentitel bei längeren Texten.

Zusätzlich bei Leichter Sprache: sehr kurze Sätze mit nur einer Aussage, jeder Satz auf einer eigenen Zeile. Kein Konjunktiv, kein Genitiv, keine Abkürzungen, keine Redewendungen. Zahlen als Ziffern. Lange zusammengesetzte Wörter mit Bindestrich trennen (Wohn-Zuschuss).

Gib nur den umgeschriebenen Text aus. Falls der Text Stellen hat, die sich nicht ohne Bedeutungsverlust vereinfachen lassen (z. B. Rechtsmittelbelehrungen), nenne sie danach unter «Hinweis».

Text:

{{text | textarea:label="Text":placeholder="Text hier einfügen":required}}
