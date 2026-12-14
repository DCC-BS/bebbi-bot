"""A small, deterministic stand-in for the web: search engine and pages from the corpus (corpus/*.md).

Open WebUI's "external" web search engine POSTs {"query", "count"} to /search and gets [{link, title, snippet}]; the
web search tool then loads each link through the web loader, which gets the page from here as HTML. One page per group
of paragraphs (§) of a law, at most PAGE_CHARS characters, so a question needs the right page, not just the right law.
Ranking is plain term overlap: good enough to put the right page in the top five for the case questions, and the same
answer every time.

    python tests/e2e/rag_citations/fakeweb.py            # port 8099, corpus next to this file
"""

import html
import json
import math
import os
import re
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CORPUS = Path(os.environ.get("FAKEWEB_CORPUS", Path(__file__).resolve().parent / "corpus"))
BASE = os.environ.get("FAKEWEB_BASE", "http://ragcit-fakeweb:8099")
PAGE_CHARS = 3500
WORD = re.compile(r"[a-zäöüß0-9]+(?:[.,]\d+)?", re.IGNORECASE)
STOP = {
    "der",
    "die",
    "das",
    "und",
    "oder",
    "in",
    "im",
    "zu",
    "zur",
    "zum",
    "von",
    "vom",
    "mit",
    "für",
    "auf",
    "ein",
    "eine",
    "einer",
    "eines",
    "den",
    "dem",
    "des",
    "ist",
    "sind",
    "wie",
    "was",
    "welche",
    "welcher",
    "bei",
    "an",
    "nach",
    "als",
    "es",
    "sich",
    "nicht",
    "werden",
    "wird",
    "kanton",
    "basel",
    "stadt",
    "basel-stadt",
}


def words(text: str) -> list[str]:
    return [w for w in (m.lower() for m in WORD.findall(text)) if w not in STOP]


def pages() -> list[dict]:
    out = []
    for path in sorted(CORPUS.glob("*.md")):
        lines = path.read_text().split("\n")
        law = lines[0].lstrip("# ").strip()
        sg = path.stem.removeprefix("SG_")
        blocks, current = [], []
        for line in lines[4:]:
            if line.startswith("#### ") and current and sum(len(x) for x in current) > PAGE_CHARS * 0.6:
                blocks.append(current)
                current = []
            current.append(line)
        if current:
            blocks.append(current)
        for i, block in enumerate(blocks, 1):
            body = "\n".join(block).strip()
            paras = re.findall(r"^#### (§ \S+)", body, re.MULTILINE)
            span = f"{paras[0]}\u2013{paras[-1].removeprefix('§ ')}" if len(paras) > 1 else (paras[0] if paras else "")
            title = f"{law}, {span}".rstrip(", ")
            out.append({"link": f"{BASE}/sg/{sg}/{i}", "title": title, "law": law, "body": body})
    return out


PAGES = pages()
DF = Counter(w for p in PAGES for w in set(words(p["title"] + " " + p["body"])))


def search(query: str, count: int) -> list[dict]:
    terms = set(words(query))
    scored = []
    for page in PAGES:
        tf = Counter(words(page["title"] + " " + page["body"]))
        score = sum((1 + math.log(tf[t])) * math.log(len(PAGES) / DF[t]) for t in terms if tf[t])
        if score:
            scored.append((score, page))
    scored.sort(key=lambda x: -x[0])
    out = []
    for _, page in scored[:count]:
        first = next((line for line in page["body"].split("\n") if line and not line.startswith("#")), "")
        out.append({"link": page["link"], "title": page["title"], "snippet": first[:220]})
    return out


def render(page: dict) -> str:
    body = []
    for line in page["body"].split("\n"):
        if line.startswith("#"):
            level = min(len(line) - len(line.lstrip("#")), 4)
            body.append(f"<h{level}>{html.escape(line.lstrip('# '))}</h{level}>")
        elif line.strip():
            body.append(f"<p>{html.escape(line)}</p>")
    return (
        f"<!doctype html><html lang='de'><head><meta charset='utf-8'><title>{html.escape(page['title'])}</title>"
        f"</head><body><main><h1>{html.escape(page['title'])}</h1>{''.join(body)}</main></body></html>"
    )


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002 (the base class name)
        pass

    def _send(self, code: int, body: str, content_type: str) -> None:
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if not self.path.startswith("/search"):
            return self._send(404, "{}", "application/json")
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        results = search(str(body.get("query", "")), int(body.get("count") or 5))
        self._send(200, json.dumps(results, ensure_ascii=False), "application/json")

    def do_GET(self):
        if self.path.startswith("/__pages"):
            listing = [{"link": p["link"], "title": p["title"], "chars": len(p["body"])} for p in PAGES]
            return self._send(200, json.dumps(listing, ensure_ascii=False), "application/json")
        for page in PAGES:
            if page["link"].endswith(self.path.rstrip("/")) and self.path.startswith("/sg/"):
                return self._send(200, render(page), "text/html; charset=utf-8")
        self._send(404, "<p>not found</p>", "text/html")


if __name__ == "__main__":
    print(f"{len(PAGES)} pages from {CORPUS}", flush=True)
    port = int(os.environ.get("FAKEWEB_PORT", "8099"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()  # noqa: S104 (in a container)
