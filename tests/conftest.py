"""Shared fixtures and Open WebUI fakes for unit tests."""

import itertools
import shutil
import sys
import threading
import types
from types import SimpleNamespace

import pytest

from kdkp_office import chat_files

needs_libreoffice = pytest.mark.skipif(
    not (shutil.which("soffice") or shutil.which("libreoffice")), reason="LibreOffice not installed"
)


class FakeFiles:
    def __init__(self):
        self.rows = {}
        self.clock = itertools.count(1)
        self.insert_result = "row"

    def add(self, file_id, user_id, filename, meta=None):
        self.rows[file_id] = SimpleNamespace(
            id=file_id,
            user_id=user_id,
            filename=filename,
            path=f"s3://bucket/{file_id}_{filename}",
            meta=meta or {},
            data={},
            created_at=next(self.clock),
        )

    async def get_file_by_id(self, file_id):
        return self.rows.get(file_id)

    async def get_files_by_user_id(self, user_id):
        return [f for f in self.rows.values() if f.user_id == user_id]

    async def insert_new_file(self, user_id, form):
        self.add(form.id, user_id, form.filename, dict(form.meta))
        self.rows[form.id].path = form.path
        self.rows[form.id].data = dict(form.data)
        return None if self.insert_result is None else self.rows[form.id]

    async def update_file_metadata_by_id(self, file_id, meta):
        self.rows[file_id].meta = {**self.rows[file_id].meta, **meta}
        return self.rows[file_id]

    async def update_file_data_by_id(self, file_id, data):
        self.rows[file_id].data = {**self.rows[file_id].data, **data}
        return self.rows[file_id]


class ThreeArgStorage:
    """Storage.upload_file(file, name, tags); records the thread it ran in."""

    def __init__(self, folder=None):
        self.folder = folder
        self.objects = {}
        self.threads = []

    def upload_file(self, buf, name, tags):
        self.threads.append(threading.current_thread())
        self.objects[name] = buf.read()
        return self.objects[name], f"s3://bucket/{name}"

    def get_file(self, path):
        local = self.folder / path.rsplit("/", 1)[-1]
        local.write_bytes(self.objects[path.rsplit("/", 1)[-1]])
        return str(local)


class FakeChats:
    def __init__(self):
        self.messages = {}

    async def get_chat_by_id(self, chat_id):
        return SimpleNamespace(chat={"history": {"messages": self.messages}})

    async def add_message_files_by_id_and_message_id(self, chat_id, message_id, files):
        message = self.messages.setdefault(message_id, {"files": []})
        message["files"] = message["files"] + files
        return message["files"]

    async def upsert_message_to_chat_by_id_and_message_id(self, chat_id, message_id, message):
        self.messages.setdefault(message_id, {}).update(message)


@pytest.fixture
def owui(monkeypatch, tmp_path):
    files, storage, chats = FakeFiles(), ThreeArgStorage(tmp_path), FakeChats()

    async def no_user(_uid):
        return None

    users = SimpleNamespace(get_user_by_id=no_user)
    modules = {
        "open_webui.models.files": {"Files": files, "FileForm": lambda **kw: SimpleNamespace(**kw)},
        "open_webui.storage.provider": {"Storage": storage},
        "open_webui.models.chats": {"Chats": chats},
        "open_webui.models.users": {"Users": users},
        "open_webui.utils.access_control.files": {"has_access_to_file": None},
    }
    for name in (
        "open_webui",
        "open_webui.models",
        "open_webui.storage",
        "open_webui.utils",
        "open_webui.utils.access_control",
    ):
        monkeypatch.setitem(sys.modules, name, sys.modules.get(name) or types.ModuleType(name))
    for name, attrs in modules.items():
        module = types.ModuleType(name)
        for key, value in attrs.items():
            setattr(module, key, value)
        monkeypatch.setitem(sys.modules, name, module)
    # The copy locks live in kdkp_office for the whole process; each test runs its own event loop.
    monkeypatch.setattr(chat_files, "_copy_locks", {})
    return SimpleNamespace(files=files, storage=storage, chats=chats, modules=modules)
