"""
Minimal web server wrapping the ingestion + retrieval + generation
pipeline. This is what Render actually runs — without this, there's
nothing for Render to bind to a port and serve.
"""
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path


import os
import asyncio
import tempfile
import shutil

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from langfuse import observe

from ingest import ingest, repo_id_from_url
from retrieval import hybrid_search, list_repos
from generate import answer_question
from embed import embed_query
from validate_citations import order_sources

app = FastAPI(title="Codebase Q&A Assistant")
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


@app.get("/", response_class=HTMLResponse)
def home():
    return Path("templates/index.html").read_text(encoding="utf-8")


class IngestRequest(BaseModel):
    repo_url: str


@app.post("/ingest")
async def ingest_repo(req: IngestRequest):
    try:
        repo_id = repo_id_from_url(req.repo_url)
    except ValueError as e:
        raise HTTPException(400, str(e))

    tmp_dir = tempfile.mkdtemp()
    try:
        proc = await asyncio.create_subprocess_exec(
            "git", "clone", "--depth", "1", req.repo_url, tmp_dir,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
        except asyncio.TimeoutError:
            proc.kill()
            raise HTTPException(400, "git clone timed out after 120s")

        if proc.returncode != 0:
            raise HTTPException(400, f"git clone failed: {stderr.decode()}")

        await ingest(tmp_dir, repo_id)
        return {"status": "ingested", "repo_id": repo_id}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


@app.get("/repos")
async def repos():
    """repo_id, chunk_count and ingested_at (last ingest) for each repository."""
    return {"repos": await list_repos()}


class AskRequest(BaseModel):
    question: str
    repo_id: str | None = None  # required; as returned by /ingest and /repos
    top_k: int = 5
    provider: str = "groq"  # "groq", "bedrock", or "azure"

@app.post("/ask")
@observe()
async def ask(req: AskRequest):
    if not req.repo_id or not req.repo_id.strip():
        raise HTTPException(400, "repo_id is required. Pick one from GET /repos.")

    query_embedding = embed_query(req.question)
    results = await hybrid_search(
        req.question, query_embedding, repo_id=req.repo_id, top_k=req.top_k
    )

    if not results:
        return {
            "repo_id": req.repo_id,
            "answer": "No relevant code found for that question.",
            "sources": [],
            "cited_count": 0,
        }

    chunks = [
        {
            "file_path": r[1],
            "symbol_name": r[2],
            "start_line": r[4],
            "end_line": r[5],
            "content": r[7],
            "repo_id": r[8],
        }
        for r in results
    ]

    answer = await answer_question(
        req.question, chunks, provider=req.provider, repo_id=req.repo_id
    )
    sources, cited_count = order_sources(answer, chunks)
    return {
        "repo_id": req.repo_id,  # the page labels the answer with this
        "answer": answer,
        "sources": sources,  # the first cited_count are the ones the answer cites
        "cited_count": cited_count,
    }


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)