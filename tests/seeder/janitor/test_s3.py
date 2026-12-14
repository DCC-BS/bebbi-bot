"""Tests for kdkp_seeder/janitor/s3.py."""

import pytest
from kdkp_seeder.janitor import s3

from tests.seeder.janitor.support import FILE_ID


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
