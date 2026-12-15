"""Orphaned S3 objects: uploads whose file row is gone."""

import re
import time

from kdkp_seeder.janitor import config
from kdkp_seeder.janitor.audit import record_now
from kdkp_seeder.janitor.config import _dry
from kdkp_seeder.janitor.db import UUID_RE, _ids


def s3_key_prefix(prefix: str) -> str:
    """Key prefix Open WebUI writes under: os.path.join(S3_KEY_PREFIX, name) (storage/provider.py)."""
    return prefix.rstrip("/") + "/" if prefix else ""


def _upload_key(key_prefix: str) -> re.Pattern:
    """Matches the start of an Open WebUI upload key, <prefix><file id>_; group 1 is the file id."""
    return re.compile(re.escape(key_prefix) + "(" + UUID_RE + ")_", re.IGNORECASE)


def s3_orphans(objects, file_ids: set[str], key_prefix: str, cutoff: float) -> list[str]:
    """Keys of Open WebUI uploads (<prefix><file id>_<name>) without a file row, older than `cutoff`. Pure.

    Anything not named like an Open WebUI upload is never returned, so other data in
    the bucket is safe.
    """
    pattern = _upload_key(key_prefix)
    orphans = []
    for key, last_modified in objects:
        m = pattern.match(key)
        if m and m.group(1).lower() not in file_ids and last_modified < cutoff:
            orphans.append(key)
    return orphans


def _file_id(key: str, key_prefix: str) -> str:
    """The file id in an upload key <prefix><file id>_<name> (keys s3_orphans returned). Pure."""
    return key[len(key_prefix) :].split("_", 1)[0].lower()


def _without_name(key: str | None, key_prefix: str) -> str:
    """An upload key for the log, cut after <prefix><file id>_: the rest is the uploaded file's name. Pure."""
    m = _upload_key(key_prefix).match(key or "")
    return m.group(0) if m else "(no upload key)"


def clean_s3(conn) -> int:
    """Delete uploads in S3 whose file row is gone. Returns 1 on errors."""
    s3_cfg = config.s3_settings()
    bucket = s3_cfg["bucket"] or ""
    if s3_cfg["provider"] != "s3" or not bucket:
        print("s3: not configured, skipping", flush=True)
        return 0
    import boto3
    from botocore.config import Config

    client = boto3.client(
        "s3",
        endpoint_url=s3_cfg["endpoint_url"],
        region_name=s3_cfg["region_name"],
        aws_access_key_id=s3_cfg["access_key_id"],
        aws_secret_access_key=s3_cfg["secret_access_key"],
        config=Config(s3={"addressing_style": s3_cfg["addressing_style"]}),
    )
    key_prefix = s3_key_prefix(s3_cfg["key_prefix"] or "")
    # Listed before reading the file ids: an upload that lands in between has a row
    # by then, and anything younger than MIN_AGE_HOURS is skipped anyway.
    objects = [
        (o["Key"], o["LastModified"].timestamp())
        for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=key_prefix)
        for o in page.get("Contents", [])
    ]
    with conn.cursor() as cur:
        file_ids = _ids(cur, "SELECT id FROM file")
    conn.commit()
    orphans = s3_orphans(objects, file_ids, key_prefix, time.time() - config.MIN_AGE_HOURS * 3600)
    print(f"s3: {len(orphans)} orphaned object(s) of {len(objects)} in {bucket}", flush=True)
    for key in orphans[: config.MAX_DELETE]:
        print(f"s3: {_without_name(key, key_prefix)}{_dry()}", flush=True)
    if config.DRY_RUN or not orphans:
        return 0
    rc = 0
    batch = orphans[: config.MAX_DELETE]
    for i in range(0, len(batch), 1000):
        keys = batch[i : i + 1000]
        result = client.delete_objects(Bucket=bucket, Delete={"Objects": [{"Key": k} for k in keys], "Quiet": True})
        failed = set()
        for err in result.get("Errors", []):
            print(
                f"ERROR s3 {_without_name(err.get('Key'), key_prefix)}: {err.get('Code')} {err.get('Message')}",
                flush=True,
            )
            failed.add(err.get("Key"))
            rc = 1
        # The file id only: the rest of the key is the uploaded file's name.
        done = [(_file_id(k, key_prefix), None) for k in keys if k not in failed]
        record_now(conn, "s3", "s3_object", done, f"upload without a file row, bucket {bucket}")
    return rc
