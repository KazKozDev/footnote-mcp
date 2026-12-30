"""Defects found by running every tool against live sites."""

from bs4 import BeautifulSoup

from footnote_mcp.extraction import files
from footnote_mcp.extraction.tables import _html_tables
from footnote_mcp.infrastructure.browser import detect_block
from footnote_mcp.providers.common import _element_text
from footnote_mcp.research import pipeline
from footnote_mcp.research.evidence import _direct_answer
from footnote_mcp.tools import research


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


def test_deep_search_without_a_model_hands_passages_to_the_caller(monkeypatch):
    monkeypatch.setattr(research, "ollama_json_call", lambda model: None)
    monkeypatch.setattr(
        research, "discover_sources",
        lambda query, **kwargs: ([{"title": query, "url": f"https://example.com/{query[:5]}", "snippet": query}], ["web"], {}),
    )
    monkeypatch.setattr(
        pipeline, "_fetch_documents",
        lambda documents, **kwargs: [
            {**item, "success": True, "text": f"Source text about {item['title']} with enough words to keep."}
            for item in documents
        ],
    )

    result = research.web_deep_search("Compare Paris and Tokyo", queries=["Paris population", "Tokyo population"])

    assert result["state"]["queries"] == ["Paris population", "Tokyo population"]
    assert {(p["query"], p["url"]) for p in result["passages"]} == {
        ("Paris population", "https://example.com/Paris"), ("Tokyo population", "https://example.com/Tokyo"),
    }
    assert not result["answer_ready"] and "verify_claim" in result["next_step"]


def test_captcha_word_in_a_full_article_is_not_a_block():
    script = '<script>{"wgConfirmEditCaptcha":"hcaptcha"}</script>'

    assert detect_block(200, f"<html>{script}<p>{'Readable article text. ' * 100}</p></html>") == (False, "")
    assert detect_block(200, f"<html>{script}<p>Verify you are human</p></html>") == (True, "challenge_or_captcha")
