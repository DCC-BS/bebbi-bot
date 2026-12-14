"""Detect markdown tables that a text splitter cut apart."""


def _is_row(line: str) -> bool:
    return line.strip().startswith("|")


def _is_separator(line: str) -> bool:
    return _is_row(line) and set(line.strip()) <= set("|-: ")


def _rows(text: str) -> list[str]:
    return [ln.strip() for ln in text.replace("\f", "\n").split("\n") if _is_row(ln)]


def logical_tables(text: str) -> list[list[str]]:
    """Tables of a source document as lists of rows.

    A page break or blank line inside a run of rows does not end the table; prose does, and so
    does a new header (a row followed by a separator row).
    """
    tables: list[list[str]] = []
    current: list[str] | None = None
    lines = [ln.strip() for ln in text.replace("\f", "\n").split("\n") if ln.strip()]
    for i, line in enumerate(lines):
        if not _is_row(line):
            current = None
            continue
        starts_table = i + 1 < len(lines) and _is_separator(lines[i + 1]) and not _is_separator(line)
        if current is None or starts_table:
            current = []
            tables.append(current)
        current.append(line)
    return tables


def _contains_run(rows: list[str], table: list[str]) -> bool:
    return "\n".join(table).join("\n\n") in "\n".join(rows).join("\n\n")


def split_tables(source: str, chunks: list[str]) -> tuple[int, int]:
    """(tables in source, tables that no single chunk holds completely)."""
    chunk_rows = [_rows(c) for c in chunks]
    tables = logical_tables(source)
    split = sum(1 for t in tables if not any(_contains_run(r, t) for r in chunk_rows))
    return len(tables), split


def headerless_table_chunks(chunks: list[str]) -> int:
    """Chunks that open with table body rows, so the columns are unnamed."""
    count = 0
    for chunk in chunks:
        lines = [ln for ln in chunk.split("\n") if ln.strip()]
        if lines and _is_row(lines[0]) and not (len(lines) > 1 and _is_separator(lines[1])):
            count += 1
    return count
