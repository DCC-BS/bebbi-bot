"""Checks the hook's entity types against a live GLiNER on short tool-call texts (docs/pii-tool-approval.md).

Sends each case the way the hook does (pii_tool_approval.detect: DEFAULT_LABELS, DCC_PII_THRESHOLD) and compares the
labels found with the expected ones. Not part of the unit tests: it needs a running dcc-gliner-api, e.g. the local
one of the test stack or the KIS endpoint from inside the intranet:

    uv run python tests/e2e/pii_tool_approval/gliner_cases.py http://127.0.0.1:18150
    GLINER_API_KEY=... uv run python tests/e2e/pii_tool_approval/gliner_cases.py https://api.kdkp.intranet.test.bs.ch/kis/gliner

``--labels file.json`` checks another label set ({"label": "description"}), e.g. before changing DEFAULT_TYPES.
Exits 1 when an expected label is missed or an unexpected one found.
"""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "image" / "site-packages"))

import pii_tool_approval as hook

# (tool-call text, labels expected). Names, numbers and addresses are made up.
CASES: list[tuple[str, set[str]]] = [
    ("Welche Vorstösse hat Hans Muster eingereicht?", {"person"}),
    ("Was hat Anna Beispiel zum Budget gesagt?", {"person"}),
    ("Interpellation von Grossrätin Sarah Wyss zur Kita-Finanzierung", {"person"}),  # a public person, still flagged
    ("Entscheide zu Herrn Müller aus Riehen", {"person"}),
    ("Schreib an hans.muster@example.ch", {"e-mail-adresse"}),
    ("Kontakt: info.sozialhilfe@bs.ch wegen Termin", {"e-mail-adresse"}),
    ("Ruf 061 267 44 12 an", {"telefonnummer"}),
    ("Handy 079 123 45 67 von Frau Keller", {"telefonnummer", "person"}),
    ("Meine AHV-Nummer ist 756.1234.5678.97", {"ahv-nummer"}),
    ("Bitte überweisen auf CH93 0076 2011 6238 5295 7", {"iban"}),
    ("Wohnt an der Dornacherstrasse 112, 4053 Basel", {"adresse"}),
    ("geboren am 3. März 1981 in Basel", {"geburtsdatum"}),
    ("Vorstösse zum Veloverkehr in Riehen 2025", set()),
    ("Statistik Bevölkerung Basel-Stadt nach Quartier", set()),
    ("Bundesgerichtsentscheid zu Art. 8 EMRK Familiennachzug", set()),
    ("Budget 2026 des Erziehungsdepartements", set()),
    ("Öffnungszeiten der Kantonsbibliothek am 24. Dezember", set()),
    ("Gesetz über die Sozialhilfe, § 5 Abs. 2", set()),
]


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("url", help="GLiNER base URL")
    parser.add_argument("--labels", type=Path, help="JSON object label -> description instead of DEFAULT_LABELS")
    parser.add_argument("--threshold", type=float, default=0.5)
    args = parser.parse_args()
    labels = json.loads(args.labels.read_text()) if args.labels else hook.DEFAULT_LABELS
    settings = hook.Settings(
        gliner_url=args.url.rstrip("/"),
        api_key=os.environ.get("GLINER_API_KEY", ""),
        labels=labels,
        threshold=args.threshold,
        timeout=60,
    )
    names = {name: label for label, name in hook.DISPLAY_NAMES.items()}

    async with httpx.AsyncClient(timeout=60) as client:

        async def post(url: str, body: dict, headers: dict, timeout: int) -> dict:
            response = await client.post(url, json=body, headers=headers, timeout=timeout)
            response.raise_for_status()
            return response.json()

        found = missed = false = 0
        for text, expected in CASES:
            findings = await hook.detect(settings, {"query": text}, post)
            got = {names.get(f.label, f.label) for f in findings}
            found += len(expected & got)
            missed += len(expected - got)
            false += len(got - expected)
            mark = "ok " if got == expected else "ERR"
            shown = ", ".join(f"{f.label} «{f.text}» {f.score:.2f}" for f in findings) or "-"
            print(f"{mark} {text[:60]:60} {shown}")
    print(f"\nfound {found}/{found + missed}, false alarms {false}")
    return 1 if missed or false else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
