"""Fetch the test corpus: nine Basel-Stadt laws from the Gesetzessammlung, as Markdown (one file per law).

    uv run python tests/e2e/rag_citations/fetch_corpus.py

Staff law on purpose: Personalgesetz and its Verordnung, Lohngesetz, Arbeitszeit, Pensionierung, Pensionskasse, IDG and
IDV regulate neighbouring things with similar words, so a citation to the wrong file or the wrong paragraph is easy to
make and easy to see. The files are committed (corpus/*.md) so the cases stay valid when a law changes; rerun this to
refresh them and check the needles in cases_*.json again.
"""

import html
import json
import re
import urllib.request
from pathlib import Path

API = "https://www.gesetzessammlung.bs.ch/api/de/texts_of_law/{}/show_as_json"
LAWS = ("162.100", "162.110", "162.200", "162.320", "164.100", "153.260", "153.270", "165.100", "166.100")
CORPUS = Path(__file__).resolve().parent / "corpus"

TAG = re.compile(r"<[^>]+>")
FOOTNOTE = re.compile(r"<a class=\"footnote\".*?</a>", re.DOTALL)


def text(fragment: str) -> str:
    fragment = FOOTNOTE.sub("", fragment)
    fragment = fragment.replace("<strong>*</strong>", "")
    return re.sub(r"\s+", " ", html.unescape(TAG.sub(" ", fragment))).strip()


def render(node: dict, depth: int, out: list[str]) -> None:
    kind = node.get("type")
    number = text((node.get("number") or {}).get("de", ""))
    title = text((node.get("text") or {}).get("de", ""))
    body = (node.get("html_content") or {}).get("de", "")
    if kind == "title" and (number or title):
        out.append(f"\n{'#' * min(depth + 1, 4)} {number} {title}".rstrip())
    elif kind == "article":
        heading = text(re.sub(r"<div class='article_number'>.*?</div>", "", body, flags=re.DOTALL))
        out.append(f"\n#### {number} {heading}".rstrip())
    elif (kind in ("paragraph", "enumeration", "enumeration_item") and body) or (
        body and kind not in ("title", "article")
    ):
        line = text(body)
        if line:
            out.append(line)
    for child in node.get("children") or []:
        render(child, depth + (kind == "title" and bool(number or title)), out)


def fetch(number: str) -> tuple[str, str]:
    with urllib.request.urlopen(API.format(number), timeout=60) as response:  # noqa: S310 (fixed https URL)
        law = json.load(response)["text_of_law"]
    document = law["selected_version"]["json_content"]["document"]
    out = [
        f"# {law['title']} (SG {number})",
        "",
        f"{law['text_of_law_dates_str']}. {law['selected_version']['version_dates_str']}.",
        f"Quelle: {law.get('canonical_link') or API.format(number)}",
    ]
    render(document["content"], 1, out)
    return law["title"], "\n".join(out).replace("\xa0", " ") + "\n"


def main() -> None:
    CORPUS.mkdir(exist_ok=True)
    for number in LAWS:
        title, markdown = fetch(number)
        path = CORPUS / f"SG_{number}.md"
        path.write_text(markdown)
        print(f"{path.name}: {title} ({len(markdown):,} characters)")


if __name__ == "__main__":
    main()
