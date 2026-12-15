"""Tests for kdkp_seeder/janitor/s3.py."""

import datetime
from unittest import mock

import pytest
from kdkp_seeder.janitor import config, s3

from tests.seeder.janitor.support import FILE_ID

SETTINGS = {
    "provider": "s3",
    "bucket": "uploads",
    "key_prefix": "owui",
    "addressing_style": "auto",
    "endpoint_url": None,
    "region_name": None,
    "access_key_id": None,
    "secret_access_key": None,
}


@pytest.mark.parametrize(("prefix", "expected"), [("", ""), ("owui", "owui/"), ("owui/", "owui/")])
def test_s3_key_prefix_matches_open_webui_os_path_join(prefix, expected):
    assert s3.s3_key_prefix(prefix) == expected


def test_s3_orphans_only_old_open_webui_uploads_without_a_file_row():
    old, new, cutoff = 100.0, 300.0, 200.0
    objects = [
        (f"{FILE_ID}_kept.pdf", old),  # file row exists
        ("11111111-1111-1111-1111-111111111111_orphan.pdf", old),
        ("22222222-2222-2222-2222-222222222222_young.pdf", new),  # upload still in flight
        ("backup/33333333-3333-3333-3333-333333333333_x.pdf", old),  # not an upload key
        ("readme.txt", old),
    ]

    assert s3.s3_orphans(objects, {FILE_ID}, "", cutoff) == ["11111111-1111-1111-1111-111111111111_orphan.pdf"]


def test_s3_orphans_respects_the_key_prefix():
    objects = [
        ("owui/11111111-1111-1111-1111-111111111111_a.pdf", 0.0),
        ("11111111-1111-1111-1111-111111111111_b", 0.0),
    ]

    assert s3.s3_orphans(objects, set(), "owui/", 1.0) == ["owui/11111111-1111-1111-1111-111111111111_a.pdf"]


def test_s3_audit_keeps_the_file_id_not_the_file_name():
    assert s3._file_id(f"owui/{FILE_ID.upper()}_Lohnliste.xlsx", "owui/") == FILE_ID


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        (f"owui/{FILE_ID}_Lohnliste 2026_final.xlsx", f"owui/{FILE_ID}_"),
        (f"owui/{FILE_ID.upper()}_a_b.pdf", f"owui/{FILE_ID.upper()}_"),
        ("owui/Lohnliste.xlsx", "(no upload key)"),
        (None, "(no upload key)"),
    ],
)
def test_a_logged_s3_key_ends_after_the_file_id(key, expected):
    assert s3._without_name(key, "owui/") == expected


@pytest.mark.parametrize("dry_run", [True, False])
def test_clean_s3_logs_keys_without_the_file_name(monkeypatch, capsys, dry_run):
    orphan = "11111111-1111-1111-1111-111111111111"
    refused = "22222222-2222-2222-2222-222222222222"
    old = datetime.datetime(2020, 1, 1, tzinfo=datetime.UTC)
    keys = [f"owui/{orphan}_Zeugnis Muster.pdf", f"owui/{refused}_Lebenslauf.docx", f"owui/{FILE_ID}_kept.pdf"]
    client = mock.Mock()
    client.get_paginator.return_value.paginate.return_value = [
        {"Contents": [{"Key": k, "LastModified": old} for k in keys]}
    ]
    client.delete_objects.return_value = {"Errors": [{"Key": keys[1], "Code": "AccessDenied", "Message": "Denied"}]}
    monkeypatch.setattr("boto3.client", lambda *a, **k: client)
    monkeypatch.setattr(config, "DRY_RUN", dry_run)
    monkeypatch.setattr(config, "s3_settings", lambda: SETTINGS)
    monkeypatch.setattr(s3, "_ids", lambda cur, query: {FILE_ID})
    audited = []
    monkeypatch.setattr(s3, "record_now", lambda conn, step, kind, rows, reason: audited.extend(rows))

    assert s3.clean_s3(mock.MagicMock()) == (0 if dry_run else 1)

    tag = " [dry run]" if dry_run else ""
    assert capsys.readouterr().out.splitlines() == [
        "s3: 2 orphaned object(s) of 3 in uploads",
        f"s3: owui/{orphan}_{tag}",
        f"s3: owui/{refused}_{tag}",
        *([] if dry_run else [f"ERROR s3 owui/{refused}_: AccessDenied Denied"]),
    ]
    assert audited == ([] if dry_run else [(orphan, None)])
    if not dry_run:  # the whole key still goes to S3
        assert client.delete_objects.call_args.kwargs["Delete"]["Objects"] == [{"Key": keys[0]}, {"Key": keys[1]}]
