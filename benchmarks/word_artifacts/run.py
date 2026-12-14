"""Raw LaTeX and `**` markers in generated Word files (DCC-BS/Feedback#345).

`generate` asks the model for create_docx calls on prompts that invite arrows, symbols and bold labels and saves
the markdown it sent. `count` renders that markdown with the kdkp_office on the import path and counts the
artifacts left in the .docx text, so the same model output can be scored before and after a renderer change:

    flock <lock> uv run python -m benchmarks.word_artifacts.run generate --runs 5 --out content.json
    # --tool-file <older files_tool.py> measures an older docstring
    cd /somewhere/outside/the/repo   # python -m puts the current directory first on the path
    PYTHONPATH=<checkout of the code to score> uv run --project <repo> python <repo>/benchmarks/word_artifacts/run.py count content.json
"""

import argparse
import ast
import inspect
import io
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

PROMPTS = {
    "prozess": "Erstelle ein Word-Dokument «Ablauf Baugesuch»: die fünf Schritte des Baugesuchs als Prozess mit Pfeilen zwischen den Schritten, mit fettem Schrittnamen.",
    "vergleich": "Erstelle ein Word-Dokument, das Velo, ÖV und Auto vergleicht (Kosten, CO2, Zeit). Verwende Symbole wie ≥, ≤, \u00d7 und Pfeile für Trends, die wichtigsten Begriffe fett.",
    "formel": "Erstelle ein kurzes Word-Merkblatt zur Berechnung der Modalsplit-Veränderung: Formel in Worten und mathematischer Notation (LaTeX ist erlaubt), Beispiel mit Zahlen, Kostenangabe in CHF und in $.",
    "wirkung": "Erstelle ein Word-Dokument «Massnahmen und Wirkung»: pro Massnahme eine Ursache-Wirkung-Kette (A → B → C) und eine Zusammenfassung mit fett hervorgehobenen Kernaussagen.",
    "checkliste": "Erstelle eine Word-Checkliste für den Umzug einer Abteilung mit Zeitplan (Ablauf mit Pfeilen), Verantwortlichkeiten in einer Tabelle (Name fett) und Hinweisen (wichtig = fett).",
}
TOOL_FILE = Path(__file__).resolve().parents[2] / "seeder" / "content" / "tools" / "files_tool.py"


def tool_definition(source: Path) -> dict:
    """The create_docx tool as Open WebUI offers it, from the docstring of the seeded tool file."""
    method = next(
        n
        for n in ast.walk(ast.parse(source.read_text()))
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "create_docx"
    )
    head, _, params = inspect.cleandoc(ast.get_docstring(method, clean=False) or "").partition("\n:param")
    described = {m[0]: m[1] for m in re.findall(r":param (\w+): (.+)", ":param" + params)}
    return {
        "type": "function",
        "function": {
            "name": "create_docx",
            "description": head.strip(),
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": described.get("content", "")},
                    "title": {"type": "string", "description": described.get("title", "")},
                },
                "required": ["content"],
            },
        },
    }


# A raw LaTeX artifact: any $...$ span (currency pairs included), a \\( or \\) delimiter or a \\command.
LATEX = re.compile(r"\$[^$\n]+\$|\\\(|\\\)|\\[A-Za-z]{2,}")


def generate(args) -> None:
    base = os.environ.get("BENCH_LLM_URL", "http://localhost:4000/v1")
    key = os.environ.get("BENCH_LLM_KEY", "change-me-local-meter-key")
    out = []
    for name, prompt in PROMPTS.items():
        for run in range(args.runs):
            body = {
                "model": args.model,
                "messages": [
                    {
                        "role": "system",
                        "content": "Du bist Bebbi-Bot der Verwaltung Basel-Stadt. Antworte auf Deutsch.",
                    },
                    {"role": "user", "content": prompt},
                ],
                "tools": [tool_definition(args.tool_file)],
                "temperature": 0.7,
            }
            req = urllib.request.Request(  # noqa: S310
                f"{base}/chat/completions",
                json.dumps(body).encode(),
                {"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
            )
            with urllib.request.urlopen(req, timeout=300) as resp:  # noqa: S310 - the local gateway
                msg = json.load(resp)["choices"][0]["message"]
            calls = msg.get("tool_calls") or []
            arguments = json.loads(calls[0]["function"]["arguments"]) if calls else {}
            out.append({
                "scenario": name,
                "run": run,
                "title": arguments.get("title"),
                "content": arguments.get("content"),
            })
            print(name, run, "tool call" if calls else "NO TOOL CALL", file=sys.stderr)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1))


def count(args) -> None:
    from docx import Document
    from docx.oxml.ns import qn

    from kdkp_office import markdown_to_docx

    rows = json.loads(Path(args.file).read_text())
    totals = {
        "runs": 0,
        "raw_latex_in_markdown": 0,
        "latex": 0,
        "bold_markers": 0,
        "omml_formulas": 0,
        "dollars_next_to_equations": 0,
    }
    for row in rows:
        if not row["content"]:
            continue
        doc = Document(io.BytesIO(markdown_to_docx(row["content"], row["title"])))
        text = "\n".join(
            [p.text for p in doc.paragraphs] + [c.text for t in doc.tables for r in t.rows for c in r.cells]
        )
        latex, bold = len(LATEX.findall(text)), text.count("**")
        totals["runs"] += 1
        totals["raw_latex_in_markdown"] += bool(LATEX.search(row["content"]))
        totals["latex"] += latex
        totals["bold_markers"] += bold
        totals["omml_formulas"] += doc.element.xml.count("<m:oMath>") + doc.element.xml.count("<m:oMath ")
        # A literal $ in a paragraph that also holds an equation is a delimiter that was left behind.
        for p in doc.element.iter(qn("w:p")):
            if p.find(f".//{qn('m:oMath')}") is not None:
                totals["dollars_next_to_equations"] += "".join(t.text or "" for t in p.iter(qn("w:t"))).count("$")
        print(f"{row['scenario']:<11} run {row['run']}: latex {latex}, '**' {bold}")
    print(json.dumps(totals))


def perf(args) -> None:
    """Render time and peak RSS of a formula-dense document of kdkp_office.md.MAX_CHARS characters."""
    import resource
    import time

    from kdkp_office import markdown_to_docx, md

    para = "Absatz mit **fettem** Text. "
    item = "Formel $\\frac{M_{neu} - M_{alt}}{M_{alt}} \\times 100 + a_{%d}^2$ und $$\\sum_{i=1}^{n} x_{%d}^2$$ " + para
    text, i = "", 0
    while len(text) + len(item) + 20 < md.MAX_CHARS:
        text += (item % (i, i)) + ("\n\n" if i % 3 == 2 else "")
        i += 1
    start = time.perf_counter()
    data = markdown_to_docx(text)
    print(
        json.dumps({
            "markdown_chars": len(text),
            "formulas": 2 * i,
            "docx_kb": len(data) // 1000,
            "seconds": round(time.perf_counter() - start, 1),
            "peak_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024,
        })
    )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--model", default="gemma-fast")
    g.add_argument("--tool-file", type=Path, default=TOOL_FILE, help="seeded tool file whose docstring the model sees")
    g.add_argument("--runs", type=int, default=5)
    g.add_argument("--out", required=True)
    g.set_defaults(fn=generate)
    c = sub.add_parser("count")
    c.add_argument("file")
    c.set_defaults(fn=count)
    sub.add_parser("perf").set_defaults(fn=perf)
    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
