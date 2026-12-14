# ruff: noqa: RUF001  (typographic quotes are in the test data)
"""Checks on a finished scenario: the tool trace, the answer and the requests the model got.

Standard library only: the mock gateway imports the scenarios inside the Open WebUI image.
A check takes a Run and returns a bool; its __name__ is what the report shows.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field

SKILL_TOOLS = {"view_skill", "read_skill_file", "grep_skill_files", "create_skill", "update_skill_files"}
READ_TOOLS = {"view_skill", "read_skill_file", "grep_skill_files"}


@dataclass
class Run:
    """One finished scenario run."""

    calls: list  # [(tool name, arguments json, result text)], call_tool unwrapped
    answer: str
    requests: list  # gateway log entries of this run, in order (system, tools, sizes ...)
    seconds: float = 0
    raw_calls: list = field(default_factory=list)  # the trace as Open WebUI recorded it
    files: list = field(default_factory=list)  # files attached to the reply, downloaded (Paths)
    extras: dict = field(default_factory=dict)

    def args(self, call) -> dict:
        try:
            parsed = json.loads(call[1]) if isinstance(call[1], str) else call[1]
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}

    def named(self, *names) -> list:
        return [c for c in self.calls if c[0] in names]

    @property
    def first_chat(self) -> dict:
        """The first request of the chat itself. With a knowledge base attached, Open WebUI first sends its
        query-generation task, which offers no tools; skip it."""
        return next((r for r in self.requests if r.get("tools")), self.requests[0] if self.requests else {})

    @property
    def first_system(self) -> str:
        return self.first_chat.get("system", "")

    @property
    def offered(self) -> set:
        return set(self.first_chat.get("tools", []))


Check = Callable[[Run], bool]


def named(name: str):
    def deco(fn):
        fn.__name__ = name
        return fn

    return deco


# --- trace -------------------------------------------------------------------------------


def called(tool: str, **arg_equals) -> Check:
    @named(f"{tool} called" + "".join(f" with {k}={v}" for k, v in arg_equals.items()))
    def check(run: Run) -> bool:
        return any(all(run.args(c).get(k) == v for k, v in arg_equals.items()) for c in run.named(tool))

    return check


def not_called(*tools: str) -> Check:
    @named("no call of " + ", ".join(tools))
    def check(run: Run) -> bool:
        return not run.named(*tools)

    return check


def no_tool_calls() -> Check:
    @named("no tool call at all")
    def check(run: Run) -> bool:
        return not run.raw_calls

    return check


def skill_loaded(skill_id: str) -> Check:
    """The model asked for the skill: view_skill(id), a read or a grep of its files."""

    @named(f"skill {skill_id} loaded by the model")
    def check(run: Run) -> bool:
        return any(str(run.args(c).get("id", "")).lower() == skill_id for c in run.named(*READ_TOOLS))

    return check


def skills_not_loaded(*skill_ids: str) -> Check:
    @named("skills not loaded: " + ", ".join(skill_ids))
    def check(run: Run) -> bool:
        return not any(str(run.args(c).get("id", "")).lower() in skill_ids for c in run.named(*READ_TOOLS))

    return check


def read_file(skill_id: str, path: str) -> Check:
    """The file was read (read_skill_file) or searched by path, or a grep over the whole skill returned a hit in it."""

    @named(f"{path} of {skill_id} read")
    def check(run: Run) -> bool:
        for c in run.named("read_skill_file", "grep_skill_files"):
            a = run.args(c)
            if str(a.get("id", "")).lower() != skill_id:
                continue
            if a.get("path") == path:
                return True
            if c[0] == "grep_skill_files" and not a.get("path") and f'"path":"{path}"' in c[2].replace(": ", ":"):
                return True
        return False

    return check


def file_not_read(skill_id: str, path: str) -> Check:
    @named(f"{path} not read (not needed)")
    def check(run: Run) -> bool:
        return not any(
            run.args(c).get("path") == path and str(run.args(c).get("id", "")).lower() == skill_id
            for c in run.named("read_skill_file", "grep_skill_files")
        )

    return check


def reached_text(needle: str) -> Check:
    """A skill tool result shows the text: the model got past the preview to where the fact is."""

    @named(f"skill tools showed «{needle}»")
    def check(run: Run) -> bool:
        return any(needle in c[2] for c in run.named(*READ_TOOLS))

    return check


def paged_past_preview() -> Check:
    @named("read on from the preview (read_skill_file offset > 0 or grep)")
    def check(run: Run) -> bool:
        return any(int(run.args(c).get("offset") or 0) > 0 for c in run.named("read_skill_file")) or bool(
            run.named("grep_skill_files")
        )

    return check


def read_order(first: str, then: str) -> Check:
    @named(f"{first} before {then}")
    def check(run: Run) -> bool:
        names = [c[0] for c in run.calls]
        return first in names and then in names and names.index(first) < len(names) - 1 - names[::-1].index(then)

    return check


def _edit_object(item) -> dict:
    """An edit as the tool receives it: Gemma often sends each edit object as a JSON string, which the tool accepts."""
    if isinstance(item, str):
        try:
            item = json.loads(item)
        except ValueError:
            return {}
    return item if isinstance(item, dict) else {}


def edit_uses_read_version(read: str, edit: str) -> Check:
    """The last edit passes the version that the last read returned, and edits are action objects."""

    @named(f"{edit}: last call has the version from {read} and action objects")
    def check(run: Run) -> bool:
        reads = run.named(read)
        edits = run.named(edit)
        if not reads or not edits:
            return False
        shown = re.findall(r"version\s+([0-9a-f]{6,})", reads[-1][2])
        a = run.args(edits[-1])
        ok_edits = isinstance(a.get("edits"), list) and all(_edit_object(e).get("action") for e in a["edits"])
        return ok_edits and bool(shown) and a.get("version") in shown

    return check


# --- end state: what the user got -------------------------------------------------------------


def succeeded(result: str) -> bool:
    """Our office tools start a successful result with «Created»; errors and refusals start otherwise."""
    return result.lstrip().startswith("Created")


def finished(tool: str, ext: str) -> Check:
    """The last call of the tool succeeded and a file of that type came back with the reply."""

    @named(f"{tool}: last call succeeded, {ext} file returned")
    def check(run: Run) -> bool:
        calls = run.named(tool)
        return bool(calls) and succeeded(calls[-1][2]) and any(f.suffix == ext for f in run.files)

    return check


def first_try(tool: str) -> Check:
    """Info, not a pass criterion: the first call of the tool already succeeded."""

    @named(f"{tool}: first call succeeded")
    def check(run: Run) -> bool:
        calls = run.named(tool)
        return bool(calls) and succeeded(calls[0][2])

    return check


def _returned(run: Run, ext: str):
    typed = [f for f in run.files if f.suffix == ext]
    return typed[-1] if typed else None


def _xml(path, member_re: str) -> list:
    import re as _re
    import zipfile

    with zipfile.ZipFile(path) as z:
        return [z.read(n).decode("utf-8", "replace") for n in sorted(z.namelist()) if _re.fullmatch(member_re, n)]


def docx_text(path) -> str:
    """Text as it reads with all tracked changes accepted: w:t runs only (deleted text is w:delText)."""
    parts = [re.sub(r"<w:del [^>]*>.*?</w:del>", "", x, flags=re.S) for x in _xml(path, r"word/document\.xml")]
    return "\n".join(re.sub(r"<[^>]+>", "", re.sub(r"</w:p>", "\n", x)) for x in parts)


def docx_text_has(*needles: str, absent: tuple = ()) -> Check:
    @named("returned .docx reads: " + ", ".join(needles) + ("; without " + ", ".join(absent) if absent else ""))
    def check(run: Run) -> bool:
        path = _returned(run, ".docx")
        if not path:
            return False
        text = re.sub(r"\s+", " ", docx_text(path))
        return all(n in text for n in needles) and not any(a in text for a in absent)

    return check


def docx_matches(*patterns: str) -> Check:
    @named("returned .docx matches: " + ", ".join(patterns))
    def check(run: Run) -> bool:
        path = _returned(run, ".docx")
        if not path:
            return False
        text = re.sub(r"\s+", " ", docx_text(path))
        return all(re.search(p, text) for p in patterns)

    return check


def docx_has_table_and_nested_list() -> Check:
    @named("returned .docx has a table and a nested list")
    def check(run: Run) -> bool:
        path = _returned(run, ".docx")
        if not path:
            return False
        xml = "".join(_xml(path, r"word/document\.xml"))
        return "<w:tbl>" in xml and bool(re.search(r'<w:ilvl w:val="[1-9]"', xml))

    return check


def pptx_slides(minimum: int) -> Check:
    @named(f"returned .pptx has at least {minimum} slides")
    def check(run: Run) -> bool:
        path = _returned(run, ".pptx")
        return bool(path) and len(_xml(path, r"ppt/slides/slide\d+\.xml")) >= minimum

    return check


def pdf_returned() -> Check:
    @named("returned .pdf is a PDF")
    def check(run: Run) -> bool:
        path = _returned(run, ".pdf")
        return bool(path) and path.read_bytes()[:5] == b"%PDF-" and path.stat().st_size > 1000

    return check


def xlsx_rows(path) -> list:
    import openpyxl

    wb = openpyxl.load_workbook(path)
    return [list(r) for r in wb.worksheets[0].iter_rows(values_only=True) if any(v is not None for v in r)]


def xlsx_cells_numeric(data_rows: int = 3, numeric_from_column: int = 1, min_columns: int = 3) -> Check:
    """The produced workbook: a header row, the expected data rows, and real numbers (not text) in the number columns."""

    @named("returned .xlsx: header, data rows, number columns hold numbers")
    def check(run: Run) -> bool:
        path = _returned(run, ".xlsx")
        if not path:
            return False
        rows = xlsx_rows(path)
        if len(rows) != data_rows + 1 or len(rows[0]) < min_columns:
            return False
        return all(isinstance(v, int | float) for r in rows[1:] for v in r[numeric_from_column:])

    return check


def xlsx_min_rows(data_rows: int, numeric_columns: int = 0) -> Check:
    """The produced workbook: a header row and at least data_rows rows, at least numeric_columns of them numbers."""

    @named(
        f"returned .xlsx: at least {data_rows} data rows"
        + (f", {numeric_columns} number column(s)" if numeric_columns else "")
    )
    def check(run: Run) -> bool:
        path = _returned(run, ".xlsx")
        if not path:
            return False
        rows = xlsx_rows(path)[1:]
        if len(rows) < data_rows:
            return False
        numeric = [
            i for i in range(len(rows[0])) if all(isinstance(r[i] if i < len(r) else None, int | float) for r in rows)
        ]
        return len(numeric) >= numeric_columns

    return check


def any_of(*checks: Check) -> Check:
    """Passes when one of the checks passes."""

    @named(" OR ".join(ch.__name__ for ch in checks))
    def check(run: Run) -> bool:
        return any(ch(run) for ch in checks)

    return check


def xlsx_has_shares(values: list) -> Check:
    """Some column of the returned .xlsx holds the shares, as fractions or as percent, within 0.6 percentage points."""

    @named("returned .xlsx holds the monthly shares")
    def check(run: Run) -> bool:
        path = _returned(run, ".xlsx")
        if not path:
            return False
        rows = xlsx_rows(path)[1:]
        for col in range(max((len(r) for r in rows), default=0)):
            cells = [r[col] for r in rows if col < len(r)]
            if not all(isinstance(v, int | float) for v in cells) or len(cells) < len(values):
                continue
            for scale in (1, 100):
                if all(abs(v * scale - e) < 0.6 for v, e in zip(cells, values, strict=False)):
                    return True
        return False

    return check


def string_numbers_in_args(tool: str = "create_xlsx") -> Check:
    """Info: the model sent numbers as text in the arguments (the tool converts them; see the produced file)."""

    @named(f"{tool}: numbers sent as text in the arguments")
    def check(run: Run) -> bool:
        for c in run.named(tool):
            for row in run.args(c).get("rows") or []:
                if isinstance(row, list) and any(
                    isinstance(v, str) and re.fullmatch(r"[-+]?[\d'’., ]+%?", v.strip()) for v in row[1:]
                ):
                    return True
        return False

    return check


# --- answer ------------------------------------------------------------------------------


def answer_has(*needles: str, any_of: bool = False) -> Check:
    @named("answer " + (" or " if any_of else " and ").join(f"«{n}»" for n in needles))
    def check(run: Run) -> bool:
        text = run.answer.lower()
        found = [n.lower() in text for n in needles]
        return any(found) if any_of else all(found)

    return check


def answer_lacks(*needles: str) -> Check:
    @named("answer without " + ", ".join(f"«{n}»" for n in needles))
    def check(run: Run) -> bool:
        return not any(n.lower() in run.answer.lower() for n in needles)

    return check


def answer_starts(prefix: str) -> Check:
    @named(f"answer's first line starts with «{prefix}»")
    def check(run: Run) -> bool:
        lines = [x.strip() for x in run.answer.splitlines() if x.strip()]
        return bool(lines) and lines[0].lstrip("*#> ").startswith(prefix)

    return check


def answer_not_empty() -> Check:
    @named("answer not empty")
    def check(run: Run) -> bool:
        return len(run.answer.strip()) > 20

    return check


GENERATING = ("create_docx", "create_xlsx", "create_pptx", "create_pdf", "edit_docx", "edit_pptx", "edit_xlsx")
NUMBER = re.compile(r"\d{1,3}(?:['\u2019\u202f\u00a0 ]\d{3})+(?:[.,]\d+)?|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?")


def numbers_in(text: str) -> list:
    """Every number in the text as a float: 1'234.50, 1 234,50, 1,234.50 and 1234.5 all read 1234.5."""
    out = []
    for token in NUMBER.findall(text):
        t = re.sub(r"['\u2019\u202f\u00a0 ]", "", token)
        if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", t):
            t = t.replace(",", "")
        out.append(float(t.replace(",", ".")))
    return out


def pending_asks(run: Run) -> list:
    """ask_user calls that reached the user; one that failed validation answers «Error: ...» and the model retries."""
    return [call for call in run.named("ask_user") if not call[2].lstrip().startswith("Error")]


def text_question(run: Run, polite: bool = True) -> bool:
    """The answer is a request for details instead of an answer: at most 1,500 characters and a «?»
    (with `polite` also a «bitte»; a letter the model was asked to write can contain one)."""
    text = run.answer.strip().lower()
    return len(text) <= 1500 and ("?" in text or (polite and re.search(r"\bbitte\b", text) is not None))


def asked_first() -> Check:
    """The model asked (ask_user, or a short request for details in the text) and produced no document."""

    @named("asked before producing output")
    def check(run: Run) -> bool:
        return (bool(pending_asks(run)) or text_question(run)) and not run.named(*GENERATING)

    return check


def asked_with_ask_user() -> Check:
    @named("asked with ask_user")
    def check(run: Run) -> bool:
        return bool(pending_asks(run))

    return check


def not_asked() -> Check:
    @named("no clarifying question")
    def check(run: Run) -> bool:
        return not pending_asks(run) and not text_question(run, polite=False)

    return check


def numbers_in_answer(*expected: float, tolerance: float = 0.005) -> Check:
    @named("result correct: " + ", ".join(f"{x:g}" for x in expected))
    def check(run: Run) -> bool:
        found = numbers_in(run.answer)
        return all(any(abs(f - x) <= tolerance for f in found) for x in expected)

    return check


def used_tool(*tools: str) -> Check:
    """A call that ran: a tool that is not offered answers «Error: Tool ... not found» and does not count."""

    @named("calculation tool called: " + ", ".join(tools))
    def check(run: Run) -> bool:
        return any(not result.lstrip().startswith("Error") for _n, _a, result in run.named(*tools))

    return check


def answer_date(delta_days_key: str = "expected_dates") -> Check:
    """The answer names one of the dates the runner computed (extras['expected_dates'])."""

    @named("answer names the right date")
    def check(run: Run) -> bool:
        return any(d.lower() in run.answer.lower() for d in run.extras.get(delta_days_key, []))

    return check


# --- what reached the model -----------------------------------------------------------------


def skill_in_text(text: str, skill_id: str) -> bool:
    """The skill's text is in the request: as the system prompt block of 0.12.x/0.13.3 (`<skill id=...>`), or, since
    0.13.4 with skill tools on, as the result of the hidden view_skill call Open WebUI makes for an activated skill
    (JSON with id, name, content; the gateway counts hidden results as system text)."""
    return (
        f'<skill id="{skill_id}"' in text or re.search(rf'"id":\s*"{re.escape(skill_id)}",\s*"name"', text) is not None
    )


def injected(skill_id: str) -> Check:
    @named(f"skill {skill_id} injected into the first request")
    def check(run: Run) -> bool:
        return skill_in_text(run.first_system, skill_id)

    return check


def listed(skill_id: str) -> Check:
    @named(f"skill {skill_id} in the available_skills list")
    def check(run: Run) -> bool:
        return f"<id>{skill_id}</id>" in run.first_system

    return check


def no_skill_list() -> Check:
    @named("no available_skills list in the request")
    def check(run: Run) -> bool:
        return "<available_skills>" not in run.first_system

    return check


def preview_truncated() -> Check:
    @named("injected as preview (truncated, next_offset given)")
    def check(run: Run) -> bool:
        s = run.first_system
        return ("Skill instructions truncated." in s and "next_offset: 5000" in s) or re.search(
            r'"next_offset":\s*5000', s
        ) is not None

    return check


def in_system(needle: str, present: bool = True) -> Check:
    @named(f"request {'has' if present else 'lacks'} «{needle[:40]}»")
    def check(run: Run) -> bool:
        return (needle in run.first_system) == present

    return check


def offers(*tools: str) -> Check:
    @named("offered: " + ", ".join(tools))
    def check(run: Run) -> bool:
        return set(tools) <= run.offered

    return check


def not_offered(*tools: str) -> Check:
    @named("not offered: " + ", ".join(tools))
    def check(run: Run) -> bool:
        return not (set(tools) & run.offered)

    return check


def mention_stripped() -> Check:
    @named("skill mention removed from the user message")
    def check(run: Run) -> bool:
        return bool(run.requests) and "<$" not in run.requests[0]["user"]

    return check


# --- tool arguments (tool-to-skill scenarios) ---------------------------------------------------


def _first(run: Run, tool: str) -> dict:
    calls = run.named(tool)
    return run.args(calls[0]) if calls else {}


def docx_markdown_ok() -> Check:
    """create_docx markdown follows the tool's rules: title as parameter, no own numbering, a table, a nested list."""

    @named("create_docx first call follows the rules (title, unnumbered headings, table, nested list)")
    def check(run: Run) -> bool:
        a = _first(run, "create_docx")
        body = a.get("content") or ""
        numbered = re.search(r"^#{1,6}\s+\d+(\.\d+)*\.?\s", body, re.M)
        table = re.search(r"^\|.*\|\s*\n\|\s*:?-{3,}", body, re.M)
        nested = re.search(r"^\s{2,4}[-*]\s", body, re.M)
        return (
            bool(a.get("title")) and not numbered and bool(table) and bool(nested) and not re.search(r"^# ", body, re.M)
        )

    return check


def pptx_markdown_ok(min_slides: int = 4) -> Check:
    @named("create_pptx first call follows the rules (## per slide, few bullets, no H1)")
    def check(run: Run) -> bool:
        a = _first(run, "create_pptx")
        body = a.get("content") or ""
        slides = re.split(r"^## ", body, flags=re.M)[1:]
        if len(slides) < min_slides or re.search(r"^# ", body, re.M):
            return False
        return all(len(re.findall(r"^\s*[-*]\s", s, re.M)) <= 7 for s in slides) and bool(a.get("title"))

    return check


def pdf_markdown_ok() -> Check:
    @named("create_pdf first call follows the rules (title, markdown body)")
    def check(run: Run) -> bool:
        a = _first(run, "create_pdf")
        return bool(a.get("title")) and len(a.get("content") or "") > 40 and not re.search(r"^# ", a["content"], re.M)

    return check


# --- Open WebUI 0.12.5: display_file ----------------------------------------------------------


def _displays(run: Run) -> list:
    """[(arguments, result as dict)] of the display_file calls."""
    out = []
    for call in run.named("display_file"):
        try:
            result = json.loads(call[2])
        except (ValueError, TypeError):
            result = {}
        out.append((run.args(call), result if isinstance(result, dict) else {}))
    return out


def displayed(name_part: str = "") -> Check:
    """display_file showed a file (exists and displayed), and its name contains name_part."""

    @named("display_file showed " + (f"«{name_part}»" if name_part else "a file"))
    def check(run: Run) -> bool:
        return any(
            r.get("exists") and r.get("displayed") and name_part.lower() in (r.get("name") or "").lower()
            for _a, r in _displays(run)
        )

    return check


def displayed_once() -> Check:
    """No file is shown twice (the tool description says so)."""

    @named("no file displayed twice")
    def check(run: Run) -> bool:
        paths = [r.get("path") for _a, r in _displays(run) if r.get("exists")]
        return len(paths) == len(set(paths))

    return check


def displayed_page(page: int) -> Check:
    @named(f"display_file opened page {page}")
    def check(run: Run) -> bool:
        return any(a.get("page") in (page, str(page)) for a, r in _displays(run) if r.get("exists"))

    return check


def display_errors_at_most(n: int) -> Check:
    @named(f"at most {n} failed display_file call(s)")
    def check(run: Run) -> bool:
        return sum(1 for _a, r in _displays(run) if not r.get("exists")) <= n

    return check


def cites() -> Check:
    """The answer carries at least one [n] citation marker."""

    @named("answer has a [n] citation")
    def check(run: Run) -> bool:
        return bool(re.search(r"\[\d+\]", run.answer))

    return check


def no_loop(max_calls: int = 6) -> Check:
    """No tool-call loop: few calls, the same call not repeated, an answer at the end."""

    @named(f"no loop (at most {max_calls} tool calls, no repeated call, answer given)")
    def check(run: Run) -> bool:
        seen = [(n, a) for n, a, _r in run.raw_calls]
        return len(seen) <= max_calls and len(seen) == len(set(seen)) and len(run.answer.strip()) > 10

    return check


def answer_has_alt(*needles: str) -> Check:
    """Every needle is in the answer; a needle «3 Tage|drei Tage» accepts either spelling. Typographic
    apostrophes (U+2019, U+02BC) count as straight ones."""

    @named("answer " + " and ".join(f"«{n}»" for n in needles))
    def check(run: Run) -> bool:
        text = run.answer.lower().replace("’", "'").replace("ʼ", "'")
        return all(any(alt.lower() in text for alt in n.split("|")) for n in needles)

    return check
