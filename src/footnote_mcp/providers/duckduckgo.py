from __future__ import annotations

from urllib.parse import parse_qs, quote_plus, urlparse

from bs4 import BeautifulSoup

from footnote_mcp.infrastructure.logging import log
from footnote_mcp.providers.common import (
    _cached_search,
    _element_text,
    _on_domain,
    _prepare_source_results,
    _provider_on_cooldown,
    _refused,
    _search_fetch,
)
from footnote_mcp.providers.merge import _normalize_url


def _ddg_extract_real_url(href):
    if "uddg=" in href and _on_domain(href, "duckduckgo.com"):
        parsed = parse_qs(urlparse(href).query)
        if "uddg" in parsed:
            return parsed["uddg"][0]
    return href


# Requests to the search endpoints are made to look like a submission from the
# DuckDuckGo home page rather than a URL typed into the address bar, which is
# what a bare Sec-Fetch-Site: none says.
_DDG_FORM_HEADERS = {
    "Referer": "https://duckduckgo.com/",
    "Origin": "https://duckduckgo.com",
    "Sec-Fetch-Site": "same-site",
    "Sec-Fetch-Mode": "navigate",
}

# Tried in order. Measured: the two hosts share one rate-limit budget — a lite
# request sent immediately after html refuses comes back 202 as well — so lite
# is NOT a way around a block, and a refusal must not be retried against it.
# It is kept only as a second shot when html fails some other way: a 5xx, a
# transport error, or markup that stops parsing.
_DDG_ENDPOINTS = (
    ("html", "https://html.duckduckgo.com/html/?q={q}"),
    ("lite", "https://lite.duckduckgo.com/lite/?q={q}"),
)


def _parse_ddg_lite(soup, add, num, results):
    """The lite endpoint is a bare table: one <tr> per link, snippet in a
    following cell that holds no link of its own."""
    for row in soup.select("tr"):
        a = row.find("a", href=True)
        if not a:
            continue
        title = _element_text(a)
        if not title:
            continue
        snippet_cells = [_element_text(td) for td in row.find_all("td") if not td.find("a")]
        add(title, a["href"], " ".join(part for part in snippet_cells if part).strip())
        if len(results) >= num:
            break


@_cached_search("ddg")
def search_ddg(query, num=None, lang="en", debug=False, df=""):
    from footnote_mcp import config as core

    if num is None:
        num = core.NUM_PER_ENGINE

    if _provider_on_cooldown("ddg"):
        return []

    # df = DuckDuckGo freshness filter: d (day), w (week), m (month), y (year).
    suffix = f"&df={df}" if df in ("d", "w", "m", "y") else ""

    results = []
    seen = set()
    rate_limited = None

    def _add(title, link, snippet="", published=""):
        link = _ddg_extract_real_url(link)
        if not title or not link.startswith("http"):
            return
        if _on_domain(link, "duckduckgo.com"):
            return
        norm = _normalize_url(link)
        if norm in seen:
            return
        seen.add(norm)
        row = {"title": title, "url": link, "snippet": snippet}
        if published:
            row["published"] = published
        results.append(row)

    for tag, template in _DDG_ENDPOINTS:
        if results:
            break
        url = template.format(q=quote_plus(query)) + suffix
        if debug:
            log.debug("[DDG/%s] %s", tag, url)

        html, refusal = _search_fetch(f"ddg/{tag}", url, lang, headers=_DDG_FORM_HEADERS, debug=debug)

        if refusal is not None:
            # Shared budget across the two hosts, and every tier has already
            # been tried. Poking the other endpoint would only collect a second
            # refusal from a provider that has said no. Stop here.
            rate_limited = refusal
            break
        if not html:
            continue

        if debug:
            with open(f"debug_ddg_{tag}.html", "w", encoding="utf-8") as handle:
                handle.write(html)
            log.debug("[DDG/%s] %s bytes", tag, len(html))

        soup = BeautifulSoup(html, "html.parser")
        if tag == "lite":
            _parse_ddg_lite(soup, _add, num, results)
        else:
            for div in soup.select("div.result, div.web-result"):
                a = div.select_one("a.result__a")
                if not a:
                    continue
                sn = div.select_one("a.result__snippet, div.result__snippet")
                date = div.select_one("time[datetime], .result__extras__url > span")
                published = str(date.get("datetime") or _element_text(date)) if date else ""
                _add(_element_text(a), a.get("href", ""), _element_text(sn) if sn else "", published)
                if len(results) >= num:
                    break

            if not results:
                for a in soup.select("a.result__a[href], h2 a[href], a[href]"):
                    _add(a.get_text(" ", strip=True), a.get("href", ""))
                    if len(results) >= num:
                        break

    if not results and rate_limited is not None:
        raise _refused("ddg", rate_limited)

    had_parsed_results = bool(results)
    results = _prepare_source_results(query, results, "ddg")

    if not results and not had_parsed_results:
        log.warning("[DDG] Parser returned 0 results for query %r; search markup may have changed", query)

    if debug:
        log.debug("[DDG] %s results", len(results))
    return results[:num]
