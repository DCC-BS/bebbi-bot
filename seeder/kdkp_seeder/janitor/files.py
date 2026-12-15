"""Dangling files: uploads and generated files nothing references any more."""

import time
import urllib.error
import urllib.parse

from kdkp_seeder.janitor import config
from kdkp_seeder.janitor.audit import record_now
from kdkp_seeder.janitor.config import _dry
from kdkp_seeder.janitor.db import FILE_SKIP_TABLES, UUID_TOKENS, prune_referenced
from kdkp_seeder.owui_api import call


def find_dangling(conn, min_age_hours: float) -> list[tuple[str, int, str]]:
    """Return (id, created_at, user_id) of unreferenced files older than `min_age_hours`, oldest first.

    Not the file name: it is personal data and the rows end up in the pod log.
    """
    cutoff = int(time.time() - min_age_hours * 3600)
    with conn.cursor() as cur:
        cur.execute(
            "CREATE TEMP TABLE candidate_file ON COMMIT DROP AS"
            " SELECT id, created_at, user_id FROM file WHERE created_at < %s",
            (cutoff,),
        )
        cur.execute("ALTER TABLE candidate_file ADD PRIMARY KEY (id)")
        prune_referenced(cur, "candidate_file", "id", UUID_TOKENS, FILE_SKIP_TABLES, label="files")
        cur.execute("SELECT id, created_at, user_id FROM candidate_file ORDER BY created_at")
        rows = cur.fetchall()
    conn.commit()
    return rows


def delete_file_api(conn, fid: str, owner: str, step: str, reason: str, *, partial_suffix: str) -> int:
    """Delete one file via DELETE /api/v1/files/{fid}, handling 404 and storage-only 400s cleanly."""
    try:
        call("DELETE", f"/api/v1/files/{urllib.parse.quote(fid, safe='')}").close()
        record_now(conn, step, "file", [(fid, owner)], reason)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return 0  # Deleted in the meantime.
        detail = e.read().decode(errors="replace")
        # Open WebUI commits the row delete first and only then removes the S3 object
        # and the embeddings; if one of those raises (e.g. a file uploaded under local
        # storage, whose path is no s3:// URL), it answers 400 with the row already
        # gone. Whatever is left is an orphan the vector and S3 steps remove.
        if not _file_exists(conn, fid):
            record_now(conn, step, "file", [(fid, owner)], reason + partial_suffix)
            if step == "files":
                print(
                    f"file {fid}: record deleted, Open WebUI could not remove its storage ({e.code} {detail});"
                    " left to the vector and S3 steps",
                    flush=True,
                )
            return 0
        prefix = f"ERROR file {fid}" if step == "files" else f"ERROR deleted users: file {fid}"
        print(f"{prefix}: {e.code} {detail}", flush=True)
        return 1
    return 0


def clean_files(conn) -> int:
    """Delete dangling files through the API (row, S3 object, vector collection). Returns 1 on errors."""
    dangling = find_dangling(conn, config.MIN_AGE_HOURS)
    print(f"files: {len(dangling)} dangling (older than {config.MIN_AGE_HOURS:g}h)", flush=True)
    if len(dangling) > config.MAX_DELETE:
        print(f"files: deleting the oldest {config.MAX_DELETE} this run (MAX_DELETE)", flush=True)
    rc = 0
    for fid, created_at, owner in dangling[: config.MAX_DELETE]:
        created = time.strftime("%Y-%m-%d", time.gmtime(created_at))
        print(f"file {fid} created {created} owner {owner}{_dry()}", flush=True)
        if config.DRY_RUN:
            continue
        rc |= delete_file_api(
            conn, fid, owner, "files", f"dangling, created {created}", partial_suffix="; storage left"
        )
    return rc


def _file_exists(conn, fid: str) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT EXISTS (SELECT 1 FROM file WHERE id = %s)", (fid,))
        row = cur.fetchone()
    conn.commit()
    return bool(row and row[0])
