from __future__ import annotations

import os

from curl_cffi import requests as http

from footnote_mcp.infrastructure.rate_limit import BLOCK_STATUSES
from footnote_mcp.infrastructure.tls import CA_VERIFY
from footnote_mcp.providers.common import (
    _prepare_source_results,
    _provider_on_cooldown,
    _refused,
)

_OLLAMA_MAX_RESULTS = 10
_OLLAMA_SNIPPET_CHARS = 500


def _normalize_api(items, engine):
    """Map provider results into the merged search shape, scored by rank."""
    out = []
    for rank, item in enumerate(items, 1):
        url = item.get("url", "")
        if not url:
            continue
        out.append({
            "title": (item.get("title") or "").strip(),
            "url": url,
            "snippet": (item.get("snippet") or "").strip(),
            "score": round(1.0 / rank, 3),
            "engines": [engine],
            **({"published": item["published"]} if item.get("published") else {}),
        })
    return out


_FRESHNESS_WINDOWS = {
    "day": "day", "d": "day",
    "week": "week", "w": "week",
    "month": "month", "m": "month",
    "year": "year", "y": "year",
}


def _freshness_window(freshness):
    """Normalize a recency window, or "" when the query is not time-boxed.

    One vocabulary for every provider: each maps it to its own parameter name, so a
    recency-filtered search is no longer stuck on the single engine that happened to
    implement it.
    """
    return _FRESHNESS_WINDOWS.get(str(freshness or "").strip().lower(), "")


def search_tavily(query, num=10, lang="en", freshness=""):
    key = os.getenv("TAVILY_API_KEY")
    if not key:
        return []
    if _provider_on_cooldown("tavily"):
        return []
    payload = {"query": query, "max_results": min(num, 20), "search_depth": "basic"}
    window = _freshness_window(freshness)
    if window:
        payload["time_range"] = window  # day | week | month | year
    resp = http.post(
        "https://api.tavily.com/search",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json=payload,
        timeout=20,
        verify=CA_VERIFY,
    )
    if resp.status_code != 200:
        if resp.status_code in BLOCK_STATUSES:
            raise _refused("tavily", resp)
        raise RuntimeError(f"tavily HTTP {resp.status_code}")
    results = resp.json().get("results", []) or []
    items = [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("content", ""),
              "published": r.get("published_date")} for r in results]
    return _prepare_source_results(query, _normalize_api(items, "tavily"), "tavily")


def search_brave(query, num=10, lang="en", freshness=""):
    key = os.getenv("BRAVE_API_KEY")
    if not key:
        return []
    if _provider_on_cooldown("brave"):
        return []
    params = {"q": query, "count": min(num, 20)}
    window = _freshness_window(freshness)
    if window:
        params["freshness"] = {"day": "pd", "week": "pw", "month": "pm", "year": "py"}[window]
    resp = http.get(
        "https://api.search.brave.com/res/v1/web/search",
        headers={"X-Subscription-Token": key, "Accept": "application/json"},
        params=params,
        timeout=20,
        verify=CA_VERIFY,
    )
    if resp.status_code != 200:
        if resp.status_code in BLOCK_STATUSES:
            raise _refused("brave", resp)
        raise RuntimeError(f"brave HTTP {resp.status_code}")
    results = (resp.json().get("web", {}) or {}).get("results", []) or []
    items = [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("description", ""),
              "published": r.get("page_age")} for r in results]
    return _prepare_source_results(query, _normalize_api(items, "brave"), "brave")


def search_ollama(query, num=10, lang="en", freshness=""):
    """Search through Ollama's hosted API, which is separate from a local daemon."""
    key = os.getenv("OLLAMA_API_KEY")
    if not key:
        return []
    if _provider_on_cooldown("ollama"):
        return []
    if _freshness_window(freshness):
        # The API has no date filter, and undated results must not pass for recent ones.
        return []
    resp = http.post(
        "https://ollama.com/api/web_search",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={"query": query, "max_results": max(1, min(num, _OLLAMA_MAX_RESULTS))},
        timeout=20,
        verify=CA_VERIFY,
    )
    if resp.status_code != 200:
        if resp.status_code in BLOCK_STATUSES:
            raise _refused("ollama", resp)
        raise RuntimeError(f"ollama HTTP {resp.status_code}")
    results = resp.json().get("results", []) or []
    items = [
        {
            "title": r.get("title", ""),
            "url": r.get("url", ""),
            "snippet": (r.get("content") or "")[:_OLLAMA_SNIPPET_CHARS],
        }
        for r in results
    ]
    return _prepare_source_results(query, _normalize_api(items, "ollama"), "ollama")


def _searxng_url() -> str:
    return (os.getenv("FOOTNOTE_SEARXNG_URL") or os.getenv("SEARXNG_URL") or "").strip().rstrip("/")


def search_searxng(query, num=10, lang="en"):
    """Search a configured SearXNG instance through its zero-key JSON API."""
    base_url = _searxng_url()
    if not base_url:
        return []
    if _provider_on_cooldown("searxng"):
        return []
    resp = http.get(
        f"{base_url}/search",
        params={
            "q": query,
            "format": "json",
            "language": lang,
            "categories": "general",
            "safesearch": 0,
        },
        timeout=20,
        verify=CA_VERIFY,
    )
    if resp.status_code != 200:
        if resp.status_code in BLOCK_STATUSES:
            raise _refused("searxng", resp)
        raise RuntimeError(f"searxng HTTP {resp.status_code}")
    try:
        results = resp.json().get("results", []) or []
    except Exception as exc:
        raise RuntimeError(f"searxng invalid JSON response: {exc}") from exc
    items = [
        {
            "title": result.get("title", ""),
            "url": result.get("url", ""),
            "snippet": result.get("content", ""),
            "published": result.get("publishedDate"),
        }
        for result in results[: max(1, min(num, 50))]
    ]
    return _prepare_source_results(query, _normalize_api(items, "searxng"), "searxng")
