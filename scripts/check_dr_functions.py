"""Check that Open WebUI plugin files load on Open WebUI's Python and that everything they import exists.

    python3 scripts/check_dr_functions.py --compile-only <file>...    # syntax on Python 3.12 (ci.yml)
    docker exec -i -w /app/backend <owui container> python3 - <file>... < scripts/check_dr_functions.py

The second form runs inside a running Open WebUI container (image-e2e.yml, after seeding). For each file it compiles
the source, executes it as a module the way Open WebUI loads a function, instantiates its `Pipe`, `Action` or
`Filter`, then imports every module and name of every import statement in the file, including the lazy imports
inside functions (skipping `if TYPE_CHECKING:` blocks). The Deep Research pipe reaches into about ten Open WebUI
internals (`open_webui.models.*`, `open_webui.routers.files.upload_file_handler`, ...) only when a user runs it, so a
rename upstream would otherwise show up only in chat.

Standard library only: it runs inside the Open WebUI image.
"""

import argparse
import ast
import importlib
import sys
import types
from pathlib import Path

DEFAULT_PYTHON = (3, 12)  # Open WebUI 0.12.4+ image (Python 3.12, Debian 13)
CLASSES = ("Pipe", "Action", "Filter")


def _is_type_checking_guard(test: ast.expr) -> bool:
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    return isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"


class _RuntimeImportCollector(ast.NodeVisitor):
    """Collect absolute runtime imports, ignoring `if TYPE_CHECKING:` branches."""

    def __init__(self) -> None:
        self.imports: dict[str, list[str]] = {}

    def visit_If(self, node: ast.If) -> None:
        if _is_type_checking_guard(node.test):
            for stmt in node.orelse:
                self.visit(stmt)
            return
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.setdefault(alias.name, [])

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level == 0 and node.module:
            names = self.imports.setdefault(node.module, [])
            names.extend(alias.name for alias in node.names if alias.name != "*" and alias.name not in names)


def imports(tree: ast.AST) -> list[tuple[str, list[str]]]:
    """(module, names) for every absolute runtime import statement in the tree, nested ones included."""
    collector = _RuntimeImportCollector()
    collector.visit(tree)
    return list(collector.imports.items())


def _has_importable_name(mod: types.ModuleType, mod_name: str, name: str) -> bool:
    if hasattr(mod, name):
        return True
    try:
        importlib.import_module(f"{mod_name}.{name}")
    except Exception:
        return False
    return True


def check_file(path: Path, compile_only: bool) -> list[str]:
    source = path.read_text(encoding="utf-8")
    try:
        code = compile(source, str(path), "exec")
    except SyntaxError as exc:
        return [f"does not compile on Python {sys.version.split()[0]}: {exc}"]
    if compile_only:
        return []
    errors = []
    module = types.ModuleType(f"function_{path.stem}")
    module.__file__ = str(path)
    try:
        exec(code, module.__dict__)  # noqa: S102 (our own plugin file, as Open WebUI loads it)
        found = [name for name in CLASSES if isinstance(getattr(module, name, None), type)]
        if not found:
            errors.append(f"defines none of {', '.join(CLASSES)}")
        for name in found:
            getattr(module, name)()
    except Exception as exc:
        errors.append(f"does not load: {type(exc).__name__}: {exc}")
    for mod_name, names in imports(ast.parse(source)):
        try:
            mod = importlib.import_module(mod_name)
        except Exception as exc:
            errors.append(f"import {mod_name}: {type(exc).__name__}: {exc}")
            continue
        errors.extend(
            f"from {mod_name} import {name}: missing" for name in names if not _has_importable_name(mod, mod_name, name)
        )
    return errors


def _parse_python_version(raw: str) -> tuple[int, int]:
    parts = raw.split(".")
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        raise argparse.ArgumentTypeError(f"expected MAJOR.MINOR, got {raw!r}")
    return int(parts[0]), int(parts[1])


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--compile-only", action="store_true", help="only compile syntax without executing")
    parser.add_argument(
        "--python",
        type=_parse_python_version,
        default=DEFAULT_PYTHON,
        help="expected Python MAJOR.MINOR (default: %(default)s)",
    )
    parser.add_argument("files", nargs="*", type=Path)
    args = parser.parse_args(argv)
    if not args.files:
        print(__doc__)
        return 2
    if sys.version_info[:2] != args.python:
        print(f"Python {sys.version.split()[0]}, expected {args.python[0]}.{args.python[1]} like Open WebUI's image")
        return 1
    failed = 0
    for path in args.files:
        errors = check_file(path, args.compile_only)
        failed += bool(errors)
        status = "ok   " if not errors else "FAIL "
        print(f"{status} {path.name} ({'compiles' if args.compile_only else 'loads, all imports resolve'})")
        for error in errors:
            print(f"      {error}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
