"""
Runs static/answer.js, the page's rendering code, in Node.

This covers the HTML those functions return. It does not load the page, so it
cannot tell whether templates/index.html calls them or how the result looks.
"""

import json
import os
import shutil
import subprocess

import pytest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "answer.js")
NODE = shutil.which("node")


def _call(function, *args):
    if NODE is None:
        if os.environ.get("CI"):
            pytest.fail("node is required in CI")
        pytest.skip("node is not installed")
    program = (
        "const api = require(process.argv[1]);"
        "const [name, args] = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
        "process.stdout.write(JSON.stringify(api[name](...args)));"
    )
    result = subprocess.run(
        [NODE, "-e", program, SCRIPT], input=json.dumps([function, list(args)]),
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return json.loads(result.stdout)


SOURCES = ["src/evaluate.py:1-27", "src/train.py:3-9", "tests/test_train.py:1-4"]


def test_inline_code_and_bold_are_formatted():
    html = _call("renderAnswer", "Call `load_data()` for **the split**.", [], 0)
    assert html == "Call <code>load_data()</code> for <strong>the split</strong>."


def test_asterisks_inside_code_stay_literal():
    html = _call("renderAnswer", "`f(**kwargs)` and `g(**more)`", [], 0)
    assert html == "<code>f(**kwargs)</code> and <code>g(**more)</code>"


def test_bold_can_contain_code():
    html = _call("renderAnswer", "**uses `x`**", [], 0)
    assert html == "<strong>uses <code>x</code></strong>"


def test_fenced_block_is_preformatted():
    html = _call("renderAnswer", "```python\na = `1` ** 2\n```", [], 0)
    assert html == "<pre><code>a = `1` ** 2\n</code></pre>"


@pytest.mark.parametrize("text", [
    "<img src=x onerror=alert(1)>",
    "`<script>alert(1)</script>`",
    "**<b onmouseover=alert(1)>**",
    "```\n</code></pre><script>alert(1)</script>\n```",
])
def test_markup_in_an_answer_is_escaped(text):
    html = _call("renderAnswer", text, [], 0)
    for tag in ("<img", "<script", "<b "):
        assert tag not in html
    assert "&lt;" in html


def test_markup_in_a_file_path_is_escaped():
    path = '<img src=x onerror=alert(1)>".py:1-2'
    answer = _call("renderAnswer", f"See [{path}].", [path], 1)
    sources = _call("renderSources", [path], 1)["html"]
    assert "<img" not in answer and "<img" not in sources
    assert 'title="&lt;img src=x onerror=alert(1)&gt;&quot;.py:1-2"' in answer


def test_citation_tags_become_numbered_links():
    html = _call("renderAnswer", "A [src/evaluate.py:1-27] B `[src/train.py:3-9]`", SOURCES, 2)
    assert "[src" not in html and "<code>" not in html
    assert 'href="#source-1" title="src/evaluate.py:1-27">1</a>' in html
    assert 'href="#source-2" title="src/train.py:3-9">2</a>' in html


def test_a_tag_with_no_matching_source_is_left_as_text():
    assert _call("renderAnswer", "x [other.py:1-2]", SOURCES, 2) == "x [other.py:1-2]"


def test_nothing_cited_is_not_presented_as_sources():
    result = _call("renderSources", SOURCES, 0)
    assert result["title"] == "Retrieved chunks (not cited)"
    assert 'id="source-' not in result["html"]


def test_cited_sources_are_numbered_and_the_rest_marked():
    result = _call("renderSources", SOURCES, 1)
    assert result["title"] == "Sources"
    cited, others = result["html"].split("Also retrieved, not cited")
    assert 'id="source-1"' in cited and "src/evaluate.py" in cited
    assert "src/train.py" in others and 'id="source-' not in others
