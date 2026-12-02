"""Shared fixtures. Database tests run in a throwaway schema, never in the app's own tables.

Safety: after migrating, the fixture checks that the tables really live in the test schema,
and every destructive statement names that schema explicitly.
"""

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import quote

import psycopg
import pytest

from specpilot.config import get_settings

TABLES = ("documents", "chunks", "requests")


def _base_url() -> str | None:
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        return url
    secret = get_settings().database_url
    return secret.get_secret_value() if secret else None


def _with_search_path(url: str, schema: str) -> str:
    # `public` stays on the path for the pgvector type; new tables land in `schema`.
    options = quote(f"-csearch_path={schema},public", safe="")
    return f"{url}{'&' if '?' in url else '?'}options={options}"


@dataclass(frozen=True)
class TestDb:
    url: str
    schema: str


@pytest.fixture(scope="session")
def test_db() -> Iterator[TestDb]:
    """A migrated, empty schema for this test session; dropped afterwards."""
    base = _base_url()
    if not base:
        pytest.skip("no TEST_DATABASE_URL / DATABASE_URL")
    from specpilot.store.db import migrate

    schema = f"test_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(base, autocommit=True) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        conn.execute(f'CREATE SCHEMA "{schema}"')
    url = _with_search_path(base, schema)
    try:
        migrate(url)
        with psycopg.connect(url, autocommit=True) as conn:
            for table in TABLES:
                # Resolve the name exactly as the tests will: it must be the test schema's table.
                found = conn.execute(
                    "SELECT n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
                    " WHERE c.oid = to_regclass(%s)",
                    (table,),
                ).fetchone()
                if not found or found[0] != schema:
                    pytest.exit(
                        f"refusing to run: `{table}` resolves to {found and found[0]!r}, "
                        f"not the test schema {schema!r}",
                        returncode=3,
                    )
        yield TestDb(url, schema)
    finally:
        with psycopg.connect(base, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')


@pytest.fixture
def db(test_db: TestDb) -> Iterator[psycopg.Connection]:
    with psycopg.connect(test_db.url, autocommit=True) as conn:
        qualified = ", ".join(f'"{test_db.schema}".{t}' for t in TABLES)
        conn.execute(f"TRUNCATE {qualified}")
        yield conn
