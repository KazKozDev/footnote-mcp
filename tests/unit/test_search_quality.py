from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from footnote_mcp.infrastructure import http_cache
from footnote_mcp.infrastructure.urls import document_key
from footnote_mcp.providers import academic, duckduckgo, router
from footnote_mcp.tools import read
from footnote_mcp.verification.classify import classify_source


def test_challenge_is_never_a_cached_read(monkeypatch):
    url = "https://museum.example/"
    html = "<html>Verify you are human</html>"
    monkeypatch.setenv("FOOTNOTE_HTTP_CACHE", "1")
    response = type("Response", (), {"text": html, "headers": {"ETag": "test"}})
    monkeypatch.setattr(read, "fetch_page", lambda url, lang: (url, html, None, None))
    old = {"text": "verification", "scrape_tiers": [{"reason": "challenge_or_captcha"}]}
    monkeypatch.setattr(read, "_read_cache", lambda url: {"read_options": [2, "en"], "web_read": old})
    writes = []
    monkeypatch.setattr(read, "_write_cache", lambda *args: writes.append(args))
    result = read.web_read(url)
    assert "challenge_or_captcha" in result["error"]
    assert "text" not in result and not writes
    assert not http_cache.store(url, response)


def test_paper_title_wins_before_auto_limit(monkeypatch):
    calls = []

    def fetch(url, timeout):
        calls.append(parse_qs(urlsplit(url).query)["search_query"][0])
        return (b"<feed><entry><title>More attention</title><id>a</id></entry>"
                b"<entry><title>Attention Is All You Need</title><id>b</id></entry></feed>", "", None)

    monkeypatch.setattr(academic, "_fetch_bytes", fetch)
    monkeypatch.setattr(academic, "_crossref_search", lambda *a: {"results": [{"title": "Related", "url": "c"}]})
    for query in ('Attention Is All You Need', '"Attention Is All You Need"'):
        assert academic.papers_search(query, num=1)["results"][0]["url"] == "b"
    assert len(calls) == 2
    assert all('ti:"Attention Is All You Need"' in q for q in calls)


def test_source_hosts():
    assert classify_source("https://docs.python.org/3/")["source_type"] == "official"
    assert classify_source("https://arxiv.org/abs/123")["source_type"] == "paper"
    for host in ("docs.python.org.example", "notarxiv.org"):
        assert classify_source("https://" + host)["source_type"] == "aggregator"


def test_recent_excludes_unverified_dates_before_limit(monkeypatch):
    now = datetime.now(timezone.utc)
    dates = [None, "bad", (now - timedelta(days=8)).isoformat(), (now + timedelta(days=1)).isoformat(),
             (now - timedelta(days=2)).date().isoformat()]
    rows = [{"title": "news", "url": f"https://example.org/{i}", "snippet": "", "published": date}
            for i, date in enumerate(dates)]
    monkeypatch.setattr(router, "search_brave", lambda *a, **k: rows)
    assert router.search("news", num=1, provider="brave", freshness="week")[0]["url"].endswith("/4")
    assert len(router.search("news", provider="brave")) == 5


def test_highlight_does_not_change_document():
    url = "https://docs.python.org/3/library/re.html?id=1"
    assert document_key(url) == document_key(url + "&highlight=compile")
    assert document_key(url) != document_key(url.replace("id=1", "id=2"))


def test_free_search_requires_a_date_even_when_ddg_filters(monkeypatch):
    stamp = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
    html = f"""
    <div class="result"><a class="result__a" href="https://example.org/">Python</a></div>
    <div class="result"><a class="result__a" href="https://example.org/item">Python</a>
    <div class="result__extras__url"><span>{stamp}</span></div></div>
    """
    monkeypatch.setattr(duckduckgo, "_search_fetch", lambda *a, **k: (html, None))
    monkeypatch.setattr(router, "_searxng_url", lambda: "")
    monkeypatch.setattr(router, "search_news", lambda *a: [])
    rows = router.search("Python", provider="scrape", freshness="week")
    assert [(r["url"], r["published"]) for r in rows] == [("https://example.org/item", stamp)]
