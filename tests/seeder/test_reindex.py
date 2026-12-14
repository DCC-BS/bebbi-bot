"""Tests for seeder/kdkp_seeder/reindex.py: which files a run takes, resume, and the two API steps per file."""

import pytest
from kdkp_seeder import reindex

from tests.seeder.conftest import http_error as _seeder_http_error

ROWS = [
    # knowledge_id, knowledge_name, file_id, filename, updated_at, status
    ("kb-hr", "Personalrecht", "f1", "Personalgesetz.pdf", 100, "completed"),
    ("kb-hr", "Personalrecht", "f2", "Weisung.docx", 100, "completed"),
    ("kb-dsg", "Datenschutz", "f1", "Personalgesetz.pdf", 100, "completed"),  # the same file in two knowledge bases
    ("kb-dsg", "Datenschutz", "f3", "Merkblatt.md", 500, "completed"),
    ("kb-dsg", "Datenschutz", "f4", "Kaputt.pdf", 500, "failed"),
]


def test_each_file_once_with_all_its_knowledge_bases():
    jobs, skipped = reindex.select_files(ROWS, [], [], None)
    assert [j["file_id"] for j in jobs] == ["f4", "f3", "f1", "f2"]  # by first knowledge base, then file name
    f1 = next(j for j in jobs if j["file_id"] == "f1")
    assert [kb["id"] for kb in f1["knowledge"]] == ["kb-hr", "kb-dsg"]
    assert skipped == {"other_knowledge": 0, "extension": 0, "done": 0}


def test_filters_by_knowledge_base_and_extension():
    jobs, skipped = reindex.select_files(ROWS, ["kb-hr"], ["PDF", ".docx"], None)
    assert [j["file_id"] for j in jobs] == ["f1", "f2"]
    assert [kb["id"] for kb in jobs[0]["knowledge"]] == ["kb-hr"]  # only the selected knowledge base is updated
    assert skipped["other_knowledge"] == 3
    jobs, skipped = reindex.select_files(ROWS, [], ["pdf"], None)
    assert sorted(j["file_id"] for j in jobs) == ["f1", "f4"]
    assert skipped["extension"] == 2


def test_resume_skips_files_done_since_but_not_failed_ones():
    jobs, skipped = reindex.select_files(ROWS, [], [], 400)
    assert sorted(j["file_id"] for j in jobs) == ["f1", "f2", "f4"]  # f3 done after 400, f4 failed after 400
    assert skipped["done"] == 1


def test_parse_since():
    assert reindex.parse_since("") is None
    assert reindex.parse_since("1792600000") == 1792600000
    assert reindex.parse_since("2026-10-25T00:00:00+00:00") == reindex.parse_since("2026-10-25")
    assert reindex.parse_since("2026-10-25T02:00:00+02:00") == reindex.parse_since("2026-10-25")
    with pytest.raises(ValueError):
        reindex.parse_since("next monday")


def test_reindex_file_processes_once_and_updates_every_knowledge_base(monkeypatch, capsys):
    calls = []
    stats = iter([(12, 0), (25, 25), (12, 0), (25, 25)])
    monkeypatch.setattr(reindex, "api", lambda method, path, body=None, timeout=60: calls.append((path, body)))
    monkeypatch.setattr(reindex, "clear_file_collection", lambda conn, fid: 3)
    monkeypatch.setattr(reindex, "chunk_stats", lambda conn, collection, file_id: next(stats))
    job = {
        "file_id": "f1",
        "filename": "Personalgesetz.pdf",
        "knowledge": [{"id": "kb-hr", "name": "HR"}, {"id": "kb-dsg", "name": "DSG"}],
    }
    assert reindex.reindex_file(None, job, 60) == []
    assert calls == [
        ("/api/v1/retrieval/process/file", {"file_id": "f1"}),
        ("/api/v1/knowledge/kb-hr/file/update", {"file_id": "f1"}),
        ("/api/v1/knowledge/kb-dsg/file/update", {"file_id": "f1"}),
    ]
    assert "HR: chunks 12 -> 25, with page 0 -> 25" in capsys.readouterr().out


def http_error(code: int, detail: str):
    return _seeder_http_error(code, f'{{"detail": "{detail}"}}')


def test_failed_extraction_leaves_the_knowledge_bases_alone(monkeypatch):
    calls = []

    def api(method, path, body=None, timeout=60):
        calls.append(path)
        if path.endswith("/process/file"):
            raise http_error(400, "Docling timed out")

    monkeypatch.setattr(reindex, "api", api)
    monkeypatch.setattr(reindex, "clear_file_collection", lambda conn, fid: 3)
    monkeypatch.setattr(reindex, "chunk_stats", lambda *a: (0, 0))
    job = {"file_id": "f4", "filename": "Kaputt.pdf", "knowledge": [{"id": "kb", "name": "KB"}]}
    assert reindex.reindex_file(None, job, 60) == [
        "extraction: HTTP 400: Docling timed out (knowledge bases keep their old chunks; "
        "file-f4 stays empty until a reindex succeeds)"
    ]
    assert calls == ["/api/v1/retrieval/process/file"]


def test_a_failed_knowledge_update_is_reported_and_the_others_go_on(monkeypatch):
    def api(method, path, body=None, timeout=60):
        if "kb-hr" in path:
            raise http_error(403, "not allowed")

    monkeypatch.setattr(reindex, "api", api)
    monkeypatch.setattr(reindex, "clear_file_collection", lambda conn, fid: 3)
    monkeypatch.setattr(reindex, "chunk_stats", lambda *a: (1, 0))
    job = {
        "file_id": "f1",
        "filename": "a.pdf",
        "knowledge": [{"id": "kb-hr", "name": "HR"}, {"id": "kb-dsg", "name": "DSG"}],
    }
    assert reindex.reindex_file(None, job, 60) == ["knowledge HR: HTTP 403: not allowed"]
