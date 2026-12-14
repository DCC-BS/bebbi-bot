---
name: E-Mail schreiben
command: /email
description: Entwirft eine E-Mail aus Stichworten, passend zu Empfänger, Anrede und Länge.
---
Entwirf eine E-Mail auf Deutsch.

Empfänger: {{empfaenger | select:label="An wen geht die E-Mail?":options=["Kollegin oder Kollege","Vorgesetzte Person","Andere Verwaltungsstelle","Bürgerin oder Bürger","Externe Firma oder Organisation"]:default="Kollegin oder Kollege"}}
Anrede: {{anrede | select:label="Anrede":options=["Sie","Du"]:default="Sie"}}
Länge: {{laenge | select:label="Länge":options=["Kurz (3 bis 5 Sätze)","Normal","Ausführlich"]:default="Normal"}}

Gib aus:
- **Betreff**: kurz und aussagekräftig
- **E-Mail**: Anrede, Text, Grussformel

Regeln:
- Das Anliegen kommt im ersten oder zweiten Satz, danach die nötigen Details. Am Schluss steht, was die empfangende Person tun soll, und bis wann, falls das aus den Stichworten hervorgeht.
- Ton passend zum Empfänger: intern kollegial, gegenüber Bürgerinnen, Bürgern und Externen höflich, verbindlich und ohne Verwaltungsjargon.
- Keine Füllsätze wie «Ich hoffe, es geht Ihnen gut».
- Schweizer Rechtschreibung (ss statt ß).
- Nichts erfinden: fehlende Namen, Daten oder Beträge als [eckige Klammer] stehen lassen.

Stichworte:

{{anliegen | textarea:label="Worum geht es? Stichworte genügen":placeholder="z. B. Sitzung vom Donnerstag verschieben, neuer Termin nächste Woche, Raum 3.12 bleibt":required}}
