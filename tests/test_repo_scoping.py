"""
Repository scoping: ingest two small repos through /ingest, then check that
/ask about one only ever sees, cites and returns that repo's chunks.

Both repos deliberately contain the same filename and function name, so only
repo_id can tell them apart. `git clone` is faked with a directory copy (no
network) and the LLM call is faked; ingestion, retrieval and citation
stripping are the real code against the real test database.
"""

import asyncio
import os
import shutil
import sys

import httpx
import psycopg2
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ingest import repo_id_from_url
from validate_citations import strip_invalid_citations

ALPHA_URL = "https://github.com/pytest-scope/Alpha.git"
BETA_URL = "https://github.com/pytest-scope/beta/"
ALPHA_ID = "pytest-scope/alpha"
BETA_ID = "pytest-scope/beta"


def _delete_test_rows():
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    cur = conn.cursor()
    cur.execute("DELETE FROM chunks WHERE repo_id IN (%s, %s)", (ALPHA_ID, BETA_ID))
    conn.commit()
    conn.close()


def _rows(repo_id):
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    cur = conn.cursor()
    cur.execute(
        "SELECT file_path, symbol_name, content FROM chunks WHERE repo_id = %s",
        (repo_id,),
    )
    rows = cur.fetchall()
    conn.close()
    return rows


class _FakeClone:
    returncode = 0

    async def communicate(self):
        return b"", b""


@pytest.mark.asyncio
async def test_ask_only_returns_chunks_from_the_requested_repo(tmp_path, monkeypatch):
    sources = {}
    for url, marker in ((ALPHA_URL, "ALPHA_ONLY"), (BETA_URL, "BETA_ONLY")):
        repo = tmp_path / marker / "src"
        repo.mkdir(parents=True)
        (repo / "util.py").write_text(f"def greet():\n    return '{marker}'\n")
        sources[url] = tmp_path / marker

    async def fake_git_clone(*args, **kwargs):
        url, destination = args[-2], args[-1]
        shutil.copytree(sources[url], destination, dirs_exist_ok=True)
        return _FakeClone()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_git_clone)

    import app
    import generate

    contexts = []

    async def fake_llm(question, context):
        contexts.append(context)
        # One citation that exists in both repos' layout, one made up.
        return "Greets [src/util.py:1-2] and more [src/other.py:1-2]."

    monkeypatch.setattr(generate, "_answer_groq", fake_llm)

    _delete_test_rows()
    try:
        transport = httpx.ASGITransport(app=app.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            for url, expected_id in ((ALPHA_URL, ALPHA_ID), (BETA_URL, BETA_ID)):
                response = await client.post("/ingest", json={"repo_url": url})
                assert response.status_code == 200, response.text
                assert response.json()["repo_id"] == expected_id

            # Paths are relative to the repo root, not the temporary clone.
            assert {r[0] for r in _rows(ALPHA_ID)} == {"src/util.py"}

            # Ingesting again keeps the same id and adds no duplicate rows.
            before = len(_rows(ALPHA_ID))
            again = await client.post("/ingest", json={"repo_url": ALPHA_URL})
            assert again.json()["repo_id"] == ALPHA_ID
            assert len(_rows(ALPHA_ID)) == before

            for repo_id, own, other in (
                (ALPHA_ID, "ALPHA_ONLY", "BETA_ONLY"),
                (BETA_ID, "BETA_ONLY", "ALPHA_ONLY"),
            ):
                contexts.clear()
                response = await client.post(
                    "/ask", json={"question": "greet", "repo_id": repo_id, "top_k": 10}
                )
                assert response.status_code == 200, response.text
                body = response.json()
                assert own in contexts[0]
                assert other not in contexts[0]
                assert body["sources"] == ["src/util.py:1-2"]
                assert "[src/util.py:1-2]" in body["answer"]
                assert "src/other.py" not in body["answer"]

            missing = await client.post("/ask", json={"question": "greet"})
            assert missing.status_code == 422
    finally:
        _delete_test_rows()


def test_citation_backed_only_by_another_repo_is_rejected():
    chunks = [
        {"file_path": "util.py", "start_line": 1, "end_line": 2, "repo_id": "a/one"},
        {"file_path": "util.py", "start_line": 5, "end_line": 9, "repo_id": "b/two"},
    ]
    answer = "First [util.py:1-2] second [util.py:5-9]"

    cleaned = strip_invalid_citations(answer, chunks, repo_id="a/one")

    assert "[util.py:1-2]" in cleaned
    assert "[util.py:5-9]" not in cleaned


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/Owner/Name",
        "https://github.com/owner/name.git",
        "https://www.github.com/owner/name/",
        "git@github.com:owner/name.git",
    ],
)
def test_repo_id_is_stable_across_url_spellings(url):
    assert repo_id_from_url(url) == "owner/name"


def test_repo_id_rejects_a_url_without_a_path():
    with pytest.raises(ValueError):
        repo_id_from_url("https://github.com/")
