from __future__ import annotations

from urllib.parse import urlencode, urlparse

from bs4 import BeautifulSoup

from footnote_mcp.infrastructure import browser as scraper
from footnote_mcp.infrastructure.logging import log
from footnote_mcp.providers import common
from footnote_mcp.providers.common import (
    _cached_search,
    _prepare_source_results,
    _provider_on_cooldown,
    _search_fetch,
    _start_provider_cooldown,
)
from footnote_mcp.providers.merge import _normalize_url

_BRAVE_HOST = "https://search.brave.com"


def _resolve_brave_link(href, lang="en"):
    """Return the destination URL for a Brave result anchor.

    Brave wraps result links as ``/go/v1/<token>``; the interstitial page at that
    path names the destination in its "Continue to this site" anchor. Direct
    http(s) links are returned unchanged.
    """
    href = str(href or "").strip()
    if href.startswith("http"):
        return href
    if not href.startswith("/go/v1/"):
        return None
    try:
        resp = common._get(
            _BRAVE_HOST + href,
            lang,
            extra_headers={"Referer": _BRAVE_HOST + "/"},
            max_retries=0,
            timeout=10,
        )
    except Exception as exc:
        log.debug("[BRAVE] redirect probe failed: %s", exc)
        return None
    if getattr(resp, "status_code", None) != 200:
        return None
    soup = BeautifulSoup(resp.text, "html.parser")
    for anchor in (soup.select_one("a.destination[href]"), soup.select_one("a[href^='http']")):
        if not anchor:
            continue
        target = str(anchor.get("href", "")).strip()
        if target.startswith("http") and not (urlparse(target).hostname or "").endswith("brave.com"):
            return target
    return None


@_cached_search("brave")
def search_brave_scrape(query, num=None, lang="en", debug=False):
    """Scrape search.brave.com HTML (no API key needed)."""
    from footnote_mcp import config as core

    if num is None:
        num = core.NUM_PER_ENGINE

    if _provider_on_cooldown("brave"):
        return []

    url = f"https://search.brave.com/search?{urlencode({'q': query, 'source': 'web', 'spellcheck': '0'})}"
    if debug:
        log.debug("[BRAVE] %s", url)

    html, refusal = _search_fetch(
        "brave", url, lang, headers={"Referer": "https://search.brave.com/"}, debug=debug
    )
    if refusal is not None:
        _start_provider_cooldown("brave", refusal)
        return []
    if not html:
        return []

    if debug:
        with open("debug_brave.html", "w", encoding="utf-8") as handle:
            handle.write(html)
        log.debug("[BRAVE] %s bytes -> debug_brave.html", len(html))

    soup = BeautifulSoup(html, "html.parser")
    blocks = (soup.select("div.snippet[data-type='web']")
              or soup.select("div.snippet")
              or soup.select("#results .snippet"))

    results = []
    seen = set()

    for block in blocks:
        a = block.select_one("a[href]")
        if not a:
            continue

        title_el = (block.select_one(".title")
                    or block.select_one("div[class*='title']")
                    or a)
        title = title_el.get_text(" ", strip=True)
        if not title:
            continue

        link = _resolve_brave_link(str(a.get("href", "")), lang)
        if not link:
            continue
        host = urlparse(link).hostname or ""
        if not link.startswith("http") or host.endswith("brave.com"):
            continue
        norm = _normalize_url(link)
        if norm in seen:
            continue
        seen.add(norm)

        desc_el = (block.select_one(".generic-snippet .content")
                   or block.select_one(".snippet-description")
                   or block.select_one("div[class*='description']")
                   or block.select_one("div[class*='snippet-content']")
                   or block.select_one("p"))
        snippet = desc_el.get_text(" ", strip=True) if desc_el else ""

        results.append({"title": title, "url": link, "snippet": snippet})
        if len(results) >= num:
            break

    had_parsed_results = bool(results)
    results = _prepare_source_results(query, results, "brave")

    if not results and not had_parsed_results:
        blocked, reason = scraper.detect_block(200, html)
        if blocked:
            log.warning("[BRAVE] Blocked by anti-bot challenge for query %r (%s)", query, reason)
        else:
            log.warning("[BRAVE] Parser returned 0 results for query %r; search markup may have changed", query)

    if debug:
        log.debug("[BRAVE] %s results", len(results))
    return results[:num]
