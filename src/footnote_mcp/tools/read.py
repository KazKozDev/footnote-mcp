"""Page reading, source classification and caching."""

from bs4 import BeautifulSoup

from footnote_mcp import config as core
from footnote_mcp.extraction.html import extract_content
from footnote_mcp.infrastructure.browser import fetch as scrape_fetch
from footnote_mcp.infrastructure.cache import _read_cache, _write_cache
from footnote_mcp.infrastructure.fetch import fetch_page
from footnote_mcp.verification.classify import classify_source


def web_read(url: str, lang: str = "en", use_cache: bool = True) -> dict:
    """Fetch a single page and extract text content."""
    cached = _read_cache(url) if use_cache else None
    if cached and cached.get("web_read"):
        result = dict(cached["web_read"])
        result["cached"] = True
        return result

    # Escalation ladder: http → proxy → browser → external (see infrastructure/browser.py).
    # fetch_page stays the injected tier-1 fetcher so callers/tests can stub it.
    res = scrape_fetch(url, lang=lang, http_fn=fetch_page)
    html = res.get("html")
    pub_date = res.get("pub_date")
    if not html:
        error = res.get("error") or "Empty response body"
        # A failed fetch is transient (TLS, rate limit, blocked tier); caching it
        # forever would make one bad attempt poison every later read of this URL.
        return {
            "url": url,
            "error": error,
            "source_type": classify_source(url, text_sample=error),
            "fetch_tier": res.get("tier"),
            "scrape_tiers": res.get("tiers_tried"),
        }

    fetched_url = res.get("final_url") or url
    text = extract_content(html, url=fetched_url)
    title = ""
    soup = BeautifulSoup(html, "html.parser")
    title_tag = soup.find("title")
    if title_tag:
        title = title_tag.get_text(strip=True)
    source_type = classify_source(url, text_sample=(text or "")[:1000])
    result = {
        "url": url,
        "title": title,
        "text": text[: core.MAX_CONTENT_CHARS] if text else "",
        "pub_date": str(pub_date) if pub_date else None,
        "text_length": len(text) if text else 0,
        "source_type": source_type,
        "fetch_tier": res.get("tier"),
        "scrape_tiers": res.get("tiers_tried"),
        "cached": False,
    }
    _write_cache(url, {"web_read": result, "source_quality": source_type, "last_seen": result["pub_date"]})
    return result
