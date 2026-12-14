"""Skills with more than SKILL.md: the folder `skills/<id>/` next to `skills/<id>.md` (seeder/README.md)."""

import io
import json
import urllib.parse

import pytest
from kdkp_seeder import (
    content,
    seed_pure,
    seeding as seed,
)

from tests.seeder.test_seed import RES_BY_NAME

SKILLS = RES_BY_NAME["skills"]


def write_skill(root, stem="dokumente", body="Router", files=None):
    (root / f"{stem}.md").write_text(f"---\nname: Dokumente\ndescription: d\n---\n{body}")
    for rel, data in (files or {}).items():
        path = root / stem / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
    return root / f"{stem}.md"


def test_a_skill_without_folder_has_only_skill_md(tmp_path):
    rid, payload, _ = content.load(SKILLS, str(write_skill(tmp_path)))
    assert rid == "dokumente"
    assert payload["files"] == [{"path": "SKILL.md", "content": payload["content"]}]


def test_the_folder_becomes_the_skill_files(tmp_path):
    path = write_skill(
        tmp_path,
        files={
            "erzeugen.md": "E",
            "vorlagen/brief.md": "B",
            "logo.png": b"\x89PNG\x00\x01",
            ".DS_Store": "x",
            ".git/config": "x",
        },
    )
    _, payload, _ = content.load(SKILLS, str(path))
    assert [f["path"] for f in payload["files"]] == ["SKILL.md", "erzeugen.md", "logo.png", "vorlagen/brief.md"]
    assert payload["files"][0]["content"] == payload["content"] == "Router"
    logo = payload["files"][2]
    assert logo["encoding"] == "base64" and seed_pure.skill_file_key(logo) == ("logo.png", b"\x89PNG\x00\x01")


def test_skill_md_inside_the_folder_is_refused(tmp_path):
    path = write_skill(tmp_path, files={"SKILL.md": "twice"})
    with pytest.raises(ValueError, match=r"belongs in dokumente\.md"):
        content.load(SKILLS, str(path))


def test_files_compare_by_path_and_bytes_whatever_the_encoding():
    declared = [{"path": "SKILL.md", "content": "R"}, {"path": "a.md", "content": "Ä"}]
    as_base64 = [{"path": "a.md", "content": "w4Q=", "encoding": "base64"}, {"path": "SKILL.md", "content": "R"}]
    assert not seed_pure.skill_files_differ(as_base64, declared)
    assert seed_pure.skill_files_differ([{"path": "SKILL.md", "content": "R"}], declared)
    assert not seed_pure.skill_file_sizes_differ(
        [{"path": "SKILL.md", "size": 1}, {"path": "a.md", "size": 2}], declared
    )
    assert seed_pure.skill_file_sizes_differ([{"path": "SKILL.md", "size": 1}, {"path": "a.md", "size": 3}], declared)


class Live:
    """A skill in Open WebUI as the seeder sees it: GET detail, GET files, GET file content, POST update."""

    def __init__(self, files, version="v1", files_endpoint=True):
        self.files = {f["path"]: seed_pure.skill_file_key(f)[1] for f in files}
        self.version = version
        self.files_endpoint = files_endpoint
        self.writes = []
        self.reads = []

    def detail(self):
        return {
            "id": "dokumente",
            "name": "Dokumente",
            "description": "d",
            "content": self.files["SKILL.md"].decode(),
            "version_id": self.version,
            "user_id": "admin",
            "access_grants": [seed.PUBLIC_READ_GRANT],
        }

    def get_json(self, path, absent_codes=(404,)):
        if path == "/api/v1/skills/id/dokumente":
            return self.detail()
        if path == "/api/v1/skills/id/dokumente/files":
            if not self.files_endpoint:
                return None
            return {"version_id": self.version, "files": [{"path": p, "size": len(b)} for p, b in self.files.items()]}
        raise AssertionError(path)

    def call(self, method, path, body=None, **_):
        if method == "GET":
            query = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
            assert query["version_id"] == [self.version]
            self.reads.append(query["path"][0])
            return io.BytesIO(self.files[query["path"][0]])
        self.writes.append((method, path, json.loads(json.dumps(body))))
        return io.BytesIO(b"{}")


@pytest.fixture
def live(monkeypatch):
    def install(files, **kw):
        state = Live(files, **kw)
        monkeypatch.setattr(seed, "get_json", state.get_json)
        monkeypatch.setattr(seed, "call", state.call)
        monkeypatch.setattr(seed, "ensure_grants", lambda *a, **k: None)
        return state

    return install


def test_a_changed_file_of_the_same_size_is_read_and_written_with_the_version(tmp_path, live):
    path = write_skill(tmp_path, files={"erzeugen.md": "neu"})
    state = live([{"path": "SKILL.md", "content": "Router"}, {"path": "erzeugen.md", "content": "alt"}], version="v7")
    seed.process(SKILLS, str(path))
    assert state.reads == ["SKILL.md", "erzeugen.md"]
    ((method, url, body),) = state.writes
    assert (method, url) == ("POST", "/api/v1/skills/id/dokumente/update")
    assert body["expected_version_id"] == "v7"
    assert "content" not in body
    assert body["files"] == [{"path": "SKILL.md", "content": "Router"}, {"path": "erzeugen.md", "content": "neu"}]


def test_a_new_file_is_seen_from_the_sizes_without_reading(tmp_path, live):
    path = write_skill(tmp_path, files={"erzeugen.md": "E", "bearbeiten.md": "B"})
    state = live([{"path": "SKILL.md", "content": "Router"}, {"path": "erzeugen.md", "content": "E"}])
    seed.process(SKILLS, str(path))
    assert state.reads == []
    assert [f["path"] for f in state.writes[0][2]["files"]] == ["SKILL.md", "bearbeiten.md", "erzeugen.md"]


def test_a_removed_folder_removes_the_files(tmp_path, live):
    path = write_skill(tmp_path)
    state = live([{"path": "SKILL.md", "content": "Router"}, {"path": "alt.md", "content": "x"}])
    seed.process(SKILLS, str(path))
    assert state.writes[0][2]["files"] == [{"path": "SKILL.md", "content": "Router"}]


def test_unchanged_files_write_nothing(tmp_path, live):
    path = write_skill(tmp_path, files={"erzeugen.md": "E"})
    state = live([{"path": "SKILL.md", "content": "Router"}, {"path": "erzeugen.md", "content": "E"}])
    seed.process(SKILLS, str(path))
    assert state.writes == []


def test_without_the_files_endpoint_only_the_content_is_synced(tmp_path, live):
    path = write_skill(tmp_path, body="Neu", files={"erzeugen.md": "E"})
    state = live([{"path": "SKILL.md", "content": "Alt"}], files_endpoint=False)
    seed.process(SKILLS, str(path))
    ((_, _, body),) = state.writes
    assert body["content"] == "Neu"
    assert "files" not in body and "expected_version_id" not in body
