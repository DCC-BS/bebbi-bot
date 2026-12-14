"""The copy lookup filters in the database instead of loading all of a user's files.

Runs the edit tools' query (kdkp_office.chat_files) against a real SQLite database (aiosqlite, as the test stack) with
a File table shaped like Open WebUI 0.11.4's (models/files.py), and checks the
PostgreSQL rendering of the JSON path filter.
"""

import asyncio
import contextlib
import sys
import types

import pytest
from sqlalchemy import JSON, BigInteger, Column, String, Text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base
from sqlalchemy.pool import StaticPool

from kdkp_office import chat_files

Base = declarative_base()


class File(Base):
    __tablename__ = "file"
    id = Column(String, primary_key=True)
    user_id = Column(String, index=True)
    hash = Column(Text, nullable=True)
    filename = Column(Text)
    path = Column(Text, nullable=True)
    data = Column(JSON, nullable=True)
    meta = Column(JSON, nullable=True)
    created_at = Column(BigInteger, index=True)
    updated_at = Column(BigInteger)


@pytest.fixture
def database(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    @contextlib.asynccontextmanager
    async def get_async_db_context(db=None):
        async with sessions() as session:
            yield session

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions() as s:
            mark = chat_files.COPY_MARK
            s.add_all([
                File(
                    id="upload",
                    user_id="u1",
                    filename="Bericht.docx",
                    data={"content": "x" * 10_000},
                    meta={},
                    created_at=1,
                ),
                File(
                    id="copy-1",
                    user_id="u1",
                    filename="Bericht (bearbeitet).docx",
                    data={"content": "Zusammenfassung der Änderungen"},
                    meta={mark: {"root": "upload", "chat_id": "chat-1"}},
                    created_at=2,
                ),
                File(
                    id="copy-2",
                    user_id="u1",
                    filename="Bericht (bearbeitet).docx",
                    meta={mark: {"root": "upload", "chat_id": "chat-2"}},
                    created_at=3,
                ),
                File(
                    id="other-user",
                    user_id="u2",
                    filename="X.docx",
                    meta={mark: {"root": "r", "chat_id": "chat-1"}},
                    created_at=4,
                ),
                File(id="no-meta", user_id="u1", filename="Notiz.txt", meta=None, created_at=5),
            ])
            await s.commit()

    asyncio.run(setup())
    db_module = types.ModuleType("open_webui.internal.db")
    db_module.get_async_db_context = get_async_db_context
    files_module = types.ModuleType("open_webui.models.files")
    files_module.File = File

    class NoScan:
        async def get_files_by_user_id(self, uid):
            raise AssertionError("the full scan must not run when the query works")

    files_module.Files = NoScan()
    for name in ("open_webui", "open_webui.internal", "open_webui.models"):
        monkeypatch.setitem(sys.modules, name, sys.modules.get(name) or types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "open_webui.internal.db", db_module)
    monkeypatch.setitem(sys.modules, "open_webui.models.files", files_module)
    yield
    asyncio.run(engine.dispose())


def test_query_returns_only_this_chats_copies_without_data(database):
    copies = asyncio.run(chat_files.this_chats_copies("u1", "chat-1"))
    assert [c.id for c in copies] == ["copy-1"]
    assert (
        not hasattr(copies[0], "data")
        and copies[0].path is None
        and copies[0].meta[chat_files.COPY_MARK]["root"] == "upload"
    )
    assert asyncio.run(chat_files.chat_copy("u1", "upload", "chat-1")).id == "copy-1"
    assert asyncio.run(chat_files.chat_copy_named("u1", "Bericht (bearbeitet).docx", (".docx",), "chat-2")) == (
        "copy-2",
        "Bericht (bearbeitet).docx",
    )


def test_file_facts_counts_text_in_the_database_and_skips_files_the_user_cannot_read(database):
    from kdkp_office import file_text

    facts = asyncio.run(file_text.file_facts(["upload", "copy-1", "other-user", "no-meta", "gone"], "u1"))
    assert facts["upload"]["chars"] == 10_000
    assert facts["copy-1"]["chars"] == 0  # its content is the change summary, not the document's text
    assert facts["no-meta"] == {"bytes": None, "content_type": None, "chars": 0}
    assert "other-user" not in facts and "gone" not in facts  # u2's file: can_read finds no grant
