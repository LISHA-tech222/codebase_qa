"""Order of the sources /ask returns, and the not-found case."""

import pytest
from fastapi.testclient import TestClient

import app as app_module
from validate_citations import is_test_file, order_sources


def _chunk(path, start=1, end=5):
    return {"file_path": path, "start_line": start, "end_line": end}


CHUNKS = [
    _chunk("tests/test_a.py"),
    _chunk("a.py"),
    _chunk("b.py"),
    _chunk("c.py"),
]


def test_cited_first_in_citation_order_then_others_with_tests_last():
    answer = "C [c.py:1-5], then A [a.py:1-5], C again [c.py:1-5]."
    assert order_sources(answer, CHUNKS) == (
        ["c.py:1-5", "a.py:1-5", "b.py:1-5", "tests/test_a.py:1-5"], 2)


def test_a_cited_test_file_keeps_its_citation_position():
    answer = "[tests/test_a.py:1-5] [b.py:1-5]"
    sources, cited = order_sources(answer, CHUNKS)
    assert sources[:cited] == ["tests/test_a.py:1-5", "b.py:1-5"]


def test_no_citations_means_nothing_is_cited():
    assert order_sources("The snippets do not contain that.", CHUNKS) == (
        ["a.py:1-5", "b.py:1-5", "c.py:1-5", "tests/test_a.py:1-5"], 0)


@pytest.mark.parametrize("path,expected", [
    ("tests/helpers.py", True),
    ("pkg/test/x.py", True),
    ("test_x.py", True),
    ("pkg/x_test.py", True),
    ("conftest.py", True),
    ("web/__tests__/x.js", True),
    ("web/x.spec.js", True),
    ("web/x.test.js", True),
    ("src/testing.py", False),
    ("src/contest.py", False),
    ("latest/x.py", False),
])
def test_is_test_file(path, expected):
    assert is_test_file(path) is expected


@pytest.mark.parametrize("answer,expected_cited", [
    ("The provided chunks do not say how that works.", 0),
    ("It does X [b.py:1-5].", 1),
])
def test_ask_reports_how_many_sources_were_cited(monkeypatch, answer, expected_cited):
    rows = [(i, path, "f", "function", 1, 5, None, "code", "r")
            for i, path in enumerate(["a.py", "b.py"])]

    async def fake_search(*args, **kwargs):
        return rows

    async def fake_answer(*args, **kwargs):
        return answer

    monkeypatch.setattr(app_module, "hybrid_search", fake_search)
    monkeypatch.setattr(app_module, "answer_question", fake_answer)
    monkeypatch.setattr(app_module, "embed_query", lambda q: [0.0])

    body = TestClient(app_module.app).post("/ask", json={"question": "q", "repo_id": "r"}).json()
    assert body["cited_count"] == expected_cited
    assert sorted(body["sources"]) == ["a.py:1-5", "b.py:1-5"]
    if expected_cited:
        assert body["sources"][0] == "b.py:1-5"


def test_the_rendering_script_is_served():
    response = TestClient(app_module.app).get("/static/answer.js")
    assert response.status_code == 200
    assert "renderAnswer" in response.text
