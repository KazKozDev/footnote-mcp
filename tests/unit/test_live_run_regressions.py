"""Defects found by running every tool against live sites."""

from bs4 import BeautifulSoup

from footnote_mcp.extraction import files
from footnote_mcp.extraction.tables import _html_tables
from footnote_mcp.providers.common import _element_text
from footnote_mcp.research.evidence import _direct_answer


def test_empty_tables_do_not_use_up_the_limit():
    html = "<table><tr><td>Legend</td></tr></table><table><tr><th>A</th></tr><tr><td>1</td></tr></table>"

    tables = _html_tables(BeautifulSoup(html, "html.parser"), max_tables=1, max_rows=5)

    assert [(t["table_index"], t["rows"]) for t in tables] == [(2, [{"A": "1"}])]


def test_highlighted_words_keep_their_spaces():
    link = BeautifulSoup("<a>Release <b>date</b>: <b>Python</b> 3.14</a>", "html.parser").a

    assert _element_text(link) == "Release date: Python 3.14"


def test_connection_failure_is_explained(monkeypatch):
    def fail(*args, **kwargs):
        raise ConnectionError("connection closed")

    monkeypatch.setattr(files, "_get", fail)

    assert "connection closed" in files.web_extract("https://example.com/a.csv", use_cache=False)["error"]


def test_definition_may_end_with_a_descriptive_clause():
    question = "What is the capital of Australia?"

    described = _direct_answer(question, {"text": "The capital of Australia is Canberra, located in the southeast."})
    listed = _direct_answer(question, {"text": "The capital of Australia is Canberra, Sydney and Perth."})

    assert described and described[1] == "Canberra"
    assert listed is None
