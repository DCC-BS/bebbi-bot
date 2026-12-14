"""Everything we add to Open WebUI that runs in or next to its process, with the scenarios that measure it.

A scenario's `setup()` runs inside the worker process, builds its input and returns an async `call()` that
returns (outcome, note); outcome is "ok" for work done and "error" for a clean refusal. Anything raised from
`call()` is a crash. `limits()` reads the real module, so a limit that does not exist reads as None.
"""

import asyncio
import contextlib
import inspect
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from types import SimpleNamespace

from benchmarks.resources import env, fixtures

Call = Callable[[], Awaitable[tuple[str, str]]]
KB, MB = 1_000, 1_000_000
USER = {"id": "bench-user", "role": "user"}


@dataclass
class Scenario:
    name: str
    setup: Callable[[], Call]
    kind: str = "realistic"  # realistic | worst
    expect: str = "ok"  # ok | error | either
    rounds: int = 3
    needs_libreoffice: bool = False
    spawns: int = 0  # LibreOffice processes one call starts at once
    concurrency: tuple = (1, 4, 8)
    timeout_s: int = 240


@dataclass
class Component:
    id: str
    name: str
    kind: str  # tool | function | loader | route | patch | lib
    file: str
    runs_in: str  # event_loop | thread | subprocess | external
    untrusted_input: bool
    scenarios: list = field(default_factory=list)
    limits: Callable[[], dict] = lambda: {}
    pathological: Callable[[int], Call] | None = None  # input of `size` characters for the linearity check
    needs_libreoffice: bool = False
    notes: str = ""
    entry: str = ""


REGISTRY: list = []


def get(component_id: str) -> Component:
    return next(c for c in REGISTRY if c.id == component_id)


def register(component: Component) -> Component:
    REGISTRY.append(component)
    return component


def first(module, *names):
    """The first of these module attributes that is set (semaphores count by their size)."""
    for name in names:
        value = getattr(module, name, None)
        if value is not None:
            return value
    return None


def slots(module, *names):
    """Size of the first semaphore found under these names."""
    sem = first(module, *names)
    if sem is None:
        return None
    return getattr(sem, "_initial_value", None) or getattr(sem, "_value", None)


def classify(text, ok_prefixes: tuple) -> tuple:
    text = text if isinstance(text, str) else str(text)
    return ("ok" if text.startswith(ok_prefixes) else "error", text[:160].replace("\n", " "))


async def _noop(*_a, **_kw):
    return None


async def _invoke(method, kwargs: dict):
    """Call a tool method with Open WebUI's injected arguments, those it declares."""
    injected = {"__user__": USER, "__files__": [], "__chat_id__": "c", "__message_id__": "m"}
    accepted = inspect.signature(method).parameters
    return await method(**{k: v for k, v in injected.items() if k in accepted}, **kwargs)


# Old per-format tool name -> (kdkp_office module with its logic, format key of the files tool's private methods,
# valve prefix). All functions are methods of the one seeded files tool now (seeder/content/tools/files_tool.py).
LOGIC = {
    "generate_docx_tool": (None, "docx", "word_"),
    "generate_pptx_tool": (None, "pptx", "slides_"),
    "generate_pdf_tool": (None, "pdf", "pdf_"),
    "generate_xlsx_tool": ("kdkp_office.xlsx_table", "xlsxc", "excel_create_"),
    "edit_docx_tool": ("kdkp_office.docx_edit", "docx", "word_"),
    "edit_pptx_tool": ("kdkp_office.pptx_edit", "pptx", "slides_"),
    "edit_xlsx_tool": ("kdkp_office.xlsx_edit", "xlsx", "excel_"),
}


def _files_tool():
    return env.load_tool("files_tool")


def _logic(tool: str):
    """The kdkp_office module with the tool's constants and helpers, or the files tool when there is none."""
    name = LOGIC[tool][0]
    return env.import_module(name) if name else _files_tool()


def _quiet_storage(module) -> list:
    """Replace the module's Open WebUI storage calls with in-memory ones; returns the list of stored sizes."""
    stored: list = []

    async def persist(data, *_a, **_kw):
        stored.append(len(data))
        return "file-1"

    async def store_copy(data, *_a, **_kw):
        stored.append(len(data))
        return "file-1", "copy.bin", False

    targets = [module]
    with contextlib.suppress(ImportError):
        targets.append(env.import_module("kdkp_office.office_service"))
    for target in targets:
        if hasattr(target, "persist"):
            target.persist = persist
        if hasattr(target, "attach"):
            target.attach = _noop
        if hasattr(target, "store_copy"):
            target.store_copy = store_copy
    return stored


# ---------------------------------------------------------------------------
# create_* tools (generate_*_tool.py): markdown or rows in, an office file out
# ---------------------------------------------------------------------------


def _create(tool: str, method: str, content_fn: Callable[[], object], title: bool = True, extra=None) -> Callable:
    def setup() -> Call:
        module = _files_tool()
        _quiet_storage(module)
        tools = module.Tools()
        content = content_fn()
        _warm_imports()

        async def call():
            kwargs = {"content": content} if isinstance(content, str) else dict(content)
            if title and isinstance(content, str):
                kwargs["title"] = "Bericht"
            kwargs.update(extra or {})
            result = await _invoke(getattr(tools, method), kwargs)
            return classify(result, ("Created",))

        return call

    return setup


def _warm_imports() -> None:
    """The tools import their renderer on first use, on the event loop; a running pod has done that long ago."""
    for name in ("kdkp_office", "openpyxl"):
        with contextlib.suppress(ImportError):
            env.import_module(name)


def _markdown_cap(tool_module_name: str, *names, default=300 * KB) -> int:
    """Characters of the tool's input cap, or `default` when there is none (the worst case then is the default)."""
    return first(_logic(tool_module_name), *names) or first(_files_tool(), *names) or default


def markdown_scenarios(tool: str, method: str, cap_names: tuple, lo: bool = False, library: str = "") -> list:
    spawns = 1 if lo else 0

    def at_cap():
        cap = _markdown_cap(tool, *cap_names)
        return fixtures.pathological_markdown(min(cap - 1000, 300 * KB), "brackets")

    def build(name, fn, kind="realistic", expect="ok", rounds=3):
        return Scenario(
            name,
            _create(tool, method, fn),
            kind=kind,
            expect=expect,
            rounds=rounds if not lo else 2,
            needs_libreoffice=lo,
            spawns=spawns,
        )

    return [
        build("realistic: 20 kB report", lambda: fixtures.memo_markdown(20 * KB)),
        build("realistic: 100 kB report", lambda: fixtures.memo_markdown(100 * KB), rounds=2),
        build("worst at the cap: pathological markdown", at_cap, "worst", "either", rounds=2),
        build("over the cap: 1 MB repetition loop", lambda: fixtures.repetition(MB), "worst", "error", rounds=2),
    ]


def _markdown_pathological(method: str, kind: str = "brackets") -> Callable[[int], Call]:
    def make(size: int) -> Call:
        content = fixtures.pathological_markdown(size, kind)

        async def call():
            # Straight to the renderer: the linearity check is about the parser, not about the input cap.
            from kdkp_office import markdown_to_docx, markdown_to_pptx

            fn = markdown_to_pptx if method == "create_pptx" else markdown_to_docx
            await asyncio.to_thread(fn, content)
            return "ok", ""

        return call

    return make


def _limits_for(tool: str, cap_names: tuple, slot_names: tuple, lib_modules: tuple = (), timeout_names=()):
    def limits() -> dict:
        module = _files_tool()
        mods = [_logic(tool), module] + [env.import_module(m) for m in lib_modules]
        cap = next((first(m, *cap_names) for m in mods if first(m, *cap_names)), None)
        slot = next((slots(m, *slot_names) for m in mods if slots(m, *slot_names)), None)
        timeout = next((first(m, *timeout_names) for m in mods if first(m, *timeout_names)), None)
        timeout = timeout or first(module.Tools().valves, LOGIC[tool][2] + "timeout")
        return {"max_input_chars": cap, "concurrency": slot, "timeout_s": timeout, "other": None}

    return limits


CAP = ("MAX_CONTENT_CHARS", "MAX_CHARS", "MAX_CELLS")
SLOTS = ("_BUILDS", "_WORKBOOK_JOBS", "_CREATE_SLOTS", "_SLOTS")

register(
    Component(
        "create_docx",
        "create_docx",
        "tool",
        "seeder/content/tools/files_tool.py",
        "thread",
        True,
        markdown_scenarios("generate_docx_tool", "create_docx", CAP),
        _limits_for("generate_docx_tool", CAP, SLOTS, ("kdkp_office.md", "kdkp_office.word")),
        _markdown_pathological("create_docx"),
        entry="Tools.create_docx -> asyncio.to_thread(kdkp_office.markdown_to_docx)",
        notes="Markdown from the model is parsed by markdown-it-py and written with python-docx in a worker thread; pure Python, so it holds the GIL.",
    )
)
register(
    Component(
        "create_pptx",
        "create_pptx",
        "tool",
        "seeder/content/tools/files_tool.py",
        "thread",
        True,
        markdown_scenarios("generate_pptx_tool", "create_pptx", CAP),
        _limits_for("generate_pptx_tool", CAP, SLOTS, ("kdkp_office.md", "kdkp_office.slides")),
        _markdown_pathological("create_pptx"),
        entry="Tools.create_pptx -> asyncio.to_thread(kdkp_office.markdown_to_pptx)",
        notes="Same parser as create_docx, python-pptx writer.",
    )
)
register(
    Component(
        "create_pdf",
        "create_pdf",
        "tool",
        "seeder/content/tools/files_tool.py",
        "subprocess",
        True,
        markdown_scenarios("generate_pdf_tool", "create_pdf", CAP, lo=True),
        _limits_for("generate_pdf_tool", CAP, SLOTS, ("kdkp_office.md", "kdkp_office.pdf"), ("DEFAULT_TIMEOUT",)),
        None,
        needs_libreoffice=True,
        entry="Tools.create_pdf -> asyncio.to_thread(kdkp_office.markdown_to_pdf) (WeasyPrint, md.render_slot: 150k chars, 2 slots)",
        notes="Document is built in Python, then converted by a LibreOffice process (a few hundred MB each).",
    )
)


def _xlsx_rows(rows: int, cols: int = 8) -> dict:
    return {
        "headers": [f"Spalte {c}" for c in range(cols)],
        "rows": [
            [r if c == 0 else (r * c * 1.5 if c % 2 else f"Text {r}/{c}") for c in range(cols)] for r in range(rows)
        ],
    }


def _xlsx_pathological(size: int) -> Call:
    module = _logic("generate_xlsx_tool")
    rows = [["x" * 20] * 5 for _ in range(max(1, size // 100))]

    async def call():
        await asyncio.to_thread(module.build_workbook, rows, None, None)
        return "ok", ""

    return call


def xlsx_scenarios() -> list:
    def build(name, fn, kind="realistic", expect="ok", rounds=3):
        return Scenario(
            name, _create("generate_xlsx_tool", "create_xlsx", fn, title=False), kind=kind, expect=expect, rounds=rounds
        )

    return [
        build("realistic: 200 rows x 8", lambda: _xlsx_rows(200)),
        build("realistic: 5,000 rows x 8", lambda: _xlsx_rows(5000), rounds=2),
        build("worst: 100,000 rows x 8 (800k cells)", lambda: _xlsx_rows(100_000), "worst", "either", rounds=2),
        build("over the cap: 250,000 rows x 8 (2M cells)", lambda: _xlsx_rows(250_000), "worst", "error", rounds=1),
    ]


register(
    Component(
        "create_xlsx",
        "create_xlsx",
        "tool",
        "image/site-packages/kdkp_office/xlsx_table.py",
        "event_loop",
        True,
        xlsx_scenarios(),
        _limits_for("generate_xlsx_tool", ("MAX_ROWS", "MAX_CELLS", "MAX_CONTENT_CHARS"), SLOTS),
        _xlsx_pathological,
        entry="Tools.create_xlsx -> build_workbook (called directly, not in a thread, in main)",
        notes="Builds the workbook with openpyxl on the event loop in main; fb345 moves it behind a semaphore.",
    )
)


# ---------------------------------------------------------------------------
# edit_* tools: read, edit and render a file the user attached
# ---------------------------------------------------------------------------


def _edit_tool(
    tool: str,
    data_fn: Callable[[], bytes],
    name: str,
    method: str,
    kwargs_fn: Callable[[object, bytes], dict],
    ok: tuple,
):
    def setup() -> Call:
        module = _files_tool()
        _quiet_storage(module)
        data = data_fn()
        tools = module.Tools()
        fmt = LOGIC[tool][1]

        async def fetch(*_a, **_kw):
            # What load_file(checked=True) does after reading the bytes from storage: the archive check of the
            # Word and PowerPoint tools (the ones with a _fetch step).
            if hasattr(type(tools), f"_{fmt}_fetch"):
                from kdkp_office.chat_files import check_archive as check

                try:
                    check(data)
                except Exception as e:
                    return None, None, None, f"The file {name!r} could not be opened: {e}", False
            return data, name, "file-1", None, False

        if hasattr(type(tools), f"_{fmt}_fetch"):
            setattr(tools, f"_{fmt}_fetch", fetch)
        else:
            setattr(tools, f"_{fmt}_open", fetch)  # the xlsx functions have no _fetch step
        kwargs = kwargs_fn(module, data)

        async def call():
            result = await _invoke(getattr(tools, method), kwargs)
            return classify(result if isinstance(result, str) else result[0], ok)

        return call

    return setup


def _version(module, data):
    fn = getattr(module, "file_version", None)
    if fn is None:
        fn = env.import_module("kdkp_office.chat_files").file_version
    return fn(data)


def _docx_edits(count: int, paragraphs: int) -> list:
    edits = []
    for i in range(count):
        n = 2 + (i * max(1, paragraphs // max(count, 1))) % max(paragraphs, 1)
        edits.append({"action": "replace", "find": f"Absatz {n}.", "replace": f"Absatz {n} (geprüft)."})
    return edits


def docx_scenarios() -> list:
    pages30 = lambda: fixtures.docx_bytes(600, table_rows=20)
    return [
        Scenario(
            "realistic: read 30 pages",
            _edit_tool("edit_docx_tool", pages30, "a.docx", "read_docx", lambda m, d: {}, ("Text of",)),
        ),
        Scenario(
            "realistic: edit 5 paragraphs",
            _edit_tool(
                "edit_docx_tool",
                pages30,
                "a.docx",
                "edit_docx",
                lambda m, d: {"edits": _docx_edits(5, 600), "version": _version(m, d)},
                ("Created", "Overwrote"),
            ),
        ),
        Scenario(
            "realistic: render 3 pages (LibreOffice)",
            _edit_tool(
                "edit_docx_tool",
                lambda: fixtures.docx_bytes(150),
                "a.docx",
                "render_docx",
                lambda m, d: {"pages": "1-3"},
                ("Pages",),
            ),
            needs_libreoffice=True,
            spawns=1,
            rounds=2,
        ),
        Scenario(
            "worst: read 20,000 paragraphs",
            _edit_tool(
                "edit_docx_tool",
                lambda: fixtures.docx_bytes(20_000, table_rows=500),
                "a.docx",
                "read_docx",
                lambda m, d: {},
                ("Text of",),
            ),
            "worst",
            "either",
            rounds=2,
        ),
        Scenario(
            "worst at the cap: edit with 200 replacements",
            _edit_tool(
                "edit_docx_tool",
                lambda: fixtures.docx_bytes(3000),
                "a.docx",
                "edit_docx",
                lambda m, d: {"edits": _docx_edits(200, 3000), "version": _version(m, d)},
                ("Created", "Overwrote"),
            ),
            "worst",
            "either",
            rounds=2,
        ),
        Scenario(
            "worst: rewrite one 200 kB paragraph",
            _edit_tool(
                "edit_docx_tool",
                lambda: fixtures.docx_one_paragraph(200 * KB),
                "a.docx",
                "edit_docx",
                lambda m, d: {
                    "edits": [{"action": "rewrite", "paragraph": 1, "text": fixtures.plain_text(200 * KB)[::-1]}],
                    "version": _version(m, d),
                },
                ("Created", "Overwrote", "The document already"),
            ),
            "worst",
            "either",
            rounds=1,
            timeout_s=120,
        ),
        Scenario(
            "worst at the cap: 9 MB of XML in a docx",
            _edit_tool(
                "edit_docx_tool", lambda: fixtures.docx_bomb(9), "a.docx", "read_docx", lambda m, d: {}, ("Text of",)
            ),
            "worst",
            "ok",
            rounds=2,
        ),
        Scenario(
            "over the cap: 150 MB of XML in a 0.3 MB docx",
            _edit_tool(
                "edit_docx_tool", lambda: fixtures.docx_bomb(150), "a.docx", "read_docx", lambda m, d: {}, ("Text of",)
            ),
            "worst",
            "error",
            rounds=1,
        ),
    ]


def _edit_limits(tool: str, slot_names=("_PARSE_SLOTS", "_WORKBOOK_JOBS"), lo_names=("_LIBREOFFICE_SLOTS",)):
    def limits() -> dict:
        module = _logic(tool)
        valves = _files_tool().Tools().valves
        prefix = LOGIC[tool][2]
        render_timeout = first(valves, prefix + "render_timeout", prefix + "recalc_timeout")
        return {
            "max_input_chars": first(module, "MAX_FILE_BYTES", "MAX_UNPACKED_BYTES")
            or first(valves, prefix + "max_file_bytes"),
            "concurrency": slots(module, *slot_names),
            "timeout_s": render_timeout,
            "other": (
                f"LibreOffice slots {slots(module, *lo_names)}; read cap {first(valves, prefix + 'max_read_chars')} chars"
            ),
        }

    return limits


def _docx_rewrite_pathological(size: int) -> Call:
    module = _logic("edit_docx_tool")
    old = fixtures.plain_text(size)
    new = old[::-1]

    async def call():
        await asyncio.to_thread(module._diff_spans, old, new)
        return "ok", ""

    return call


register(
    Component(
        "edit_docx",
        "read_docx / edit_docx / render_docx",
        "tool",
        "image/site-packages/kdkp_office/docx_edit.py",
        "thread",
        True,
        docx_scenarios(),
        _edit_limits("edit_docx_tool"),
        _docx_rewrite_pathological,
        entry="Tools.read_docx / edit_docx / render_docx -> python-docx in asyncio.to_thread; render via LibreOffice (2 slots)",
        notes="The attached .docx is untrusted input: python-docx unzips and parses it whole; the edit text comes from the model.",
    )
)


def pptx_scenarios() -> list:
    deck = lambda: fixtures.pptx_bytes(40)
    return [
        Scenario(
            "realistic: read 40 slides",
            _edit_tool(
                "edit_pptx_tool", deck, "a.pptx", "read_pptx", lambda m, d: {}, ("Text of", "Slides", "Folie", "Inhalt")
            ),
        ),
        Scenario(
            "realistic: edit 5 paragraphs",
            _edit_tool(
                "edit_pptx_tool",
                deck,
                "a.pptx",
                "edit_pptx",
                lambda m, d: {
                    "edits": [
                        {"action": "replace", "find": f"Folie {n}", "replace": f"Folie {n} (neu)"}
                        for n in range(31, 36)
                    ],
                    "version": _version(m, d),
                },
                ("Created", "Overwrote"),
            ),
            rounds=3,
        ),
        Scenario(
            "realistic: render 3 slides (LibreOffice)",
            _edit_tool(
                "edit_pptx_tool",
                lambda: fixtures.pptx_bytes(10),
                "a.pptx",
                "render_pptx",
                lambda m, d: {"slides": "1-3"},
                ("Slides",),
            ),
            needs_libreoffice=True,
            spawns=1,
            rounds=2,
        ),
        Scenario(
            "worst: read 1,000 slides",
            _edit_tool(
                "edit_pptx_tool",
                lambda: fixtures.pptx_bytes(1000),
                "a.pptx",
                "read_pptx",
                lambda m, d: {},
                ("Text of", "Slides", "Folie", "Inhalt"),
            ),
            "worst",
            "either",
            rounds=2,
        ),
        Scenario(
            "worst: rewrite one 200 kB paragraph",
            _edit_tool(
                "edit_pptx_tool",
                lambda: fixtures.pptx_bytes(2),
                "a.pptx",
                "edit_pptx",
                lambda m, d: {
                    "edits": [{"action": "insert", "slide": 2, "paragraph": 1, "text": fixtures.plain_text(200 * KB)}],
                    "version": _version(m, d),
                },
                ("Created", "Overwrote"),
            ),
            "worst",
            "either",
            rounds=1,
            timeout_s=120,
        ),
        Scenario(
            "worst at the cap: 9 MB of XML in a pptx",
            _edit_tool(
                "edit_pptx_tool",
                lambda: _pptx_bomb(9),
                "a.pptx",
                "read_pptx",
                lambda m, d: {},
                ("Text of", "Slides", "Folie", "Inhalt"),
            ),
            "worst",
            "ok",
            rounds=2,
        ),
        Scenario(
            "over the cap: 150 MB of XML in a pptx",
            _edit_tool(
                "edit_pptx_tool",
                lambda: _pptx_bomb(150),
                "a.pptx",
                "read_pptx",
                lambda m, d: {},
                ("Text of", "Slides", "Folie", "Inhalt"),
            ),
            "worst",
            "error",
            rounds=1,
        ),
    ]


def _pptx_bomb(megabytes: int) -> bytes:
    prefix = (
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        b'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:cSld><p:spTree>'
    )
    unit = b"<p:sp><p:txBody><a:p><a:r><a:t>aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa</a:t></a:r></a:p></p:txBody></p:sp>"
    return fixtures.zip_bomb(
        fixtures.pptx_bytes(2), "ppt/slides/slide1.xml", megabytes, prefix, unit, b"</p:spTree></p:cSld></p:sld>"
    )


def _pptx_pathological(size: int) -> Call:
    module = _logic("edit_pptx_tool")
    old = fixtures.plain_text(size)

    async def call():
        await asyncio.to_thread(module._diff_spans, old, old[::-1])
        return "ok", ""

    return call


register(
    Component(
        "edit_pptx",
        "read_pptx / edit_pptx / render_pptx",
        "tool",
        "image/site-packages/kdkp_office/pptx_edit.py",
        "thread",
        True,
        pptx_scenarios(),
        _edit_limits("edit_pptx_tool"),
        _pptx_pathological,
        entry="Tools.read_pptx / edit_pptx / render_pptx -> python-pptx in asyncio.to_thread; render via LibreOffice (2 slots)",
        notes="Same shape as edit_docx for an attached .pptx.",
    )
)


def xlsx_edit_scenarios() -> list:
    book = lambda: fixtures.xlsx_bytes(5000)
    cells = lambda m, d: {
        "edits": [{"sheet": "Daten", "cell": f"B{n}", "value": n * 2} for n in range(2, 12)],
        "version": _version(m, d),
    }
    return [
        Scenario(
            "realistic: read 5,000 rows",
            _edit_tool("edit_xlsx_tool", book, "a.xlsx", "read_xlsx", lambda m, d: {}, ("Cells of",)),
            needs_libreoffice=True,
            spawns=1,
            rounds=2,
        ),
        Scenario(
            "realistic: edit 10 cells + recalculation",
            _edit_tool("edit_xlsx_tool", book, "a.xlsx", "edit_xlsx", cells, ("Created", "Overwrote")),
            needs_libreoffice=True,
            spawns=2,
            rounds=2,
        ),
        Scenario(
            "worst: edit 20,000-row workbook, 5,000 cells",
            _edit_tool(
                "edit_xlsx_tool",
                lambda: fixtures.xlsx_bytes(20_000),
                "a.xlsx",
                "edit_xlsx",
                lambda m, d: {
                    "edits": [{"sheet": "Daten", "cell": f"B{n}", "value": n} for n in range(2, 5002)],
                    "version": _version(m, d),
                },
                ("Created", "Overwrote"),
            ),
            "worst",
            "either",
            needs_libreoffice=True,
            spawns=2,
            rounds=1,
        ),
        Scenario(
            "over the cap: 150 MB of XML in an xlsx",
            _edit_tool(
                "edit_xlsx_tool", lambda: fixtures.xlsx_bomb(150), "a.xlsx", "read_xlsx", lambda m, d: {}, ("Cells of",)
            ),
            "worst",
            "error",
            rounds=1,
        ),
    ]


def _xlsx_edit_pathological(size: int) -> Call:
    module = _logic("edit_xlsx_tool")
    data = fixtures.xlsx_bytes(max(1, size // 100))

    async def call():
        await asyncio.to_thread(module.read_workbook, data, False, 10, 60_000, 500)
        return "ok", ""

    return call


register(
    Component(
        "edit_xlsx",
        "read_xlsx / edit_xlsx",
        "tool",
        "image/site-packages/kdkp_office/xlsx_edit.py",
        "thread",
        True,
        xlsx_edit_scenarios(),
        _edit_limits("edit_xlsx_tool", ("_PARSE_SLOTS", "_WORKBOOK_JOBS")),
        _xlsx_edit_pathological,
        entry="Tools.read_xlsx / edit_xlsx -> openpyxl in asyncio.to_thread; LibreOffice recalculation (2 slots)",
        notes="openpyxl keeps every cell as an object, so memory grows with cells, not file size.",
    )
)


# ---------------------------------------------------------------------------
# web_search_rewrite: scraped pages are untrusted text
# ---------------------------------------------------------------------------


def _web_search(page_fn: Callable[[], str], pages: int = 3):
    def setup() -> Call:
        module = env.load_tool("web_search_rewrite_tool")
        page = page_fn()
        results = json.dumps([
            {"title": f"Treffer {i}", "link": f"https://example.org/{i}", "snippet": "Kurzbeschreibung " * 5}
            for i in range(pages)
        ])

        async def search(**_kw):
            return results

        async def fetch(_request, _url):
            return page, []

        module.builtin_search_web = search
        module.get_content_from_url = fetch
        module.Config = None
        tools = module.Tools()
        tools.valves.enforce_web_search_permission = False

        async def event_call(_event):
            return {"value": "aktuelle Lage"}

        async def emitter(_event):
            return None

        async def call():
            result = await tools.search_web(
                "aktuelle Lage",
                5,
                __request__=object(),
                __user__=USER,
                __event_emitter__=emitter,
                __event_call__=event_call,
            )
            return classify(result, ("<source",))

        return call

    return setup


def _web_page(chars: int) -> str:
    base = (
        "# Seite\n\nText mit [Link](https://example.org/a?x=1) und ![Bild](https://example.org/b.png) "
        "sowie einer Zeile.\n\n"
    ) * (chars // 100 + 1)
    return base[:chars]


def web_pathological(size: int) -> Call:
    module = env.load_tool("web_search_rewrite_tool")
    text = "![" * (size // 2)

    async def call():
        module.Tools._compact(text)
        return "ok", ""

    return call


def web_scenarios() -> list:
    return [
        Scenario("realistic: 3 pages of 30 kB", _web_search(lambda: _web_page(30 * KB))),
        Scenario("worst: 3 pages of 5 MB", _web_search(lambda: _web_page(5 * MB)), "worst", "ok", rounds=2),
        Scenario(
            "worst: 3 pages of 400 kB, unclosed '![' and '[a]('",
            _web_search(lambda: "![" * 100_000 + "[a](" * 50_000),
            "worst",
            "ok",
            rounds=2,
        ),
    ]


def _web_limits() -> dict:
    module = env.load_tool("web_search_rewrite_tool")
    valves = module.Tools().valves
    return {
        "max_input_chars": first(module, "MAX_RAW_PAGE_CHARS") or None,
        "concurrency": first(valves, "fetch_count"),
        "timeout_s": first(valves, "fetch_timeout"),
        "other": f"{valves.max_chars_per_page} chars per page after compaction; fetch_count {valves.fetch_count}",
    }


register(
    Component(
        "web_search_rewrite",
        "search_web",
        "tool",
        "seeder/content/tools/web_search_rewrite_tool.py",
        "event_loop",
        True,
        web_scenarios(),
        _web_limits,
        web_pathological,
        entry="Tools.search_web -> _fetch_contents -> _compact / _truncate (on the event loop)",
        notes="Scraped web pages are untrusted text. Compaction runs on the event loop before the per-page cap.",
    )
)


# ---------------------------------------------------------------------------
# Functions (filters): run on every chat request
# ---------------------------------------------------------------------------


def _context_usage(messages: int):
    def setup() -> Call:
        module = env.load_function("context_usage")
        flt = module.Filter()
        flt.valves.context_sizes = {"gemma": 131072}
        body = {
            "messages": [
                {
                    "role": "user" if i % 2 == 0 else "assistant",
                    "content": "x" * 400,
                    "usage": {"total_tokens": 1000, "input_tokens": 800, "output_tokens": 200},
                }
                for i in range(messages)
            ]
        }

        async def emitter(_event):
            return None

        async def call():
            await flt.outlet(body, __event_emitter__=emitter, __metadata__={}, __model__={"id": "gemma"})
            return "ok", ""

        return call

    return setup


def _office_hint(files: int):
    def setup() -> Call:
        module = env.load_function("office_edit_hint")
        flt = module.Filter()
        tool_ids = list(module.TOOL_IDS.values()) if hasattr(module, "TOOL_IDS") else [module.TOOL_ID]

        async def call():
            body = {
                "files": [{"type": "file", "name": f"datei-{i}.docx"} for i in range(files)],
                "messages": [{"role": "user", "content": "Bitte kürzen"}],
            }
            await flt.inlet(body, {"tool_ids": tool_ids})
            return "ok", ""

        return call

    return setup


def _context_pathological(size: int) -> Call:
    return _context_usage(max(1, size // 500))()


def _hint_pathological(size: int) -> Call:
    return _office_hint(max(1, size // 20))()


def _image_limit(turns: int, images_per_turn: int):
    """A chat of `turns` user messages with `images_per_turn` small data-URL images each, every call a fresh copy."""

    def setup() -> Call:
        module = env.load_function("image_limit")
        flt = module.Filter()
        image = {"type": "image_url", "image_url": {"url": "data:image/png;base64," + "A" * 200}}

        async def emitter(_event):
            return None

        async def call():
            messages = []
            for _ in range(turns):
                messages.append({
                    "role": "user",
                    "content": [{"type": "text", "text": "x" * 200}] + [dict(image) for _ in range(images_per_turn)],
                })
                messages.append({"role": "assistant", "content": "y" * 200})
            messages.append({"role": "user", "content": "Und jetzt?"})
            await flt.request(
                {"messages": messages}, __event_emitter__=emitter, __metadata__={"message_id": f"m{turns}"}
            )
            return "ok", ""

        return call

    return setup


def _image_limit_pathological(size: int) -> Call:
    return _image_limit(max(1, size // 300), 1)()


register(
    Component(
        "context_usage",
        "context_usage (filter outlet)",
        "function",
        "seeder/content/functions/context_usage.py",
        "event_loop",
        False,
        [
            Scenario("realistic: 20 messages", _context_usage(20), rounds=5),
            Scenario("worst: 5,000 messages", _context_usage(5000), "worst", "ok", rounds=5),
        ],
        lambda: {
            "max_input_chars": None,
            "concurrency": None,
            "timeout_s": None,
            "other": "one pass over the message list, no I/O",
        },
        _context_pathological,
        entry="Filter.outlet on every chat response",
        notes="Hot path: runs once per assistant message. Input is the chat history, which is the user's own.",
    )
)
register(
    Component(
        "office_edit_hint",
        "office_edit_hint (filter inlet)",
        "function",
        "seeder/content/functions/office_edit_hint.py",
        "event_loop",
        False,
        [
            Scenario("realistic: 2 attached files", _office_hint(2), rounds=5),
            Scenario("worst: 500 attached files", _office_hint(500), "worst", "ok", rounds=5),
        ],
        lambda: {
            "max_input_chars": None,
            "concurrency": None,
            "timeout_s": None,
            "other": "one pass over the attached files, no I/O",
        },
        _hint_pathological,
        entry="Filter.inlet on every chat request",
        notes="Hot path: runs once per user message.",
    )
)
register(
    Component(
        "image_limit",
        "image_limit (filter request)",
        "function",
        "seeder/content/functions/image_limit.py",
        "event_loop",
        False,
        [
            Scenario("realistic: 10 turns, 2 images each", _image_limit(10, 2), rounds=5),
            Scenario("worst: 2,000 turns, 5 images each", _image_limit(2000, 5), "worst", "ok", rounds=5),
        ],
        lambda: {
            "max_input_chars": None,
            "concurrency": None,
            "timeout_s": None,
            "other": "one pass over the message list, no I/O, no regex",
        },
        _image_limit_pathological,
        entry="Filter.request before every call to the model (also each tool-loop step)",
        notes="Hot path: runs once per model call. Input is the chat history, which is the user's own.",
    )
)


# ---------------------------------------------------------------------------
# kdkp_office.md: the markdown parser every create_* tool uses
# ---------------------------------------------------------------------------


def _md_parse(content_fn: Callable[[], str]):
    """Parse the way the renderers do: inside md.render_slot, which is where a branch with limits checks the size."""

    def setup() -> Call:
        md = env.import_module("kdkp_office.md")
        text = content_fn()
        guard = getattr(md, "render_slot", None)

        async def call():
            def work():
                if guard is None:
                    return md.parse(text)
                with guard(text):
                    return md.parse(text)

            try:
                await asyncio.to_thread(work)
            except Exception as e:
                if type(e).__name__ == "LimitError":
                    return "error", str(e)[:100]
                raise
            return "ok", ""

        return call

    return setup


def _md_pathological(size: int) -> Call:
    return _md_parse(lambda: fixtures.pathological_markdown(size, "brackets"))()


register(
    Component(
        "kdkp_office_md",
        "kdkp_office.md (markdown parser)",
        "lib",
        "image/site-packages/kdkp_office/md.py",
        "thread",
        True,
        [
            Scenario("realistic: parse 100 kB report", _md_parse(lambda: fixtures.memo_markdown(100 * KB))),
            Scenario(
                "worst at the cap: parse 150 kB of '['",
                _md_parse(lambda: fixtures.pathological_markdown(150 * KB, "brackets")),
                "worst",
                "either",
                rounds=2,
            ),
            Scenario(
                "worst at the cap: parse 150 kB of table rows",
                _md_parse(lambda: fixtures.pathological_markdown(150 * KB, "table_rows")),
                "worst",
                "either",
                rounds=2,
            ),
            Scenario(
                "over the cap: parse 400 kB of '['",
                _md_parse(lambda: fixtures.pathological_markdown(400 * KB, "brackets")),
                "worst",
                "error",
                rounds=1,
            ),
        ],
        lambda: {
            "max_input_chars": first(env.import_module("kdkp_office.md"), "MAX_CHARS", "MAX_MARKDOWN_CHARS"),
            "concurrency": None,
            "timeout_s": None,
            "other": None,
        },
        _md_pathological,
        entry="kdkp_office.md.parse (markdown-it-py + normalize regex)",
        notes="Shared by create_docx, create_pptx and (main) create_pdf. markdown-it-py is pure Python.",
    )
)


# ---------------------------------------------------------------------------
# Hooks that run inside the Open WebUI process
# ---------------------------------------------------------------------------


def _fake_server(kind: str, *args) -> tuple:
    """Start benchmarks.resources.fake_servers in its own process; returns (process, port)."""
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "benchmarks.resources.fake_servers", kind, *map(str, args)],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        cwd=str(env.HARNESS_ROOT),
        env={**os.environ, "PYTHONPATH": str(env.HARNESS_ROOT)},
    )
    line = proc.stdout.readline()
    if not line.startswith("PORT "):
        proc.kill()
        raise RuntimeError("fake server did not start")
    threading.Thread(target=proc.wait, daemon=True).start()
    import atexit

    atexit.register(proc.kill)
    return proc, int(line.split()[1])


def _install_loader_stubs() -> None:
    import types

    if "open_webui.retrieval.loaders.main" not in sys.modules:
        env.install_open_webui_stubs()
        loaders = types.ModuleType("open_webui.retrieval.loaders")
        loaders.__path__ = []
        main = types.ModuleType("open_webui.retrieval.loaders.main")
        main.AIOHTTP_CLIENT_SESSION_SSL = True

        class DoclingLoader:
            def load(self):
                return []

        main.DoclingLoader = DoclingLoader
        sys.modules["open_webui.retrieval.loaders"] = loaders
        sys.modules["open_webui.retrieval.loaders.main"] = main
    try:
        import langchain_core.documents  # noqa: F401
    except ImportError:
        from dataclasses import (
            dataclass as dc,
            field as fld,
        )

        @dc
        class Document:
            page_content: str
            metadata: dict = fld(default_factory=dict)

        core = types.ModuleType("langchain_core")
        core.__path__ = []
        docs = types.ModuleType("langchain_core.documents")
        docs.Document = Document
        sys.modules["langchain_core"] = core
        sys.modules["langchain_core.documents"] = docs


def _dr_app():
    import types

    env.install_open_webui_stubs()
    os.environ["DCC_DEEP_RESEARCH_DELIVERY_SECRET"] = "s" * 40
    import base64

    from starlette.applications import Starlette

    marker = base64.urlsafe_b64encode(json.dumps({"state": "job", "job": "J1"}).encode()).decode()
    message = {
        "role": "assistant",
        "model": "bebbi_deep_research.v1",
        "user_id": "alice",
        "content": f"Wird erstellt\n[//]: # (research-agent:{marker})",
    }

    class Chats:
        @staticmethod
        async def get_chat_by_id(_chat_id):
            return SimpleNamespace(user_id="alice")

        @staticmethod
        async def get_message_by_id_and_message_id(_chat_id, _message_id):
            return dict(message)

        @staticmethod
        async def upsert_message_to_chat_by_id_and_message_id(_chat_id, _message_id, _update):
            return None

    async def get_event_emitter(_info, _update_db=True):
        async def emit(_event):
            return None

        return emit

    class EVENTS:
        MESSAGE_UPDATED = "message.updated"
        MESSAGE_EVENT_RECEIVED = "message.event_received"

    async def publish_event(_request, _event, **_kw):
        return None

    for name in ("open_webui.socket", "open_webui.models"):
        sys.modules.setdefault(name, types.ModuleType(name))
        sys.modules[name].__path__ = []
    for name, attrs in (
        ("open_webui.models.chats", {"Chats": Chats}),
        ("open_webui.socket.main", {"get_event_emitter": get_event_emitter}),
        ("open_webui.events", {"EVENTS": EVENTS, "publish_event": publish_event}),
    ):
        module = types.ModuleType(name)
        module.__dict__.update(attrs)
        sys.modules[name] = module
    module = env.import_module("dr_delivery")
    app = Starlette()
    module.install_dr_delivery_hook(SimpleNamespace(app=app))
    return app, module


def _dr_payload(content_chars: int, source_chars: int = 0, sources: int = 0) -> bytes:
    return json.dumps(
        {
            "chat_id": "c1",
            "message_id": "m1",
            "job_id": "J1",
            "user_id": "alice",
            "content": fixtures.plain_text(content_chars),
            "sources": [
                {
                    "source": {"name": f"Quelle {i}"},
                    "document": [fixtures.plain_text(source_chars // max(sources, 1))],
                    "metadata": [{"source": f"https://example.org/{i}"}],
                }
                for i in range(sources)
            ],
        },
        ensure_ascii=False,
    ).encode()


def _dr(body_fn: Callable[[], bytes], secret: str = "s" * 40, chunked: bool = False, repeat: int = 1):
    def setup() -> Call:
        import httpx

        app, module = _dr_app()
        body = body_fn()

        async def stream():
            for i in range(0, len(body), 64 * 1024):
                yield body[i : i + 64 * 1024]

        async def call():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=120
            ) as client:
                statuses = []
                for _ in range(repeat):
                    response = await client.post(
                        module.ROUTE,
                        content=stream() if chunked else body,
                        headers={"Authorization": f"Bearer {secret}"},
                    )
                    statuses.append(response.status_code)
            return ("ok" if statuses[-1] == 200 else "error"), f"HTTP {statuses[-1]}"

        return call

    return setup


def _dr_pathological(size: int) -> Call:
    _app, module = _dr_app()
    text = "[//]: # (research-agent:" + "A" * 10 + ")\n" + ("x\n" * (size // 2))

    async def call():
        module._marker_job(text)
        return "ok", ""

    return call


def _dr_limits() -> dict:
    _app, module = _dr_app()
    return {
        "max_input_chars": module.MAX_BODY,
        "concurrency": slots(module, "_SLOTS", "_DELIVERIES"),
        "timeout_s": first(module, "TIMEOUT_S"),
        "other": f"content {module.MAX_CONTENT} chars, {module.MAX_SOURCES} sources of {module.MAX_SOURCE_BYTES} bytes; secret checked before the body is read",
    }


register(
    Component(
        "dr_delivery",
        "Deep Research delivery route",
        "route",
        "image/site-packages/dr_delivery.py",
        "event_loop",
        True,
        [
            Scenario("realistic: 60 kB report, 25 sources", _dr(lambda: _dr_payload(60 * KB, 75 * KB, 25))),
            Scenario(
                "worst at the cap: 1.9 MB report + 1.9 MB sources",
                _dr(lambda: _dr_payload(1_800_000, 1_800_000, 100)),
                "worst",
                "ok",
                rounds=3,
            ),
            Scenario(
                "over the cap: 5 MB body",
                _dr(lambda: _dr_payload(2_000_000, 3_000_000, 100)),
                "worst",
                "error",
                rounds=2,
            ),
            Scenario(
                "over the cap: 8 MB streamed without Content-Length",
                _dr(lambda: _dr_payload(2_000_000, 6_000_000, 100), chunked=True),
                "worst",
                "error",
                rounds=2,
            ),
            Scenario(
                "wrong secret: 200 requests",
                _dr(lambda: _dr_payload(1000), secret="x" * 40, repeat=200),
                "worst",
                "error",
                rounds=2,
            ),
        ],
        _dr_limits,
        _dr_pathological,
        entry="POST /api/v1/dcc/deep-research/deliver (Starlette route inserted at position 0 of open_webui.main.app)",
        notes="Authenticated by a shared secret, body read only after that. JSON parsing of up to 4 MB runs on the event loop.",
    )
)


def _entra(groups: int, pages: int, latency_ms: int, user_groups: int = 5):
    def setup() -> Call:
        os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
        module = env.import_module("entra_group_sync")
        _proc, port = _fake_server("graph", groups, pages, latency_ms, user_groups)
        client = module.EntraGroupSyncClient(graph_base_url=f"http://127.0.0.1:{port}", cache_ttl_seconds=300)

        async def call():
            names = await client.resolve_user_assigned_groups("token", "app-id")
            return ("ok" if names else "error"), f"{len(names)} groups"

        return call

    return setup


def _entra_limits() -> dict:
    module = env.import_module("entra_group_sync")
    import inspect

    source = inspect.getsource(module.EntraGroupSyncClient)
    return {
        "max_input_chars": None,
        "concurrency": first(module, "MAX_PARALLEL_CHECKS"),
        "timeout_s": first(module, "REQUEST_TIMEOUT_S", "LOGIN_TIMEOUT_S"),
        "other": "10 pages of assignments, 20 ids per membership call"
        + ("" if "ClientTimeout" in source else "; aiohttp default timeout (300 s total)"),
    }


register(
    Component(
        "entra_sync",
        "Entra transitive group sync",
        "lib",
        "image/site-packages/entra_group_sync.py",
        "event_loop",
        False,
        [
            Scenario("realistic: 40 assigned groups, 30 ms Graph latency", _entra(40, 1, 30), rounds=3),
            Scenario(
                "worst: 9,990 assigned groups (10 pages), 30 ms latency",
                _entra(9990, 10, 30),
                "worst",
                "ok",
                rounds=2,
                timeout_s=300,
            ),
        ],
        _entra_limits,
        None,
        entry="OAuthManager.get_client(...).authorize_access_token wrapper, once per Microsoft login",
        notes="Network-bound; Graph responses are small. The cost to watch is login latency and requests per login.",
    )
)


def _hooks_find_spec(count: int):
    def setup() -> Call:
        hooks = env.import_module("post_import_hooks")
        hooks.when_imported("never.imported.module", lambda _m: None)

        async def call():
            finder = hooks._finder
            started = time.perf_counter()
            for _ in range(count):
                finder.find_spec("os.path", None)
            per_import_us = (time.perf_counter() - started) / count * 1e6
            return "ok", f"{per_import_us:.2f} us per import statement"

        return call

    return setup


def _sitecustomize_startup():
    def setup() -> Call:
        site_dir = str(env.ROOT / "image" / "site-packages")

        async def call():
            code = f"import sys; sys.path.insert(0, {site_dir!r}); import sitecustomize"
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                code,
                env={
                    **os.environ,
                    "DCC_ENABLE_ENTRA_TRANSITIVE_GROUP_SYNC": "True",
                    "DCC_DEEP_RESEARCH_DELIVERY_SECRET": "s" * 40,
                    "PYTHONPATH": site_dir,
                },
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            await proc.wait()
            return ("ok" if proc.returncode == 0 else "error"), f"exit {proc.returncode}"

        return call

    return setup


register(
    Component(
        "post_import_hooks",
        "post_import hooks + sitecustomize",
        "lib",
        "image/site-packages/post_import_hooks.py",
        "event_loop",
        False,
        [
            Scenario(
                "per-import overhead of the finder (100,000 find_spec calls)",
                _hooks_find_spec(100_000),
                rounds=3,
                concurrency=(1,),
            ),
            Scenario(
                "interpreter start with sitecustomize (all hooks registered)",
                _sitecustomize_startup(),
                rounds=3,
                concurrency=(1, 4),
            ),
        ],
        lambda: {
            "max_input_chars": None,
            "concurrency": None,
            "timeout_s": None,
            "other": "no input; one finder on sys.meta_path",
        },
        None,
        entry="sitecustomize.py at interpreter start; a meta-path finder for the names registered",
        notes="Runs in every Python process of the image, not only the server.",
    )
)


# ---------------------------------------------------------------------------
# Not measured at runtime
# ---------------------------------------------------------------------------

STATIC = [
    (
        "pyodide_bundle",
        "Pyodide wheels and prompt",
        "patch",
        "image/build/pyodide/bundle-pyodide-packages.py",
        "Build-time script; the wheels run in the user's browser (Pyodide), not in the pod. Cost: image size and static asset downloads.",
    ),
    (
        "seeder_job",
        "Seeder PostSync job",
        "lib",
        "seeder/kdkp_seeder/seeding.py",
        "Runs as a separate Kubernetes Job (its own pod and limits), once per sync; it talks to the Open WebUI API like a client.",
    ),
    (
        "tool_server_opencaselaw",
        "OpenCaseLaw tool server",
        "tool",
        "seeder/content/tool-servers/opencaselaw.json",
        "An external tool server registered by URL; Open WebUI only forwards calls to it, so it uses no code or memory in the pod.",
    ),
]
for _id, _name, _kind, _file, _note in STATIC:
    register(Component(_id, _name, _kind, _file, "external", False, [], notes=_note, entry="not measured"))
