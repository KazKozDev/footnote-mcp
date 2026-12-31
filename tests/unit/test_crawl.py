"""Crawling a site from one page."""

from footnote_mcp.tools import crawl


def _site(monkeypatch, pages):
    asked = []

    def fake_fetch(url, **kwargs):
        asked.append(url)
        page = pages[url]
        if page.startswith("HTTP"):
            return {"html": None, "error": page, "blocked": True, "final_url": url}
        return {"html": page, "blocked": False, "final_url": url}

    monkeypatch.setattr(crawl, "fetch", fake_fetch)
    return asked


def test_crawl_stays_on_the_site_and_skips_files_and_repeats(monkeypatch):
    asked = _site(monkeypatch, {
        "https://a.org/": '<a href="/b#x">b</a><a href="/b">b</a><a href="/f.zip">f</a><a href="https://c.org/">c</a>',
        "https://a.org/b": '<title>B</title><a href="/">home</a>',
    })
    result = crawl.web_crawl("https://a.org/")
    assert asked == ["https://a.org/", "https://a.org/b"]
    assert [page["title"] for page in result["pages"]] == ["", "B"]


def test_crawl_goes_past_a_missing_page_but_stops_when_refused(monkeypatch):
    asked = _site(monkeypatch, {
        "https://a.org/": '<a href="/gone">1</a><a href="/no">2</a><a href="/never">3</a>',
        "https://a.org/gone": "HTTP 404",
        "https://a.org/no": "HTTP 429",
    })
    result = crawl.web_crawl("https://a.org/")
    assert asked[-1] == "https://a.org/no"
    assert "HTTP 429" in result["stopped_reason"]


def test_crawl_reports_an_unreadable_start_page(monkeypatch):
    _site(monkeypatch, {"https://a.org/": "HTTP 404"})
    assert crawl.web_crawl("https://a.org/")["error"] == "HTTP 404"
