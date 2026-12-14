---
name: Korrektur lesen
command: /korrektur
description: Korrigiert Rechtschreibung, Grammatik und auf Wunsch den Stil, mit Liste der Änderungen.
---
Lies den Text unten Korrektur.

Umfang: {{umfang | select:label="Was korrigieren?":options=["Nur Rechtschreibung, Grammatik und Zeichensetzung","Zusätzlich Stil und Verständlichkeit"]:default="Nur Rechtschreibung, Grammatik und Zeichensetzung"}}

Regeln:
- Schweizer Rechtschreibung: ss statt ß, Anführungszeichen «…».
- Bei «Nur Rechtschreibung»: Wortwahl, Satzbau und Ton nicht ändern.
- Bei «Zusätzlich Stil»: lange Sätze teilen, Passiv und Nominalstil nur dort umformulieren, wo der Satz dadurch klarer wird. Inhalt, Fachbegriffe und Ton bleiben.
- Namen, Zahlen, Daten, Zitate und Gesetzesverweise nicht ändern. Wirkt etwas davon falsch, nur in der Liste darauf hinweisen.

Gib aus:
1. Den korrigierten Text, vollständig und ohne Markierungen, damit er direkt kopiert werden kann.
2. Darunter «Änderungen»: eine Liste der wichtigsten Korrekturen im Format «alt → neu (Grund)». Bei mehr als 15 Änderungen die 15 wichtigsten und die Gesamtzahl.

Text:

{{text | textarea:label="Text":placeholder="Text hier einfügen":required}}
