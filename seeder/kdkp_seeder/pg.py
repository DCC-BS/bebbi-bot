"""Postgres connection helper shared by the janitor and reindex jobs."""

import re


def pg_conninfo(url: str) -> str:
    """Turn a SQLAlchemy-style DATABASE_URL (postgresql+psycopg2://...) into a libpq URI."""
    return re.sub(r"^postgres(?:ql)?(?:\+\w+)?://", "postgresql://", url)
