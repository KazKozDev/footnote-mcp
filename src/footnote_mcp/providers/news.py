"""Keyless news search through Bing's RSS feed, which dates every article."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs, urlencode, urlparse

from bs4 import BeautifulSoup

from footnote_mcp.providers.common import (
    _cached_search,
    _dedupe_source_results,
    _on_domain,
    _provider_on_cooldown,
    _refused,
    _search_fetch,
)

_ENDPOINT = "https://www.bing.com/news/search"
_FEED_SIZE = 50
_WINDOW_DAYS = {"day": 1, "week": 7, "month": 31, "year": 366}
# The feed has no filter for a year; the publication date is checked here in any case.
_FEED_INTERVALS = {"day": "7", "week": "8", "month": "9"}


def filter_recent(rows: list[dict], window: str) -> list[dict]:
    """Provider time filters are hints. Require a publication date on each hit."""
    if not window:
        return rows
    now = datetime.now(timezone.utc)
    oldest = now - timedelta(days=_WINDOW_DAYS[window])
    recent = []
    for row in rows:
        value = row.get("published")
        if not isinstance(value, str):
            continue
        try:
            published = datetime.fromisoformat(value.strip())
        except ValueError:
            try:
                published = parsedate_to_datetime(value)
            except (TypeError, ValueError, OverflowError):
                continue
        if published.tzinfo is None:
            published = published.replace(tzinfo=timezone.utc)
        if oldest <= published <= now:
            recent.append(row)
    return recent


def _article_url(link: str) -> str:
    """The publisher's address, which the feed hides inside a tracking link."""
    if not _on_domain(link, "bing.com"):
        return link
    return parse_qs(urlparse(link).query).get("url", [""])[0]


def _published(item) -> datetime | None:
    try:
        moment = parsedate_to_datetime(item.pubDate.get_text(strip=True))
    except (AttributeError, TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _parse_feed(xml: str, oldest: datetime) -> list[dict]:
    results = []
    for item in BeautifulSoup(xml, "xml").find_all("item"):
        published = _published(item)
        url = _article_url(item.link.get_text(strip=True) if item.link else "")
        if published is None or published < oldest or not url.startswith("http"):
            continue
        results.append({
            "title": item.title.get_text(" ", strip=True) if item.title else "",
            "url": url,
            "snippet": item.description.get_text(" ", strip=True) if item.description else "",
            "published": published.isoformat(),
        })
    return results


@_cached_search("news")
def search_news(query: str, num: int = 10, lang: str = "en", freshness: str = "week") -> list[dict]:
    """Articles published within ``freshness``: day, week, month or year."""
    if _provider_on_cooldown("news"):
        return []
    params = {"q": query, "format": "rss", "setlang": lang, "count": _FEED_SIZE}
    if freshness in _FEED_INTERVALS:
        params["qft"] = f'interval="{_FEED_INTERVALS[freshness]}"'
    xml, refusal = _search_fetch("news", f"{_ENDPOINT}?{urlencode(params)}", lang)
    if refusal is not None:
        raise _refused("news", refusal)
    if not xml:
        return []
    oldest = datetime.now(timezone.utc) - timedelta(days=_WINDOW_DAYS[freshness])
    return _dedupe_source_results(_parse_feed(xml, oldest))[:num]
