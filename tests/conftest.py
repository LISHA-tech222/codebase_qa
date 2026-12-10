"""
The tests run only against the database in TEST_DATABASE_URL, which must be on
this machine. They write and delete rows, so DATABASE_URL (which .env points at
the production database) is never used: it is replaced with TEST_DATABASE_URL
before any application module is imported. See tests/db_guard.py.

The database needs the schema first (CI does this with `alembic upgrade head`):

    DOTENV_NO_OVERRIDE=1 DATABASE_URL=$TEST_DATABASE_URL alembic upgrade head

Some tests commit rows and clean up after themselves; the `db_conn` fixture
rolls back whatever is left uncommitted.
"""

import os
import psycopg2
import pytest
import pytest_asyncio
import sys
import asyncio

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db_guard import UnsafeTestDatabase, use_test_database

# At import time on purpose: db.py reads DATABASE_URL as soon as it is imported.
try:
    use_test_database()
except UnsafeTestDatabase as e:
    pytest.exit(str(e), returncode=4)


@pytest.fixture(autouse=True)
def remove_committed_test_rows():
    """
    Runs after every test, passed or failed. It is set up before db_conn, so it
    is torn down after db_conn has rolled back and released its locks.
    """
    yield
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    cur = conn.cursor()
    cur.execute("DELETE FROM chunks WHERE repo_id = 'test_repo' OR repo_id LIKE 'ci_repo_%'")
    conn.commit()
    cur.close()
    conn.close()


@pytest.fixture
def db_conn():
    """A connection wrapped in a transaction that's rolled back after the test."""
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    yield conn
    conn.rollback()
    conn.close()

@pytest_asyncio.fixture
async def async_db_session():
    """
    Added for Step 0 (async rework): an async SQLAlchemy session for tests
    that exercise retrieval.py's async functions directly. Uses the same
    db.py engine the app itself uses, against the same DATABASE_URL as
    db_conn above — so data seeded via the sync db_conn/psycopg2 fixture
    (used for setup, since raw inserts are simpler there) is visible to
    queries made through this async session, same underlying database.
    """
    from db import async_session as _async_session_factory
    async with _async_session_factory() as session:
        yield session
