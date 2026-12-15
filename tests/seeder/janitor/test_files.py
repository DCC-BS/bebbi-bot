"""Tests for kdkp_seeder/janitor/files.py."""

import pytest
from kdkp_seeder.janitor import config, files

from tests.seeder.conftest import http_error
from tests.seeder.janitor.support import FILE_ID


def _failing_delete(*_args, **_kwargs):
    raise http_error(400, "Error")


@pytest.mark.parametrize(("row_still_there", "expected_rc"), [(False, 0), (True, 1)])
def test_clean_files_400_after_row_delete_is_not_an_error(monkeypatch, row_still_there, expected_rc):
    # Open WebUI commits the row delete before the storage cleanup that raised.
    monkeypatch.setattr(config, "DRY_RUN", False)
    monkeypatch.setattr(files, "find_dangling", lambda conn, hours: [(FILE_ID, 0, "u1")])
    monkeypatch.setattr(files, "call", _failing_delete)
    monkeypatch.setattr(files, "_file_exists", lambda conn, fid: row_still_there)
    audited = []
    monkeypatch.setattr(files, "record_now", lambda conn, step, kind, rows, reason: audited.extend(rows))

    assert files.clean_files(conn=None) == expected_rc
    assert audited == ([] if row_still_there else [(FILE_ID, "u1")])


def test_a_dangling_file_is_logged_with_id_date_and_owner(monkeypatch, capsys):
    monkeypatch.setattr(config, "DRY_RUN", True)
    monkeypatch.setattr(files, "find_dangling", lambda conn, hours: [(FILE_ID, 86400, "u1")])

    assert files.clean_files(conn=None) == 0

    assert f"file {FILE_ID} created 1970-01-02 owner u1 [dry run]\n" in capsys.readouterr().out
