"""Follow links from one page and read each page found."""

from __future__ import annotations

import mimetypes
from collections import deque
from urllib.parse import urldefrag, urljoin, urlsplit

from bs4 import BeautifulSoup

from footnote_mcp.extraction.html import extract_content
from footnote_mcp.infrastructure.browser import fetch
from footnote_mcp.infrastructure.fetch import fetch_page
from footnote_mcp.infrastructure.rate_limit import BLOCK_STATUSES

MAX_PAGES = 50
_MAX_PAGE_CHARS = 2000
_PAGE_TYPES = (None, "text/html", "application/xhtml+xml")


def _is_refusal(error: str) -> bool:
    return any(f"HTTP {status}" in error for status in BLOCK_STATUSES)


def _links(html: str, base_url: str, host: str | None) -> list[str]:
    """Pages that ``html`` links to; ``host`` keeps only that site."""
    targets = (
        urldefrag(urljoin(base_url, str(anchor["href"]))).url
        for anchor in BeautifulSoup(html, "html.parser").find_all("a", href=True)
    )
    return [
        url
        for url in dict.fromkeys(targets)
        if url.startswith(("http://", "https://"))
        and host in (None, urlsplit(url).hostname)
        and mimetypes.guess_type(urlsplit(url).path)[0] in _PAGE_TYPES
    ]


def _page(url: str, html: str, published: object) -> dict:
    title = BeautifulSoup(html, "html.parser").title
    text = extract_content(html, url=url) or ""
    return {
        "url": url,
        "title": title.get_text(strip=True) if title else "",
        "text": text[:_MAX_PAGE_CHARS],
        "text_length": len(text),
        **({"published": str(published)} if published else {}),
    }


def web_crawl(url: str, max_pages: int = 10, same_domain: bool = True, lang: str = "en") -> dict:
    """Read pages breadth-first. Stops at the first refusal, so as not to earn a ban."""
    start = urldefrag(url).url
    queue = deque([start])
    seen = {start}
    host: str | None = None
    pages: list[dict] = []
    stopped: dict[str, str] = {}
    while queue and len(pages) < min(max_pages, MAX_PAGES):
        current = queue.popleft()
        fetched = fetch(current, lang=lang, http_fn=fetch_page)
        html = fetched.get("html")
        if not html or fetched.get("blocked"):
            error = str(fetched.get("error") or "the site asks to confirm that the visitor is human")
            if not pages:
                return {"url": url, "error": error}
            pages.append({"url": current, "error": error})
            if html or _is_refusal(error):
                stopped = {"stopped_reason": f"{current} refused: {error}"}
                break
            continue
        final_url = fetched.get("final_url") or current
        host = host or urlsplit(final_url).hostname
        pages.append(_page(final_url, html, fetched.get("pub_date")))
        found = [link for link in _links(html, final_url, host if same_domain else None) if link not in seen]
        seen.update(found)
        queue.extend(found)
    return {"url": url, "count": len(pages), "pages": pages, "links_left": len(queue), **stopped}
