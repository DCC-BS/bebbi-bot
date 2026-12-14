"""Checks on a finished scenario: the tool trace and the file the user got back.

Readers reuse the edit tools' own parsing (seeder/content/tools), so "accepted text"
means exactly what read_docx shows after the edit.
"""

import contextlib
import io
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from kdkp_office import docx_edit, pptx_edit, xlsx_edit

docx_tool = docx_edit
pptx_tool = pptx_edit
xlsx_tool = xlsx_edit

EDIT = {".docx": "edit_docx", ".pptx": "edit_pptx", ".xlsx": "edit_xlsx"}
READ = {".docx": "read_docx", ".pptx": "read_pptx", ".xlsx": "read_xlsx"}
CREATE = {".docx": "create_docx", ".pptx": "create_pptx", ".xlsx": "create_xlsx"}


@dataclass
class Run:
    """One finished scenario run."""

    original: Path
    calls: list  # [(tool name, arguments json, result text)]
    answer: str
    files: list  # downloaded files attached to the reply
    seconds: float
    extras: dict = field(default_factory=dict)

    @property
    def ext(self) -> str:
        return self.original.suffix

    @property
    def result(self) -> Path | None:
        typed = [f for f in self.files if f.suffix == self.ext]
        return typed[-1] if typed else None


Check = Callable[[Run], bool]


# --- generic -------------------------------------------------------------------------


def read_before_every_edit(run: Run) -> bool:
    """Every edit_* call that wrote the file follows a read_* call made after the previous write.

    A refused edit changes nothing, so retrying it on the same reading is fine.
    """
    fresh = False
    for name, _args, result in run.calls:
        if name == READ[run.ext]:
            fresh = True
        elif name == EDIT[run.ext] and str(result).startswith(("Created", "Overwrote")):
            if not fresh:
                return False
            fresh = False
    return True


def edited(run: Run) -> bool:
    """At least one edit_* call wrote the file."""
    return any(
        name == EDIT[run.ext] and str(result).startswith(("Created", "Overwrote")) for name, _a, result in run.calls
    )


def no_rebuild(run: Run) -> bool:
    """No create_* call produced a file (the guard refuses it while an upload is attached)."""
    return not any(name == CREATE[run.ext] and "Created the" in str(result) for name, _a, result in run.calls)


def one_file(run: Run) -> bool:
    return len([f for f in run.files if f.suffix == run.ext]) == 1


def opens(run: Run) -> bool:
    if run.result is None:
        return False
    try:
        if run.ext == ".docx":
            from docx import Document

            Document(run.result)
        elif run.ext == ".pptx":
            from pptx import Presentation

            Presentation(run.result)
        else:
            from openpyxl import load_workbook

            load_workbook(run.result)
    except Exception:
        return False
    return True


# --- Word ----------------------------------------------------------------------------


def docx_paragraphs(path: Path) -> list:
    """Paragraph texts with all tracked changes accepted (as read_docx shows them)."""
    from docx import Document

    doc = Document(path)
    return [docx_tool._paragraph_text(p).strip() for p in docx_tool._paragraphs(doc)]


def docx_text(path: Path) -> str:
    return "\n".join(p for p in docx_paragraphs(path) if p)


def reject_restores_original(run: Run) -> bool:
    from docx import Document

    return docx_tool.rejected_text(Document(run.result).element.body) == docx_tool.rejected_text(
        Document(run.original).element.body
    )


def footer_kept(run: Run) -> bool:
    from docx import Document

    return (
        Document(run.result).sections[0].footer.paragraphs[0].text
        == Document(run.original).sections[0].footer.paragraphs[0].text
    )


def tracked(run: Run) -> bool:
    from docx import Document

    body = Document(run.result).element.body
    return body.find(f".//{docx_tool._w('ins')}") is not None or body.find(f".//{docx_tool._w('del')}") is not None


def docx_contains(*needles: str) -> Check:
    def check(run: Run) -> bool:
        text = docx_text(run.result)
        return all(n in text for n in needles)

    check.__name__ = f"contains {', '.join(needles)}"
    return check


def docx_lacks(*needles: str) -> Check:
    def check(run: Run) -> bool:
        text = docx_text(run.result)
        return not any(n in text for n in needles)

    check.__name__ = f"lacks {', '.join(needles)}"
    return check


def docx_unchanged_except(*markers: str) -> Check:
    """Paragraphs that contain none of the markers read exactly as in the original."""

    def check(run: Run) -> bool:
        keep = [p for p in docx_paragraphs(run.original) if p and not any(m in p for m in markers)]
        after = set(docx_paragraphs(run.result))
        return all(p in after for p in keep)

    check.__name__ = "other paragraphs unchanged"
    return check


# --- PowerPoint ----------------------------------------------------------------------


def slide_texts(path: Path) -> list:
    from pptx import Presentation

    prs = Presentation(path)
    return [
        [
            pptx_tool._paragraph_text(p).strip()
            for p in pptx_tool._slide_paragraphs(s)
            if pptx_tool._paragraph_text(p).strip()
        ]
        for s in prs.slides
    ]


def same_slide_count(run: Run) -> bool:
    return len(slide_texts(run.result)) == len(slide_texts(run.original))


def slides_unchanged_except(*slides: int) -> Check:
    def check(run: Run) -> bool:
        before, after = slide_texts(run.original), slide_texts(run.result)
        return all(before[i] == after[i] for i in range(len(before)) if i + 1 not in slides)

    check.__name__ = f"slides other than {', '.join(map(str, slides)) or 'none'} unchanged"
    return check


def slide_has(slide: int, *needles: str) -> Check:
    def check(run: Run) -> bool:
        text = "\n".join(slide_texts(run.result)[slide - 1])
        return all(n in text for n in needles)

    check.__name__ = f"slide {slide} contains {', '.join(needles)}"
    return check


def deck_lacks(*needles: str) -> Check:
    def check(run: Run) -> bool:
        text = "\n".join("\n".join(s) for s in slide_texts(run.result))
        return not any(n in text for n in needles)

    check.__name__ = f"deck lacks {', '.join(needles)}"
    return check


# --- Excel ---------------------------------------------------------------------------


def workbook(path: Path, values: bool = False):
    """Formulas, or values as LibreOffice computes them (the edited copy stores none)."""
    from openpyxl import load_workbook

    if not values:
        return load_workbook(path)
    data = path.read_bytes()
    with contextlib.suppress(xlsx_tool.RenderError):
        data = xlsx_tool.convert_with_libreoffice(data, ".xlsx", "xlsx", 120)
    return load_workbook(io.BytesIO(data), data_only=True)


def cell_is(sheet: str, ref: str, expected) -> Check:
    def check(run: Run) -> bool:
        value = workbook(run.result, values=True)[sheet][ref].value
        if isinstance(expected, float) or isinstance(value, float):
            return value is not None and abs(float(value) - float(expected)) < 1e-6
        return value == expected

    check.__name__ = f"{sheet}!{ref} = {expected}"
    return check


def formula_matches(sheet: str, ref: str, pattern: str) -> Check:
    def check(run: Run) -> bool:
        value = workbook(run.result)[sheet][ref].value
        return isinstance(value, str) and re.fullmatch(pattern, value.replace(" ", ""), re.IGNORECASE) is not None

    check.__name__ = f"{sheet}!{ref} formula ~ {pattern}"
    return check


def cells_unchanged_except(sheet: str, *refs: str) -> Check:
    """Every cell the original has keeps its value or formula, except refs."""

    def check(run: Run) -> bool:
        before, after = workbook(run.original)[sheet], workbook(run.result)[sheet]
        for row in before.iter_rows():
            for cell in row:
                if (
                    cell.coordinate not in refs
                    and cell.value is not None
                    and after[cell.coordinate].value != cell.value
                ):
                    return False
        return True

    check.__name__ = f"{sheet}: other cells unchanged"
    return check


def other_sheets_unchanged(*sheets: str) -> Check:
    """Sheets not named keep every value; trivially true when no file came back."""

    def check(run: Run) -> bool:
        if run.result is None:
            return True
        before, after = workbook(run.original), workbook(run.result)
        for ws in before.worksheets:
            if ws.title in sheets:
                continue
            for row in ws.iter_rows():
                for cell in row:
                    if after[ws.title][cell.coordinate].value != cell.value:
                        return False
        return True

    check.__name__ = "untouched sheets unchanged"
    return check
