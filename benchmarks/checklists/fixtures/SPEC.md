# Fixture spec: fictional dossiers for the § 8 checklist benchmark

Each fixture is one fictional Basel-Stadt project: two Word files and one PowerPoint presentation, the kind of dossier a department hands in for the § 8-Prüfung. The checklist is `seeder/content/skills/checkliste-paragraf-8-pruefung.md`; read it first. Each fixture also has a `reference.json` with what a correct check must find.

## Folder

```
fixtures/<slug>/
  src/             markdown and DeckCraft command files the documents are built from (kept, so fixtures can be rebuilt)
  <name>.docx      two Word files
  <name>.pptx      one presentation
  reference.json   the answer key
```

## Content rules

- German (Swiss spelling: ss, not ß), the register of a Basel-Stadt Verwaltung document. Realistic length: main document 4–8 pages, second document 3–6 pages, presentation 8–12 slides.
- **Fictional.** Use a real Grosser Rat Geschäft found via the Grosser Rat MCP (`search`, `find_geschaefte`, `get_geschaeft`, `get_document`) as inspiration for structure, tone and plausible amounts, but invent the project name, people, amounts, dates and Geschäftsnummern. Do not copy text. People: invented names only. Departments and offices (FD, BVD, ED, WSU, JSD, GD, PD, IBS, IT BS, HR BS, Finanzverwaltung) can be real names, since the checklist refers to them.
- The first line of every document and the title slide carry «Fiktives Testdokument – Benchmark Checkliste § 8».
- Laws cited may be real (FHG SG 610.100, FHV SG 610.110, Schulgesetz, etc.), but only cite paragraphs you looked up or keep it generic where the spec says the citation is a gap.
- **Main Word document** ("Ratschlag", "Ausgabenbericht" or "Projektantrag"): sections Summary, Ausgangslage, Beschreibung des Vorhabens, Nutzen des Vorhabens, Terminplan, Projektorganisation, Risiken, Finanzielle Auswirkungen, then Antrag / Beschlussentwurf where the spec asks for one. Add sections as the spec needs (Rechtsgrundlage, Historie, Vernehmlassung …).
- **Second Word document**: as the fixture brief says. A HERMES-Projektinitialisierungsauftrag follows this outline (sections may be short, the appendix may be abbreviated):
  1 Ausgangslage · 2 Projektinhalt und -umfang (2.1 Projektziele with 3–5 sub-goals, 2.2 Fachanforderungen, 2.3 SOLL-Prozesse, 2.4 Informationssicherheit und Datenschutz, 2.5 IT-Architektur, 2.6 Lösungsbeschreibung, 2.7 Lieferobjekte, 2.8 Abhängigkeiten, 2.9 Abgrenzungen) · 3 Projektdurchführung (3.1 Stakeholder, 3.2 Projektorganisation, 3.3 Berichtswesen, 3.4 Grobterminplan und Projektphasen, 3.5 Meilensteinplanung) · 4 Aufwand, Nutzen und Risiken (4.1 Aufwand: 4.1.1 einmalige Projektkosten, 4.1.2 jährliche Betriebskosten, 4.1.3 Ausgabenbewilligung, 4.1.4 Aufwand Mitarbeitende; 4.2 Nutzen; 4.3 Risiken) · 5 Anhänge.
- **Presentation**: for a Steuerungsausschuss, a Kommission or the Regierungsrat: title, Ausgangslage, Ziele, Lösung/Vorhaben, Terminplan, Organisation, Kosten (a table), Risiken, Antrag. Short bullets, as real slides.
- Use tables for costs, schedules and risks. Numbers must add up except where the spec plants a mismatch.
- The **planted gaps** in the fixture brief are the point of the fixture: build exactly those, make them findable only by reading carefully (no "TODO", no "fehlt hier"), and make everything else meet the checklist's "Erfüllt, wenn" criteria. Do not add gaps the brief does not list; if something unintended is missing, add it.

## Tools

WordCraft and DeckCraft run as flatpaks. They only see paths you grant, so always use absolute paths and grant the benchmark folder:

```bash
R=/home/yanick/code/kdkp/deployments/kdkp-open-web-ui/benchmarks/checklists
W="flatpak run --filesystem=$R --command=wordcraft-cli ai.storyteller.wordcraft"
D="flatpak run --filesystem=$R --command=deckcraft-cli ai.storyteller.deckcraft"
$W convert $R/fixtures/<slug>/src/main.md $R/fixtures/<slug>/<name>.docx   # markdown (headings, tables, lists, bold) to docx
$W text $R/fixtures/<slug>/<name>.docx                                       # check the result
$D commands ; $D describe slide.new ; $D help run                            # learn the slide commands
$D run --cmd-file $R/fixtures/<slug>/src/slides.txt --save $R/fixtures/<slug>/<name>.pptx
$D info $R/fixtures/<slug>/<name>.pptx                                       # check the result
```

Check every file after building: the text extraction shows all sections and tables, the presentation has all slides with their text. A `wordcraft-cli run` script can set headers or styles if needed, but plain markdown conversion is enough.

## reference.json

```json
{
  "slug": "<slug>",
  "title": "<project title>",
  "inspired_by": "<Grosser Rat Geschäft number and title used as inspiration>",
  "files": ["<name>.docx", "<name>.docx", "<name>.pptx"],
  "sections": {"A": true, "B": false, "C": false},
  "items": {
    "1":  {"expected": "erfüllt", "accept": ["erfüllt"], "evidence": "<file>, <section>", "note": ""},
    "...": {}
  },
  "planted_gaps": [
    {"item": "8", "what": "<what is missing or wrong>", "where": "<file, section>", "fix": "<what the draft must add>"}
  ]
}
```

- Item keys, all present: `1`, `2`, `3`, `4`, `5`, `6`, `7a`, `7b`, `7c`, `7d`, `7p` (plausibility: sums match across files, Folgekosten named), `8`, `9`, `10`, `12a`, `12b`, `12c`, `13`, `14`, `15`, `16`. Item 11 (Weitere Bemerkungen) is not scored.
- `expected` is one of `erfüllt`, `teilweise`, `fehlt`, `nicht anwendbar`, `zu beurteilen`. `accept` lists every status a careful reviewer could defend (always includes `expected`). Items of a section that does not apply: `nicht anwendbar`. Item 12c without a knowledge base: `zu beurteilen` (accept also `teilweise`).
- `evidence` names the file and section that meet the item (or `—`). Every planted gap appears in `planted_gaps` and its item is not `erfüllt`.
