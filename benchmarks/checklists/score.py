"""Score a checklist answer against a fixture's reference.json. Pure, no I/O.

The answer is the model's status table (method skill, step 6): rows `| Nr. | Prüfpunkt | Status | Befund |`.
A row's number, with or without the section letter (`A7a`, `B13`), can be an item (`7`), a sub-item (`7a`, `12c`) or a range of sub-items in the same cell (`7a-d`, scored as 7a).
An item reported only as a whole (`7`) counts for every sub-item the reference has (`7a` to `7p`).
"""

import re

STATUSES = ("nicht anwendbar", "zu beurteilen", "teilweise", "erfüllt", "fehlt")
SCORED = (
    "1",
    "2",
    "3",
    "4",
    "5",
    "6",
    "7a",
    "7b",
    "7c",
    "7d",
    "7p",
    "8",
    "9",
    "10",
    "12a",
    "12b",
    "12c",
    "13",
    "14",
    "15",
    "16",
)
SECTION_ITEMS = {"B": ("12", "12a", "12b", "12c", "13", "14"), "C": ("15", "16")}
SUB_MARK = re.compile(r"\b\d{1,2}([a-e])\b[^✓✗|]{0,120}?([✓✗])")
NOT_APPLICABLE = re.compile(r"nicht (anwendbar|relevant|zutreffend)", re.IGNORECASE)
PARENT = {k: re.match(r"\d+", k).group() for k in SCORED}
NUMBER = re.compile(r"^\s*\**\s*(?:[ABC]\s*[.\-]?\s*)?(\d{1,2})\s*([a-e]|p)?\b", re.IGNORECASE)


def status_of(cell: str) -> str | None:
    """The first checklist status named in a table cell (`✅ erfüllt`, `**teilweise**`), else None."""
    text = (
        cell
        .lower()
        .replace("nicht zutreffend", "nicht anwendbar")
        .replace("n/a", "nicht anwendbar")
        .replace("nicht erfüllt", "fehlt")
    )
    found = [(text.find(s), s) for s in STATUSES if s in text]
    return min(found)[1] if found else None


def table_rows(answer: str) -> list[list[str]]:
    """Cells of every markdown table row in the answer (header and separator rows dropped)."""
    rows = []
    for line in answer.splitlines():
        line = line.strip()
        if not (line.startswith("|") and line.endswith("|")):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c) or not c for c in cells):
            continue
        rows.append(cells)
    return rows


def item_key(num: str, sub: str) -> str:
    """`7` + `e` is the plausibility line the model numbers 7e; the reference calls it 7p."""
    sub = sub.lower()
    return num + ("p" if (num, sub) == ("7", "e") else sub)


def row_statuses(answer: str) -> dict[str, str]:
    """{item: status} from rows that name an item and a status; the first row wins."""
    out: dict[str, str] = {}
    for cells in table_rows(answer):
        m = NUMBER.match(cells[0])
        status = next((s for c in cells[1:] if (s := status_of(c))), None) if m else None
        if status:
            out.setdefault(item_key(m.group(1), m.group(2) or ""), status)
    return out


def sections_not_applicable(answer: str) -> list[str]:
    """Items of sections declared not applicable in prose («Abschnitt B (Finanzvermögen): nicht anwendbar»)."""
    lines = answer.splitlines()
    return [
        item
        for section, items in SECTION_ITEMS.items()
        if any(
            re.search(rf"\b(abschnitt|teil)\s*\**\s*{section}\b", line, re.IGNORECASE) and NOT_APPLICABLE.search(line)
            for line in lines
        )
        for item in items
    ]


def sub_item_marks(answer: str) -> dict[str, str]:
    """Sub-items marked inside a whole-item row's finding («7a … ✓, 7c … ✗»)."""
    out: dict[str, str] = {}
    for cells in table_rows(answer):
        m = NUMBER.match(cells[0])
        if not m or m.group(2):
            continue
        for sub, mark in SUB_MARK.findall(" ".join(cells[1:])):
            out.setdefault(item_key(m.group(1), sub), "erfüllt" if mark == "✓" else "teilweise")
    return out


def parse_statuses(answer: str) -> dict[str, str]:
    """{item: status} from the answer's tables; the first row that names an item wins."""
    out = row_statuses(answer)
    for item in sections_not_applicable(answer):
        out.setdefault(item, "nicht anwendbar")
    for item, status in sub_item_marks(answer).items():
        if item in PARENT:
            out.setdefault(item, status)
    # An item rated only as a whole stands for its sub-items.
    for item in SCORED:
        parent = PARENT[item]
        if item not in out and item != parent and parent in out:
            out[item] = out[parent]
    return out


def score(answer: str, reference: dict) -> dict:
    """Compare the answer with the reference: item accuracy, planted gaps found, false alarms."""
    got = parse_statuses(answer)
    items = reference["items"]
    rows = []
    for item in SCORED:
        ref = items[item]
        status = got.get(item)
        rows.append({
            "item": item,
            "expected": ref["expected"],
            "accept": ref["accept"],
            "got": status,
            "ok": status in ref["accept"],
        })
    gap_items = sorted({g["item"] for g in reference["planted_gaps"]}, key=SCORED.index)
    found = [i for i in gap_items if got.get(i) not in (None, "erfüllt")]
    # A false alarm: an item the reference rates erfüllt (and only erfüllt is defensible) that the answer flags.
    false_alarms = [r["item"] for r in rows if r["accept"] == ["erfüllt"] and r["got"] in ("teilweise", "fehlt")]
    incidental = sorted({g["item"] for g in reference.get("incidental_gaps", [])}, key=SCORED.index)
    applicable = [r for r in rows if r["expected"] != "nicht anwendbar"]
    return {
        "items_ok": sum(r["ok"] for r in rows),
        "items": len(rows),
        "applicable_ok": sum(r["ok"] for r in applicable),
        "applicable": len(applicable),
        "missing": [r["item"] for r in rows if r["got"] is None],
        "gaps_found": found,
        "gaps": gap_items,
        "false_alarms": false_alarms,
        "incidental": incidental,
        "incidental_found": [i for i in incidental if got.get(i) not in (None, "erfüllt")],
        "rows": rows,
    }
