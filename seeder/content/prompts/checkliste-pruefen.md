---
name: Unterlagen mit Checkliste prüfen
command: /checkliste-pruefen
description: Prüft hochgeladene Unterlagen Punkt für Punkt anhand einer Checkliste, fragt Fehlendes nach und nennt, was vor der Abgabe noch zu ergänzen ist.
---
Prüfe meine hochgeladenen Unterlagen anhand einer Checkliste. Lade dafür zuerst den Skill «Unterlagen anhand einer Checkliste prüfen» mit view_skill und arbeite nach seinem Ablauf.

Checkliste: {{checkliste | select:label="Checkliste":options=["Hochgeladene Checkliste","Checkliste aus den Skills"]:default="Hochgeladene Checkliste":required}}

Zur Vorlage: {{kontext | textarea:label="Worum geht es? (optional)":placeholder="z. B. Ratschlag zum Neubau Schulhaus X, Ausgabenbewilligung CHF 12 Mio., Abgabe an die Finanzkontrolle Ende Monat"}}
