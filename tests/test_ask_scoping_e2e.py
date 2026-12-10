"""
/ask must only ever return chunks and citations from the requested repo.

Two repos are ingested and repo A is asked about code that exists only in
repo B, through the exact-name path and through the semantic path. Every
chunk hybrid_search hands to /ask has its repo_id printed (run with -s).
"""

import os
import sys

import httpx
import psycopg2
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

A = "pytest-e2e/app"
B = "pytest-e2e/pipeline"

FILES = {
    A: {"app/server.py": "def serve():\n    return 'web'\n"},
    B: {
        "src/evaluate.py": "def evaluate_model(model):\n    return 'score'\n",
        "src/train.py": "def train_model(data):\n    return 'model'\n",
    },
}

QUESTIONS = {
    "exact": "evaluate_model",  # the exact name of a function only B has
    "semantic": "how is the model trained and scored",  # matches no name
}


def _db(sql, params):
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = cur.fetchall() if cur.description else []
    conn.commit()
    conn.close()
    return rows


def _delete():
    _db("DELETE FROM chunks WHERE repo_id IN (%s, %s)", (A, B))


async def _ingest_both(root):
    from ingest import ingest

    _delete()
    for repo_id, files in FILES.items():
        repo = root / repo_id.replace("/", "_")
        for name, code in files.items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(code)
        await ingest(str(repo), repo_id)


async def _ask_a_and_check(question, monkeypatch):
    import app
    import generate

    returned = []
    real_search = app.hybrid_search

    async def spy(*args, **kwargs):
        rows = await real_search(*args, **kwargs)
        returned.extend(rows)
        return rows

    async def fake_llm(question, context):
        # Tries to cite a chunk of each repo.
        return "A [app/server.py:1-2] B [src/evaluate.py:1-2] [src/train.py:1-2]."

    monkeypatch.setattr(app, "hybrid_search", spy)
    monkeypatch.setattr(generate, "_answer_groq", fake_llm)

    transport = httpx.ASGITransport(app=app.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/ask", json={"question": question, "repo_id": A, "top_k": 10}
        )
    assert response.status_code == 200, response.text
    body = response.json()

    for row in returned:
        print(f"  asked {A!r} q={question!r} -> chunk repo_id={row[8]!r} {row[1]}:{row[2]}")
    print(f"  sources={body['sources']}")

    assert body["repo_id"] == A  # lets the page say which repo answered
    assert returned, "nothing retrieved, so the check would prove nothing"
    assert {row[8] for row in returned} == {A}
    assert body["sources"] == ["app/server.py:1-2"]
    assert "src/" not in body["answer"]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["exact", "semantic"])
async def test_ask_returns_only_the_requested_repo(path, tmp_path, monkeypatch):
    await _ingest_both(tmp_path)
    try:
        await _ask_a_and_check(QUESTIONS[path], monkeypatch)
    finally:
        _delete()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["exact", "semantic"])
async def test_ask_stays_scoped_if_a_candidate_query_leaks(path, tmp_path, monkeypatch):
    """The final row fetch must filter too, not trust the ids it is given."""
    import retrieval

    await _ingest_both(tmp_path)
    foreign = [r[0] for r in _db("SELECT id FROM chunks WHERE repo_id = %s", (B,))]
    name = f"_{'exact_match' if path == 'exact' else 'semantic'}_search"
    real = getattr(retrieval, name)

    async def leaky(*args, **kwargs):
        return foreign + await real(*args, **kwargs)

    monkeypatch.setattr(retrieval, name, leaky)
    try:
        await _ask_a_and_check(QUESTIONS[path], monkeypatch)
    finally:
        _delete()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["exact", "semantic"])
async def test_mcp_tool_returns_only_the_requested_repo(path, tmp_path):
    """The agent searches through this tool, passing its own repo_id."""
    from mcp_server import query_codebase

    await _ingest_both(tmp_path)
    try:
        chunks = await query_codebase(QUESTIONS[path], repo_id=A, top_k=10)
        assert [c.citation for c in chunks] == ["app/server.py:1-2"]
    finally:
        _delete()
