"""Reindex the knowledge bases from the original files: extraction (Docling), chunking, embedding, knowledge chunks.

Run by hand as a Kubernetes Job from the seeder image (ArgoCD: the suspended CronJob openweb-ui-reindex, action
"Create Job"). See seeder/README.md ("Reindex").

Open WebUI's own reindex (POST /api/v1/knowledge/reindex, the admin button) only re-chunks and re-embeds the text it
stored at upload: it runs no loader, so Docling's improvements (fixed page numbers since 0.12.3) never arrive, and the
stored text is the pages joined into one string, so every chunk loses its page (the citation opens the PDF at page 1).
It also deletes each knowledge base's whole collection first, so the knowledge base finds little until it is done,
and it runs in one HTTP request whose only progress is the log of one pod.

This job does, per file in a knowledge base (each file once, also when it is in several):

1. Its own collection file-<id> is emptied (pgvector, SQL), then POST /api/v1/retrieval/process/file {"file_id"}:
   the file goes through the configured loader again (Docling for PDF and Office files), is chunked with the current
   settings and embedded into file-<id>. Emptying comes first because process/file writes nothing when file-<id>
   exists ("overwrite is False and add is False"), and the next step would then copy the old chunks. If extraction
   fails, the knowledge bases keep their old chunks (step 2 does not run).
2. POST /api/v1/knowledge/<id>/file/update {"file_id"} for each knowledge base the file is in: its chunks there are
   replaced by the new ones. The rest of the knowledge base keeps working meanwhile.

Settings (environment):
  DRY_RUN=true                 list what would be reindexed, change nothing (the default)
  KNOWLEDGE_IDS=a,b            only these knowledge bases (default: all)
  FILE_EXTENSIONS=pdf,docx     only files with these extensions (default: all)
  SKIP_UPDATED_SINCE=<date>    resume: skip files processed successfully at or after this moment (ISO date/time or
                               epoch seconds). Set it to the start of the interrupted run and trigger again.
  MAX_FILES=0                  stop after this many files (0: no limit), for a first trial
  PAUSE_SECONDS=0              wait between files, to leave Docling and the embedding service to the users
  PROCESS_TIMEOUT=3600         seconds one file may take (Docling of a long PDF)
Needs OWUI_API_KEY (admin) and DATABASE_URL (to list the files and count the chunks).
"""

import json
import os
import time
import urllib.error
from datetime import UTC, datetime
from typing import Any

from kdkp_seeder.owui_api import KEY, request_json, wait_health
from kdkp_seeder.pg import pg_conninfo

DATABASE_URL = os.environ.get("DATABASE_URL", "")
DRY_RUN = os.environ.get("DRY_RUN", "true").strip().lower() not in ("false", "0", "no")


def env_list(name: str) -> list[str]:
    return [v.strip() for v in os.environ.get(name, "").split(",") if v.strip()]


def parse_since(value: str) -> int | None:
    """Epoch seconds from '1792600000', '2026-10-25' or '2026-10-25T18:00:00+02:00'; None when empty."""
    value = (value or "").strip()
    if not value:
        return None
    if value.isdigit():
        return int(value)
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return int(moment.timestamp())


def api(method: str, path: str, body: dict | None = None, timeout: float = 60) -> Any:
    """JSON request with its own timeout (a Docling conversion takes minutes; never retried automatically)."""
    return request_json(method, path, body, timeout=timeout, idempotent=False)


def error_text(e: Exception) -> str:
    if isinstance(e, urllib.error.HTTPError):
        try:
            detail = json.loads(e.read() or b"{}").get("detail")
        except ValueError:
            detail = None
        return f"HTTP {e.code}: {detail or e.reason}"
    return f"{type(e).__name__}: {e}"


def extension(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def select_files(
    rows: list[tuple], knowledge_ids: list[str], extensions: list[str], since: int | None
) -> tuple[list[dict], dict]:
    """Group (knowledge_id, knowledge_name, file_id, filename, updated_at, status) rows into one job per file.

    Pure, so the tests cover it. Returns (jobs in a stable order, counts of what was skipped and why)."""
    files: dict[str, dict] = {}
    skipped = {"other_knowledge": 0, "extension": 0, "done": 0}
    wanted_ext = {e.lower().lstrip(".") for e in extensions}
    for kid, kname, fid, filename, updated_at, status in rows:
        if knowledge_ids and kid not in knowledge_ids:
            skipped["other_knowledge"] += 1
            continue
        if wanted_ext and extension(filename or "") not in wanted_ext:
            skipped["extension"] += 1
            continue
        job = files.setdefault(
            fid,
            {
                "file_id": fid,
                "filename": filename or fid,
                "updated_at": updated_at or 0,
                "status": status,
                "knowledge": [],
            },
        )
        job["knowledge"].append({"id": kid, "name": kname})
    jobs = []
    for job in files.values():
        if since is not None and job["updated_at"] >= since and job["status"] == "completed":
            skipped["done"] += 1
            continue
        jobs.append(job)
    jobs.sort(key=lambda j: (j["knowledge"][0]["name"] or "", j["filename"], j["file_id"]))
    return jobs, skipped


def list_rows(conn) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT k.id, k.name, f.id, f.filename, f.updated_at, f.data::jsonb ->> 'status'
            FROM knowledge_file kf
            JOIN knowledge k ON k.id = kf.knowledge_id
            JOIN file f ON f.id = kf.file_id
            ORDER BY k.name, f.filename, f.id
            """
        )
        return cur.fetchall()


def chunk_stats(conn, collection: str, file_id: str) -> tuple[int, int]:
    """(chunks, chunks with a page number) of one file in one collection."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*), count(vmetadata ->> 'page') FROM document_chunk"
            " WHERE collection_name = %s AND vmetadata ->> 'file_id' = %s",
            (collection, file_id),
        )
        row = cur.fetchone()
    conn.rollback()  # read only; keep no transaction open while a file takes minutes
    return (row[0], row[1]) if row else (0, 0)


def clear_file_collection(conn, file_id: str) -> int:
    with conn.cursor() as cur:
        cur.execute("DELETE FROM document_chunk WHERE collection_name = %s", (f"file-{file_id}",))
        deleted = cur.rowcount
    conn.commit()
    return deleted


def reindex_file(conn, job: dict, timeout: float) -> list[str]:
    """Steps 1 and 2 for one file. Returns the errors (empty: done)."""
    fid = job["file_id"]
    try:
        clear_file_collection(conn, fid)
    except Exception as e:
        conn.rollback()
        return [f"clearing file-{fid}: {error_text(e)}"]
    try:
        api("POST", "/api/v1/retrieval/process/file", {"file_id": fid}, timeout=timeout)
    except Exception as e:
        return [
            f"extraction: {error_text(e)} (knowledge bases keep their old chunks; "
            f"file-{fid} stays empty until a reindex succeeds)"
        ]
    errors = []
    for kb in job["knowledge"]:
        before = chunk_stats(conn, kb["id"], fid)
        try:
            api("POST", f"/api/v1/knowledge/{kb['id']}/file/update", {"file_id": fid}, timeout=timeout)
        except Exception as e:
            errors.append(f"knowledge {kb['name']}: {error_text(e)}")
            continue
        after = chunk_stats(conn, kb["id"], fid)
        print(
            f"    {kb['name']}: chunks {before[0]} -> {after[0]}, with page {before[1]} -> {after[1]}",
            flush=True,
        )
    return errors


def eta(started: float, done: int, total: int) -> str:
    if not done:
        return ""
    seconds = (time.monotonic() - started) / done * (total - done)
    return f", ETA {int(seconds // 3600)}h{int(seconds % 3600 // 60):02d}m"


def main() -> int:
    if not KEY:
        print("ERROR OWUI_API_KEY is empty (set secrets.openwebuiAdminApiKey)", flush=True)
        return 1
    if not DATABASE_URL:
        print("ERROR DATABASE_URL is not set", flush=True)
        return 1
    if not wait_health():
        print("ERROR open-webui not healthy within timeout", flush=True)
        return 1
    import psycopg

    since = parse_since(os.environ.get("SKIP_UPDATED_SINCE", ""))
    max_files = int(os.environ.get("MAX_FILES", "0") or 0)
    pause = float(os.environ.get("PAUSE_SECONDS", "0") or 0)
    timeout = float(os.environ.get("PROCESS_TIMEOUT", "3600") or 3600)
    with psycopg.connect(pg_conninfo(DATABASE_URL)) as conn:
        jobs, skipped = select_files(list_rows(conn), env_list("KNOWLEDGE_IDS"), env_list("FILE_EXTENSIONS"), since)
        conn.rollback()
        if max_files:
            jobs = jobs[:max_files]
        knowledge = {kb["id"] for job in jobs for kb in job["knowledge"]}
        print(
            f"reindex start{' (dry run, nothing is changed)' if DRY_RUN else ''}: {len(jobs)} files in"
            f" {len(knowledge)} knowledge bases; skipped: {skipped}",
            flush=True,
        )
        if DRY_RUN:
            for job in jobs:
                names = ", ".join(kb["name"] for kb in job["knowledge"])
                print(f"  would reindex {job['filename']} ({job['file_id']}) in {names}", flush=True)
            return 0

        started = time.monotonic()
        failed = []
        for i, job in enumerate(jobs, 1):
            t = time.monotonic()
            print(f"[{i}/{len(jobs)}{eta(started, i - 1, len(jobs))}] {job['filename']} ({job['file_id']})", flush=True)
            errors = reindex_file(conn, job, timeout)
            if errors:
                failed.append((job, errors))
                for err in errors:
                    print(f"  ERROR {err}", flush=True)
            else:
                print(f"  done in {time.monotonic() - t:.0f}s", flush=True)
            if pause and i < len(jobs):
                time.sleep(pause)

    print(
        f"reindex finished in {time.monotonic() - started:.0f}s: {len(jobs) - len(failed)} files done,"
        f" {len(failed)} failed",
        flush=True,
    )
    for job, errors in failed:
        print(f"  FAILED {job['filename']} ({job['file_id']}): {'; '.join(errors)}", flush=True)
    return 1 if failed else 0
