"""Chunked Postgres text/JSON reference scanning for the janitor."""

import contextlib
import time
from dataclasses import dataclass
from typing import LiteralString, cast

# A file or collection counts as referenced if its id appears anywhere in the
# database outside the tables listed in the respective skip set.
UUID_RE = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


@dataclass(frozen=True)
class Tokens:
    """What a reference scan (prune_referenced) takes for a token: each non-overlapping match of `pattern` (a regex
    without groups) of at least `min_length` characters, lowercased if `lower` (matched case-insensitively). With
    `head`, a token is the first `head` characters of a key and is compared with that much of each candidate."""

    pattern: str
    lower: bool
    min_length: int = 0
    head: int | None = None


UUID_TOKENS = Tokens(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}(?=[0-9a-f]{8})", lower=True, head=28)
NAME_TOKENS = Tokens(r"[0-9A-Za-z_-]+", lower=False, min_length=32)

VECTOR_TABLE = "document_chunk"
BOOKKEEPING_TABLES = frozenset({"alembic_version", "migratehistory"})
FILE_SKIP_TABLES = BOOKKEEPING_TABLES | {"file", VECTOR_TABLE}
COLLECTION_SKIP_TABLES = BOOKKEEPING_TABLES | {VECTOR_TABLE}
OWN_TABLE_PREFIX = "bebbi_bot_"
TEXT_TYPES = ("text", "character varying", "json", "jsonb")
CONTENT_COLUMNS = frozenset({("file", "data")})

CHUNK_BYTES = 16_000_000
CHUNK_OVERLAP = 256  # longer than any uuid or collection name
KNOWLEDGE_BASES_COLLECTION = "knowledge-bases"


def column(table: str, name: str):
    """SQL for `table`.`name`."""
    from psycopg import sql

    return sql.SQL("{}.{}").format(sql.Identifier(table), sql.Identifier(name))


def _text_columns(cur, skip: frozenset[str]) -> list[tuple[str, str]]:
    """(table, column) of every text and JSON column outside `skip`, our own bebbi_bot_ tables and CONTENT_COLUMNS."""
    cur.execute(
        "SELECT table_name, column_name FROM information_schema.columns"
        " WHERE table_schema = current_schema() AND data_type = ANY(%s) AND NOT (table_name = ANY(%s))"
        " ORDER BY table_name, column_name",
        (list(TEXT_TYPES), list(skip)),
    )
    return [(t, c) for t, c in cur.fetchall() if not t.startswith(OWN_TABLE_PREFIX) and (t, c) not in CONTENT_COLUMNS]


def _boundary(b: str, x: str, step: int) -> str:
    """SQL: the first of the byte offsets x, x + step, x + 2 step and x + 3 step (0-based) of the UTF-8 bytes `b` that
    starts a character or is past the end."""
    whens = " ".join(
        f"WHEN {x} + {i * step} >= octet_length({b}) OR get_byte({b}, {x} + {i * step}) & 192 <> 128 THEN {x} + {i * step}"
        for i in range(3)
    )
    return f"(CASE {whens} ELSE {x} + {3 * step} END)"


def text_pieces(expr: str, overlap: int) -> str:
    """SQL (a FROM item, alias g(pos, piece)): the text expression `expr` in pieces, ordered by pos."""
    size = CHUNK_BYTES + max(overlap, CHUNK_OVERLAP) + 3
    b = "piece_src.b"
    lo = _boundary(b, "q.x", 1)
    hi = _boundary(b, f"least(q.x + {size}, octet_length({b}))", -1)
    return (
        f"(SELECT q.x, CASE WHEN {b} IS NULL THEN piece_src.v"  # noqa: S608 - our constants and ints
        f" ELSE convert_from(substring({b}, {lo} + 1, {hi} - {lo}), 'UTF8') END"
        f" FROM (SELECT CASE WHEN octet_length(piece_val.v) <= {CHUNK_BYTES} THEN piece_val.v END AS v,"
        f" CASE WHEN octet_length(piece_val.v) > {CHUNK_BYTES} THEN convert_to(piece_val.v, 'UTF8') END AS b"
        f" FROM (SELECT {expr} AS v OFFSET 0) piece_val OFFSET 0) piece_src"
        f" CROSS JOIN LATERAL generate_series(0, coalesce(octet_length({b}) - 1, 0), {CHUNK_BYTES}) AS q(x))"
        " AS g(pos, piece)"
    )


def pieces(table: str, col: str, where=None, *, overlap: int):
    """SQL for the rows (piece) of every value of `table`.`col` as text, in pieces overlapping by at least `overlap`."""
    from psycopg import sql

    return sql.SQL(
        "SELECT g.piece FROM (SELECT {col}::text AS v FROM {tbl} WHERE {col} IS NOT NULL AND ({where}) OFFSET 0) s"
        " CROSS JOIN LATERAL {pieces} OFFSET 0"
    ).format(
        pieces=sql.SQL(cast("LiteralString", text_pieces("s.v", overlap))),
        tbl=sql.Identifier(table),
        col=column(table, col),
        where=where if where is not None else sql.SQL("true"),
    )


class ScanTimer:
    """Times a scan column by column and logs the total and the slowest column."""

    def __init__(self, label: str, what: str = "reference scan"):
        self.label, self.what = label, what
        self.started = time.monotonic()
        self.columns = 0
        self.slowest = (0.0, "")

    @contextlib.contextmanager
    def column(self, table: str, col: str):
        started = time.monotonic()
        try:
            yield
        except BaseException:
            print(
                f"{self.label}: {self.what} stopped in column {table}.{col} after {time.monotonic() - started:.0f}s"
                f" ({self.columns} column(s) done)",
                flush=True,
            )
            raise
        took = time.monotonic() - started
        self.columns += 1
        if took >= self.slowest[0]:
            self.slowest = (took, f"{table}.{col}")

    def log(self) -> None:
        took, name = self.slowest
        slowest = f", slowest {name} {took:.0f}s" if name else ""
        print(
            f"{self.label}: {self.what} of {self.columns} column(s) took {time.monotonic() - self.started:.0f}s{slowest}",
            flush=True,
        )


def prune_referenced(cur, candidates: str, key: str, tokens: Tokens, skip: frozenset[str], label: str = "scan") -> None:
    """Remove from temp table `candidates` every row whose `key` appears as a token (`tokens`) in the database."""
    from psycopg import sql

    timer = ScanTimer(label)
    cand, keycol = sql.Identifier(candidates), sql.Identifier(key)
    stored = sql.SQL("lower({})" if tokens.lower else "{}").format(keycol)
    if tokens.head:
        stored = sql.SQL("left({}, {})").format(stored, sql.Literal(tokens.head))
    cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN scan_token text").format(cand))
    cur.execute(sql.SQL("UPDATE {} SET scan_token = {}").format(cand, stored))
    cur.execute(sql.SQL("ANALYZE {}").format(cand))
    cur.execute(sql.SQL("SELECT coalesce(max(octet_length({})), 0) FROM {}").format(keycol, cand))
    row = cur.fetchone()
    overlap = row[0] if row else 0
    token = sql.SQL("lower(x.t)" if tokens.lower else "x.t")
    flags = sql.Literal("gi" if tokens.lower else "g")
    for table, col in _text_columns(cur, skip):
        cur.execute(sql.SQL("SELECT EXISTS (SELECT 1 FROM {})").format(cand))
        row = cur.fetchone()
        if not row or not row[0]:
            break
        with timer.column(table, col):
            cur.execute(
                sql.SQL(
                    "DELETE FROM {cand} USING (SELECT {token} AS token FROM"
                    " (SELECT (regexp_matches(p.piece, %s, {flags}))[1] AS t FROM ({pieces}) p) x"
                    " WHERE length(x.t) >= %s OFFSET 0) found WHERE {cand}.scan_token = found.token"
                ).format(cand=cand, token=token, pieces=pieces(table, col, overlap=overlap), flags=flags),
                (f"({tokens.pattern})", tokens.min_length),
            )
    cur.execute(sql.SQL("ALTER TABLE {} DROP COLUMN scan_token").format(cand))
    timer.log()


def mentions(cur, ids: list[str], table: str, col: str, where=None) -> set[str]:
    """The ids of `ids` that occur anywhere (as a substring) in a value of `table`.`col`."""
    from psycopg import sql

    if not ids:
        return set()
    cur.execute(
        sql.SQL(
            "SELECT DISTINCT i.id FROM (SELECT p0.piece || '' AS piece FROM ({pieces}) p0 OFFSET 0) p"
            " CROSS JOIN LATERAL"
            " (SELECT id FROM unnest(%s::text[]) AS u(id) WHERE strpos(p.piece, u.id) > 0 OFFSET 0) i"
        ).format(pieces=pieces(table, col, where, overlap=max(len(i.encode()) for i in ids))),
        (ids,),
    )
    return {r[0] for r in cur.fetchall()}
