"""A SQLite database with the Open WebUI tables the governance manager reads (0.12.3 columns it uses),
migrated to the current bebbi_bot_ schema like the hook does at startup."""

import atexit
import shutil
import tempfile
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from bebbi_bot_governance import store

OWUI_TABLES = (
    'CREATE TABLE "user" (id TEXT PRIMARY KEY, name TEXT, email TEXT, role TEXT)',
    "CREATE TABLE knowledge (id TEXT PRIMARY KEY, user_id TEXT, name TEXT, description TEXT, meta TEXT,"
    " created_at BIGINT, updated_at BIGINT)",
    "CREATE TABLE knowledge_file (id TEXT PRIMARY KEY, knowledge_id TEXT, file_id TEXT, user_id TEXT,"
    " created_at BIGINT, updated_at BIGINT)",
    "CREATE TABLE access_grant (id TEXT PRIMARY KEY, resource_type TEXT, resource_id TEXT, principal_type TEXT,"
    " principal_id TEXT, permission TEXT, created_at BIGINT)",
    'CREATE TABLE "group" (id TEXT PRIMARY KEY, user_id TEXT, name TEXT, parent_group_id TEXT)',
    "CREATE TABLE group_member (id TEXT PRIMARY KEY, group_id TEXT, user_id TEXT)",
)


def sync_engine(path: Path):
    return create_engine(f"sqlite:///{path}")


async def make_sessions():
    directory = tempfile.mkdtemp()
    atexit.register(shutil.rmtree, directory, True)
    path = Path(directory) / "owui.db"
    engine = sync_engine(path)
    with engine.begin() as connection:
        for statement in OWUI_TABLES:
            connection.execute(text(statement))
        store.migrate(connection)
    engine.dispose()
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    return async_engine, async_sessionmaker(async_engine, expire_on_commit=False)


async def insert(session, table: str, **row) -> None:
    cols = ", ".join(row)
    await session.execute(text(f'INSERT INTO "{table}" ({cols}) VALUES ({", ".join(":" + k for k in row)})'), row)  # noqa: S608
    await session.commit()
