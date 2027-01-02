from __future__ import annotations

from datetime import date

import pytest

from footnote_mcp.tools import read, research
from footnote_mcp.tools import search as tools_search


def test_web_search_formats_results(monkeypatch):
    monkeypatch.setattr(
        tools_search,
        "search_with_status",
        lambda query, num=10, lang="en", provider="auto", freshness="": ([
            {"title": "A", "url": "https://example.com/a", "snippet": "sa", "score": 1.0, "engines": ["x"]},
            {"title": "B", "url": "https://example.com/b", "snippet": "sb", "score": 0.5, "engines": ["y"]},
        ], {"x": "1 results", "y": "1 results"}),
    )

    result = tools_search.web_search("query", lang="en", num=2)

    assert result["query"] == "query"
    assert result["count"] == 2
    assert result["provider_status"] == {"x": "1 results", "y": "1 results"}
    assert result["results"][0] == {
        "title": "A",
        "url": "https://example.com/a",
        "source_type": {"url": "https://example.com/a", "host": "example.com", "source_type": "aggregator", "reasons": []},
        "snippet": "sa",
        "score": 1.0,
        "engines": ["x"],
    }


def test_web_deep_search_formats_sources(monkeypatch):
    monkeypatch.setattr(
        research,
        "ollama_json_call",
        lambda model: "model-json",
    )
    monkeypatch.setattr(
        research,
        "run_deep_research",
        lambda query, **kwargs: {
            "context": "context",
            "sources": [{"title": "Title", "url": "https://example.com"}],
            "context_length": 7,
            "source_count": 1,
            "answer_ready": True,
            "state": {"coverage": 1.0},
        },
    )

    result = research.web_deep_search("query", model="m", max_iterations=3, max_fetch=12)

    assert result["context"] == "context"
    assert result["source_count"] == 1
    assert result["sources"] == [{"title": "Title", "url": "https://example.com"}]
    assert result["answer_ready"] is True
    assert result["model"] == "m"


def test_select_discovery_sources_routes_by_intent():
    assert tools_search.select_discovery_sources("Who is the creator of this GitHub repository?") == [
        "web",
        "encyclopedia",
        "github",
    ]
    assert tools_search.select_discovery_sources("Find DOI papers about retrieval") == ["web", "papers"]
    assert tools_search.select_discovery_sources("archive https://example.com old version") == ["web", "archive"]
    assert tools_search.select_discovery_sources("anything", ["github", "papers"]) == ["github", "papers"]


def test_discover_sources_keeps_direct_url_without_search_result(monkeypatch):
    monkeypatch.setattr(
        tools_search,
        "web_search",
        lambda *args, **kwargs: {"results": [], "count": 0},
    )

    results, routed, errors = tools_search.discover_sources(
        "Read https://example.gov/report and identify the value",
        num=5,
    )

    assert routed == ["web"]
    assert errors == {}
    assert results == [{
        "title": "https://example.gov/report",
        "url": "https://example.gov/report",
        "snippet": "Direct source supplied in the research query.",
        "score": 1.0,
        "engines": ["direct"],
    }]


def test_web_read_fetches_extracts_classifies_and_caches(monkeypatch):
    cache = {}
    html = "<html><head><title>Page title</title></head><body><article>Hello source text.</article></body></html>"

    monkeypatch.setattr(read, "_read_cache", lambda url: cache.get(url))

    def fake_write_cache(url, payload):
        existing = cache.get(url, {})
        existing.update(payload)
        cache[url] = existing

    monkeypatch.setattr(read, "_write_cache", fake_write_cache)
    monkeypatch.setattr(read, "fetch_page", lambda url, lang="en": (url, html, date(2026, 5, 1), None))
    monkeypatch.setattr(read, "extract_content", lambda html, url=None: "Hello source text.")

    first = read.web_read("https://data.gov/page", use_cache=True)
    second = read.web_read("https://data.gov/page", use_cache=True)

    assert first["cached"] is False
    assert first["title"] == "Page title"
    assert first["text"] == "Hello source text."
    assert first["source_type"]["source_type"] == "official"
    assert second["cached"] is True
    assert second["text"] == "Hello source text."
    assert cache["https://data.gov/page"]["web_read"]["title"] == "Page title"


def test_web_read_bypasses_cache_when_requested(monkeypatch):
    calls = {"count": 0}
    cache = {"https://example.com": {"web_read": {"url": "https://example.com", "text": "cached"}}}

    monkeypatch.setattr(read, "_read_cache", lambda url: cache.get(url))
    monkeypatch.setattr(read, "_write_cache", lambda url, payload: None)

    def fake_fetch_page(url, lang="en"):
        calls["count"] += 1
        return url, "<html><title>Fresh</title></html>", None, None

    monkeypatch.setattr(read, "fetch_page", fake_fetch_page)
    monkeypatch.setattr(read, "extract_content", lambda html, url=None: "fresh")

    result = read.web_read("https://example.com", use_cache=False)

    assert result["cached"] is False
    assert result["text"] == "fresh"
    assert calls["count"] == 1


def test_web_read_returns_the_text_of_a_pdf_and_ignores_cached_bytes(monkeypatch):
    url = "https://example.com/files/Annual%20Report"
    raw = "%PDF-1.7\n1 0 obj\nstream"
    pages = [{"page": 1, "text": "The company signed four\nagreements. It was\nSeptember."}]
    monkeypatch.setattr(read, "_read_cache", lambda url: {"web_read": {"url": url, "text": raw}})
    monkeypatch.setattr(read, "_write_cache", lambda url, payload: None)
    monkeypatch.setattr(read, "fetch_page", lambda url, lang="en": (url, raw, None, None))
    monkeypatch.setattr(read, "web_parse_file", lambda url, **kwargs: {"pages": pages})

    result = read.web_read(url)

    assert result["text"] == "The company signed four agreements.\nIt was September."
    assert result["title"] == "Annual Report"
    assert result["cached"] is False


def test_web_read_reports_a_file_without_text(monkeypatch):
    monkeypatch.setattr(read, "_read_cache", lambda url: None)
    monkeypatch.setattr(read, "_write_cache", lambda url, payload: pytest.fail("nothing to cache"))
    monkeypatch.setattr(read, "fetch_page", lambda url, lang="en": (url, "%PDF-1.7 x", None, None))
    monkeypatch.setattr(read, "web_parse_file", lambda url, **kwargs: {"pages": []})

    assert read.web_read("https://example.com/scan")["error"] == "The file has no readable text"


def test_html_page_behind_a_pdf_address_is_read_as_a_page(monkeypatch):
    html = "<div><title>Viewer</title>Hello</div>"
    monkeypatch.setattr(read, "_read_cache", lambda url: None)
    monkeypatch.setattr(read, "_write_cache", lambda url, payload: None)
    monkeypatch.setattr(read, "fetch_page", lambda url, lang="en": (url, html, None, None))
    monkeypatch.setattr(read, "extract_content", lambda html, url=None: "Hello")

    assert read.web_read("https://example.com/report.pdf")["title"] == "Viewer"


def test_web_read_does_not_cache_error_and_empty(monkeypatch):
    writes = []
    monkeypatch.setattr(read, "_read_cache", lambda url: None)
    monkeypatch.setattr(read, "_write_cache", lambda url, payload: writes.append((url, payload)))

    monkeypatch.setattr(read, "fetch_page", lambda url, lang="en": (url, None, None, "HTTP 500"))
    error = read.web_read("https://example.com/error")
    assert error["error"] == "HTTP 500"
    assert writes == []

    monkeypatch.setattr(read, "fetch_page", lambda url, lang="en": (url, "", None, None))
    empty = read.web_read("https://example.com/empty")
    assert empty["error"] == "Empty response body"
    assert writes == []


def test_web_search_freshness(monkeypatch):
    def fake_search(query, **kwargs):
        assert kwargs["freshness"] == "week"
        return [], {}

    monkeypatch.setattr(tools_search, "search_with_status", fake_search)
    assert tools_search.web_search("news", freshness="week")["window"] == "week"


def test_news_falls_back_to_dated_pages_when_the_feed_is_empty(monkeypatch):
    asked = []
    row = {"title": "A", "url": "https://example.com/a", "snippet": "", "score": 1.0, "engines": ["ddg"]}

    def fake_search(query, provider, freshness, **kwargs):
        asked.append((provider, freshness))
        return ([], {"news": "no matching results"}) if provider == "news" else ([row], {"ddg": "1 results"})

    monkeypatch.setattr(tools_search, "search_with_status", fake_search)

    assert tools_search.news_search("q")["count"] == 1
    assert asked == [("news", "week"), ("auto", "week")]
