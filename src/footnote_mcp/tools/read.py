"""Page reading, source classification and caching."""

from urllib.parse import unquote, urlparse

from bs4 import BeautifulSoup

from footnote_mcp import config as core
from footnote_mcp.extraction.files import _parse_document, file_text, is_binary_file, web_parse_file
from footnote_mcp.extraction.html import extract_content
from footnote_mcp.infrastructure.browser import fetch as scrape_fetch
from footnote_mcp.infrastructure.cache import _read_cache, _write_cache
from footnote_mcp.infrastructure.fetch import fetch_document as fetch_page
from footnote_mcp.verification.classify import classify_source


def _window(result: dict, offset: int) -> dict:
    text = result["text"]
    end = offset + core.MAX_CONTENT_CHARS
    window = {**result, "text": text[offset:end]}
    if end < len(text):
        window["next_offset"] = end
    return window


def web_read(url: str, lang: str = "en", use_cache: bool = True, offset: int = 0) -> dict:
    """Fetch a single page and extract text content."""
    cached = _read_cache(url) if use_cache else None
    if cached and cached.get("web_read") and cached.get("read_options") == [2, lang]:
        page = cached["web_read"]
        # Older versions cached failed challenges. Keep successful fallback reads.
        tiers = page.get("scrape_tiers") or []
        if not tiers or tiers[-1].get("reason") == "ok":
            return _window({**page, "cached": True}, offset)

    # Escalation ladder: http → proxy → browser → external (see infrastructure/browser.py).
    # fetch_page stays the injected tier-1 fetcher so callers/tests can stub it.
    res = scrape_fetch(url, lang=lang, http_fn=fetch_page)
    html = res.get("html")
    pub_date = res.get("pub_date")
    document = res.get("file")
    if res.get("blocked") or (not document and not html):
        error = res.get("error") or ("Blocked page" if html else "Empty response body")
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
    if document or is_binary_file("", html):
        if document:
            parsed = _parse_document(fetched_url, document.data, document.content_type, lang, max_rows=200)
        else:
            parsed = web_parse_file(fetched_url, lang=lang, use_cache=use_cache)
        text = file_text(parsed)
        if not text:
            return {"url": url, "error": parsed.get("error") or "The file has no readable text",
                    "source_type": classify_source(url), "fetch_tier": res.get("tier"),
                    "scrape_tiers": res.get("tiers_tried")}
        title = unquote(urlparse(fetched_url).path.rsplit("/", 1)[-1])
    else:
        text = extract_content(html, url=fetched_url)
        title_tag = BeautifulSoup(html, "html.parser").find("title")
        title = title_tag.get_text(strip=True) if title_tag else ""
    source_type = classify_source(url, text_sample=(text or "")[:1000])
    result = {
        "url": url,
        "title": title,
        "text": text or "",
        "pub_date": str(pub_date) if pub_date else None,
        "text_length": len(text) if text else 0,
        "source_type": source_type,
        "fetch_tier": res.get("tier"),
        "scrape_tiers": res.get("tiers_tried"),
        "cached": False,
    }
    _write_cache(url, {
        "read_options": [2, lang], "web_read": result,
        "source_quality": source_type, "last_seen": result["pub_date"],
    })
    return _window(result, offset)
