"""Tests for kdkp_seeder/janitor/vectors.py."""

from kdkp_seeder.janitor import vectors

from tests.seeder.janitor.support import FILE_ID

USER_ID = "7d1f0c2e-5b3a-4e8f-a1c9-6e2b4d8f0a31"


def test_classify_collections_by_owner_existence():
    names = {
        f"file-{FILE_ID}",
        "file-11111111-1111-1111-1111-111111111111",
        f"user-memory-{USER_ID}",
        "user-memory-gone",
        "knowledge-bases",
        "3f1c0a5e-7c4b-4b0e-8b7a-0c2d1e4f5a69",
        "web-search-x-abc",
    }

    orphaned, scan = vectors.classify_collections(names, {FILE_ID}, {USER_ID})

    assert orphaned == {"file-11111111-1111-1111-1111-111111111111", "user-memory-gone"}
    assert scan == {"3f1c0a5e-7c4b-4b0e-8b7a-0c2d1e4f5a69", "web-search-x-abc"}


def test_chunk_audit_rows_count_per_collection_and_file():
    deleted = [("kb1", "f1"), ("kb1", "f1"), ("kb2", "f1"), ("kb1", "f2")]

    assert vectors.chunk_audit_rows(deleted, "chunks of deleted files") == [
        ("kb1/f1", None, "chunks of deleted files: 2 chunk(s)"),
        ("kb1/f2", None, "chunks of deleted files: 1 chunk(s)"),
        ("kb2/f1", None, "chunks of deleted files: 1 chunk(s)"),
    ]
