"""Orphaned embeddings in pgvector."""

import time
from collections import Counter

from kdkp_seeder.janitor import config
from kdkp_seeder.janitor.audit import record
from kdkp_seeder.janitor.config import _dry
from kdkp_seeder.janitor.db import (
    COLLECTION_SKIP_TABLES,
    KNOWLEDGE_BASES_COLLECTION,
    NAME_TOKENS,
    VECTOR_TABLE,
    _ids,
    _table_exists,
    column,
    gone,
    prune_referenced,
)


def classify_collections(names, file_ids: set[str], user_ids: set[str]) -> tuple[set[str], set[str]]:
    """Split collection names into (orphaned, needs a reference scan). Pure.

    - file-<id>: orphaned once the file row is gone.
    - user-memory-<id>: orphaned once the user is gone.
    - knowledge-bases: shared by all knowledge bases; handled row by row.
    - anything else (knowledge ids, sha256 of URL/text uploads, web-search-...):
      orphaned unless the name still appears somewhere in the database.
    """
    orphaned, scan = set(), set()
    for name in names:
        if name == KNOWLEDGE_BASES_COLLECTION:
            continue
        if name.startswith("file-"):
            if name[len("file-") :] not in file_ids:
                orphaned.add(name)
        elif name.startswith("user-memory-"):
            if name[len("user-memory-") :] not in user_ids:
                orphaned.add(name)
        else:
            scan.add(name)
    return orphaned, scan


def orphaned_collections(conn) -> set[str]:
    """Collections in pgvector that nothing owns or references any more."""
    with conn.cursor() as cur:
        names = _ids(cur, "SELECT DISTINCT collection_name FROM document_chunk")
        file_ids = _ids(cur, "SELECT id FROM file")
        user_ids = _ids(cur, 'SELECT id FROM "user"')
        orphaned, scan = classify_collections(names, file_ids, user_ids)
        if scan:
            cur.execute("CREATE TEMP TABLE candidate_collection (name text PRIMARY KEY) ON COMMIT DROP")
            cur.executemany("INSERT INTO candidate_collection VALUES (%s)", [(n,) for n in scan])
            prune_referenced(cur, "candidate_collection", "name", NAME_TOKENS, COLLECTION_SKIP_TABLES, label="vectors")
            orphaned |= _ids(cur, "SELECT name FROM candidate_collection")
    conn.commit()
    return orphaned


def clean_vectors(conn) -> int:
    """Delete embeddings nothing owns any more. Returns 0.

    Collections that are orphaned only because nothing references them (web search
    results, URL uploads) are checked twice, VECTOR_RECHECK_SECONDS apart, so a
    search that is running right now keeps its results.
    """
    from psycopg import sql

    with conn.cursor() as cur:
        if not _table_exists(cur, VECTOR_TABLE):
            conn.commit()  # no transaction left open while later steps talk to S3 (IDLE_IN_TRANSACTION_TIMEOUT)
            print(f"vectors: no {VECTOR_TABLE} table, nothing to do", flush=True)
            return 0
        cur.execute(
            "SELECT data_type FROM information_schema.columns"
            " WHERE table_schema = current_schema() AND table_name = %s AND column_name = 'vmetadata'",
            (VECTOR_TABLE,),
        )
        row = cur.fetchone()
        jsonb_metadata = bool(row and row[0] == "jsonb")  # bytea with PGVECTOR_PGCRYPTO

    first = orphaned_collections(conn)
    if first and config.VECTOR_RECHECK_SECONDS:
        time.sleep(config.VECTOR_RECHECK_SECONDS)
    orphaned = first & orphaned_collections(conn) if first else set()

    if len(orphaned) > config.MAX_DELETE:
        print(f"vectors: deleting {config.MAX_DELETE} of {len(orphaned)} collections this run (MAX_DELETE)", flush=True)
        orphaned = set(sorted(orphaned)[: config.MAX_DELETE])
    with conn.cursor() as cur:
        audit = []
        cur.execute(
            "SELECT collection_name, count(*) FROM document_chunk WHERE collection_name = ANY(%s) GROUP BY 1",
            (sorted(orphaned),),
        )
        chunks = dict(cur.fetchall())
        for name in sorted(orphaned):
            print(f"vectors: collection {name} ({chunks.get(name, 0)} chunks) orphaned{_dry()}", flush=True)
            audit.append((name, collection_owner(name), f"orphaned collection, {chunks.get(name, 0)} chunk(s)"))
        if orphaned and not config.DRY_RUN:
            cur.execute("DELETE FROM document_chunk WHERE collection_name = ANY(%s)", (sorted(orphaned),))
            record(cur, "vectors", "collection", audit, "")

        # Rows rather than collections: one embedding per knowledge base in the shared
        # knowledge-bases collection, and chunks of deleted files inside a knowledge
        # base's collection (each chunk carries its file_id).
        # Each with the unit MAX_DELETE counts (one entry per knowledge base, all chunks of one file).
        stale = [
            (
                "knowledge-bases entries of deleted knowledge bases",
                sql.SQL("collection_name = {} AND {}").format(
                    sql.Literal(KNOWLEDGE_BASES_COLLECTION), gone(column(VECTOR_TABLE, "id"), "knowledge")
                ),
                sql.SQL("id"),
            )
        ]
        if jsonb_metadata:
            stale.append((
                "chunks of deleted files",
                # A missing or JSON null file_id names no file (gone() never counts NULL).
                gone(sql.SQL("document_chunk.vmetadata->>'file_id'"), "file"),
                sql.SQL("vmetadata->>'file_id'"),
            ))
        for label, where, unit in stale:
            cur.execute(sql.SQL("SELECT count(*), count(DISTINCT {}) FROM document_chunk WHERE {}").format(unit, where))
            row = cur.fetchone()
            count, units = (row[0], row[1]) if row else (0, 0)
            capped = (
                f" (deleting {config.MAX_DELETE} of {units} this run, MAX_DELETE)" if units > config.MAX_DELETE else ""
            )
            print(f"vectors: {count} {label}{_dry() if count else ''}{capped}", flush=True)
            if count and not config.DRY_RUN:
                cur.execute(
                    sql.SQL(
                        "DELETE FROM document_chunk WHERE {where} AND {unit} IN "
                        "(SELECT DISTINCT {unit} FROM document_chunk WHERE {where} LIMIT {n})"
                        " RETURNING collection_name, {unit}"
                    ).format(where=where, unit=unit, n=sql.Literal(config.MAX_DELETE))
                )
                record(cur, "vectors", "chunks", chunk_audit_rows(cur.fetchall(), label), "")
    conn.commit()
    return 0


def collection_owner(name: str) -> str | None:
    """The user a collection belongs to, where its name says so (user-memory-<user id>). Pure."""
    return name[len("user-memory-") :] if name.startswith("user-memory-") else None


def chunk_audit_rows(deleted, label: str) -> list[tuple[str, None, str]]:
    """One audit row per (collection, unit) of the deleted (collection_name, unit) rows, with the count. Pure."""
    counts = Counter((collection, unit) for collection, unit in deleted)
    return [
        (f"{collection}/{unit}", None, f"{label}: {n} chunk(s)") for (collection, unit), n in sorted(counts.items())
    ]
