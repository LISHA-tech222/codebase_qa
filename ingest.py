"""
Full ingestion: walk a repo, chunk every .py file, embed each chunk,
insert into Postgres.

Step 0 (async rework): DB inserts go through async SQLAlchemy (db.py).
chunk_file() and embed_chunks() stay plain sync calls, called inline —
they're CPU-bound, not I/O-bound, so wrapping them in async buys
nothing (see build log / Step 0 decision entry for the full reasoning).
"""

import os
import re
import sys
from urllib.parse import urlparse

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from run_on_repo import find_source_files
from chunker import chunk_file
from embed import embed_chunks
from db import async_session


def repo_id_from_url(repo_url: str) -> str:
    """
    Stable id for a repository: "owner/name" for GitHub, "host/path" otherwise.
    The same repo gets the same id whatever the URL spelling (case, trailing
    slash, ".git", https or git@ form). Raises ValueError if there is no path.
    """
    url = repo_url.strip()
    scp_form = re.match(r"^[\w.-]+@([\w.-]+):(.+)$", url)
    if scp_form:
        host, path = scp_form.groups()
    else:
        parsed = urlparse(url)
        host, path = parsed.hostname or "", parsed.path

    path = path.strip("/")
    if path.lower().endswith(".git"):
        path = path[:-4]
    if not path:
        raise ValueError(f"Cannot derive a repository id from {repo_url!r}")

    host = host.lower()
    if host in ("github.com", "www.github.com"):
        return path.lower()
    return f"{host}/{path}" if host else path


async def ingest(repo_root: str, repo_id: str):
    inserted, updated, failed = 0, 0, 0

    async with async_session() as session:
        for path in find_source_files(repo_root):
            try:
                chunks = chunk_file(path)
            except Exception as e:
                failed += 1
                print(f"  PARSE FAIL {path}: {e}")
                continue

            if not chunks:
                continue

            # Store paths relative to the repo root, never the temp clone path.
            relative_path = os.path.relpath(path, repo_root).replace(os.sep, "/")
            for c in chunks:
                c.file_path = relative_path

            try:
                embeddings = embed_chunks(chunks)
            except Exception as e:
                failed += len(chunks)
                print(f"  EMBED FAIL {path}: {e}")
                continue

            for c, embedding in zip(chunks, embeddings):
                try:
                    result = await session.execute(
                        text("""
                            INSERT INTO chunks
                                (repo_id, file_path, symbol_name, symbol_type,
                                 start_line, end_line, docstring, content,
                                 is_trivial, embedding)
                            VALUES (:repo_id, :file_path, :symbol_name, :symbol_type,
                                    :start_line, :end_line, :docstring, :content,
                                    :is_trivial, :embedding)
                            ON CONFLICT ON CONSTRAINT uq_chunks_identity DO UPDATE SET
                                symbol_type = EXCLUDED.symbol_type,
                                end_line = EXCLUDED.end_line,
                                docstring = EXCLUDED.docstring,
                                content = EXCLUDED.content,
                                is_trivial = EXCLUDED.is_trivial,
                                embedding = EXCLUDED.embedding,
                                created_at = now()
                            RETURNING (xmax = 0) AS was_inserted
                        """),
                        {
                            "repo_id": repo_id,
                            "file_path": c.file_path,
                            "symbol_name": c.symbol_name,
                            "symbol_type": c.symbol_type,
                            "start_line": c.start_line,
                            "end_line": c.end_line,
                            "docstring": c.docstring,
                            "content": c.content,
                            "is_trivial": c.is_trivial,
                            "embedding": str(embedding),
                        },
                    )

                    if result.scalar_one():
                        inserted += 1
                    else:
                        updated += 1

                except IntegrityError as e:
                    await session.rollback()
                    failed += 1
                    print(f"  INSERT FAIL {path} :: {c.symbol_name}: {e}")
                    continue

        await session.commit()

    print(
        f"\nInserted: {inserted}, "
        f"updated: {updated}, "
        f"failed: {failed}"
    )


if __name__ == "__main__":
    import asyncio
    asyncio.run(ingest(sys.argv[1], sys.argv[2]))