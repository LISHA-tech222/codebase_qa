"""
GET /repos, and /ask refusing to run without a repo_id.
"""

import os
import sys
from datetime import datetime

import httpx
import psycopg2
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from embed_stub import stub_embed

OLDER = "pytest-repos/older"
NEWER = "pytest-repos/newer"


def _execute(sql, params):
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    conn.cursor().execute(sql, params)
    conn.commit()
    conn.close()


def _insert(repo_id, name, created_at):
    _execute(
        """INSERT INTO chunks (repo_id, file_path, symbol_name, symbol_type,
               start_line, end_line, content, embedding, created_at)
           VALUES (%s, 'a.py', %s, 'function', 1, 2, 'x', %s, %s)""",
        (repo_id, name, str(stub_embed(name)), created_at),
    )


def _client():
    import app

    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app), base_url="http://test")


def _delete_test_rows():
    _execute("DELETE FROM chunks WHERE repo_id IN (%s, %s)", (OLDER, NEWER))


@pytest.mark.asyncio
async def test_repos_lists_each_repo_with_count_and_last_ingest_time():
    _delete_test_rows()
    try:
        _insert(OLDER, "one", "2001-01-01T00:00:00+00:00")
        _insert(OLDER, "two", "2002-02-02T00:00:00+00:00")
        _insert(NEWER, "one", "2003-03-03T00:00:00+00:00")

        async with _client() as client:
            response = await client.get("/repos")

        assert response.status_code == 200
        mine = [r for r in response.json()["repos"] if r["repo_id"] in (OLDER, NEWER)]
        assert [r["repo_id"] for r in mine] == [NEWER, OLDER]  # newest first
        assert [r["chunk_count"] for r in mine] == [1, 2]
        assert datetime.fromisoformat(mine[1]["ingested_at"]) == datetime.fromisoformat(
            "2002-02-02T00:00:00+00:00"
        )
    finally:
        _delete_test_rows()


@pytest.mark.asyncio
async def test_reingest_moves_the_ingest_time_forward(tmp_path):
    from ingest import ingest

    (tmp_path / "a.py").write_text("def one():\n    return 1\n")
    _delete_test_rows()
    try:
        await ingest(str(tmp_path), NEWER)
        _execute("UPDATE chunks SET created_at = '2001-01-01' WHERE repo_id = %s", (NEWER,))
        await ingest(str(tmp_path), NEWER)

        async with _client() as client:
            repos = (await client.get("/repos")).json()["repos"]

        [entry] = [r for r in repos if r["repo_id"] == NEWER]
        assert datetime.fromisoformat(entry["ingested_at"]).year > 2001
    finally:
        _delete_test_rows()


@pytest.mark.asyncio
@pytest.mark.parametrize("extra", [{}, {"repo_id": ""}, {"repo_id": "   "}, {"repo_id": None}])
async def test_ask_without_a_repo_id_returns_400(extra):
    async with _client() as client:
        response = await client.post("/ask", json={"question": "anything", **extra})

    assert response.status_code == 400
    assert "repo_id" in response.json()["detail"]
