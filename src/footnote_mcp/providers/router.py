from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from footnote_mcp.infrastructure.logging import log
from footnote_mcp.providers.api import (
    _freshness_window,
    _searxng_url,
    search_brave,
    search_google,
    search_ollama,
    search_searxng,
    search_tavily,
)
from footnote_mcp.providers.bing import search_bing
from footnote_mcp.providers.brave import search_brave_scrape
from footnote_mcp.providers.common import (
    _GENERIC_SEARCH_TERMS,
    _prepare_source_results,
    _provider_on_cooldown,
    _search_terms,
)
from footnote_mcp.providers.discovery import search_marginalia, search_wiby
from footnote_mcp.providers.duckduckgo import search_ddg
from footnote_mcp.providers.merge import _merge_engine_results, _normalize_url


def _direct_providers():
    return {
        "searxng": search_searxng,
        "tavily": search_tavily,
        "brave": search_brave,
        "google": search_google,
        "ollama": search_ollama,
        "wiby": search_wiby,
        "marginalia": search_marginalia,
    }


def _provider_order(provider):
    """Decide which keyed providers to try, in priority order.

    auto / auto+marginalia: configured SearXNG, then every provider that has its key set.
    A specific name forces just that provider. 'scrape' skips configured providers.
    Zero-key Bing/DDG/Brave/Wiby discovery is always the final fallback.
    Marginalia remains available only as an explicit provider because its shared
    public endpoint can be too slow for the default latency-sensitive path.
    """
    provider = (provider or "auto").lower()
    keyed = {
        "searxng": bool(_searxng_url()),
        "tavily": bool(os.getenv("TAVILY_API_KEY")),
        "brave": bool(os.getenv("BRAVE_API_KEY")),
        "google": bool(os.getenv("GOOGLE_API_KEY") and os.getenv("GOOGLE_CSE_ID")),
        "ollama": bool(os.getenv("OLLAMA_API_KEY")),
    }
    if provider in _direct_providers():
        return [provider]
    if provider == "scrape":
        return []
    return [name for name in ("searxng", "tavily", "brave", "google", "ollama") if keyed[name]]


# Providers with a per-account quota or bill. A metered quota is a finite resource shared by every
# question, so calls rotate through them instead of draining the first one listed.
_METERED_PROVIDERS = ("tavily", "brave", "google", "ollama")
_metered_cursor = 0
_metered_cursor_lock = threading.Lock()


def _metered_pool():
    """Configured metered providers that are not currently resting."""
    keyed = {
        "tavily": bool(os.getenv("TAVILY_API_KEY")),
        "brave": bool(os.getenv("BRAVE_API_KEY")),
        "google": bool(os.getenv("GOOGLE_API_KEY") and os.getenv("GOOGLE_CSE_ID")),
        "ollama": bool(os.getenv("OLLAMA_API_KEY")),
    }
    return [name for name in _METERED_PROVIDERS if keyed[name] and not _provider_on_cooldown(name)]


def _next_metered_provider(skip=()):
    """Next metered provider in round-robin order, or None when none is available."""
    global _metered_cursor
    pool = [name for name in _metered_pool() if name not in skip]
    if not pool:
        return None
    with _metered_cursor_lock:
        name = pool[_metered_cursor % len(pool)]
        _metered_cursor += 1
    return name


def _min_free_results():
    """Strong free results below which spending a metered call is worth it."""
    try:
        return max(0, int(os.getenv("FOOTNOTE_MIN_FREE_RESULTS", "3")))
    except ValueError:
        return 3


def _strong_match_count(query, engine_results):
    """Free results that actually look like answers, not merely on-topic pages.

    The per-provider relevance filter is deliberately permissive — one distinctive
    term is enough to survive it. Counting by that bar makes a page like
    "Geography of Spain" look like a hit for "Spain events August 2026" and keeps a
    metered provider that would have answered properly from ever being asked. A
    strong match covers at least half of the distinctive query terms.
    """
    query_terms = _search_terms(query)
    distinctive = query_terms - _GENERIC_SEARCH_TERMS or query_terms
    if not distinctive:
        return sum(len(results) for results in engine_results.values())

    needed = 1 if len(distinctive) == 1 else max(2, (len(distinctive) + 1) // 2)
    seen = set()
    strong = 0
    for results in engine_results.values():
        for result in results:
            url = _normalize_url(str(result.get("url") or ""))
            if not url or url in seen:
                continue
            terms = _search_terms(
                f"{result.get('title', '')} {result.get('snippet', '')} {result.get('url', '')}"
            )
            if len(distinctive & terms) >= needed:
                seen.add(url)
                strong += 1
    return strong


def _provider_strategy():
    return (os.getenv("FOOTNOTE_PROVIDER_STRATEGY", "cost_aware") or "cost_aware").strip().lower()


def _run_free_providers(query, num, lang, debug, with_marginalia=False, freshness=""):
    """Query everything that costs nothing: self-hosted SearXNG and the scrapers."""
    from footnote_mcp import config as core

    window = _freshness_window(freshness)
    free: dict[str, list] = {"ddg": []}
    jobs: dict[str, tuple] = {
        # Only DuckDuckGo's HTML endpoint takes a date filter, so a time-boxed query
        # asks it alone rather than diluting the merge with undated engines.
        "ddg": (search_ddg, (query, core.NUM_PER_ENGINE, lang, debug, window[:1] if window else "")),
    }
    if not window:
        free.update({"bing": [], "brave": [], "wiby": []})
        jobs.update({
            "bing": (search_bing, (query, core.NUM_PER_ENGINE, lang, debug)),
            "brave": (search_brave_scrape, (query, core.NUM_PER_ENGINE, lang, debug)),
            "wiby": (search_wiby, (query, core.NUM_PER_ENGINE, lang, debug)),
        })
        if with_marginalia:
            free["marginalia"] = []
            jobs["marginalia"] = (search_marginalia, (query, core.NUM_PER_ENGINE, lang, debug))
    if _searxng_url():
        # Self-hosted: keyed, but unmetered, so it belongs with the free tier.
        free["searxng"] = []
        jobs["searxng"] = (search_searxng, (query, num, lang))

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {pool.submit(fn, *args): name for name, (fn, args) in jobs.items()}
        for future in as_completed(futures):
            engine = futures[future]
            try:
                free[engine] = _prepare_source_results(query, future.result(), engine)
            except Exception as exc:
                log.warning("[%s] Error: %s", engine.upper(), exc)
    return free


def _call_metered(query, num, lang, name, freshness=""):
    """One metered provider call. Returns prepared results (possibly empty)."""
    try:
        fn = _direct_providers()[name]
        window = _freshness_window(freshness)
        results = fn(query, num=num, lang=lang, freshness=window) if window else fn(query, num=num, lang=lang)
        prepared = _prepare_source_results(query, results, name)
        log.info("[SEARCH] metered provider=%s -> %s results", name, len(prepared))
        return prepared
    except Exception as exc:
        log.warning("[SEARCH] metered provider %s failed: %s", name, exc)
        return []


def search(query, num=20, lang="en", debug=False, provider="auto", freshness=""):
    """Merge providers into one ranking. ``freshness`` time-boxes every provider."""
    requested_provider = (provider or "auto").lower()

    # An explicitly selected provider remains isolated by definition.
    if requested_provider in _direct_providers():
        name = requested_provider
        try:
            results = _call_metered(query, num, lang, name, freshness) if _freshness_window(freshness) \
                else _prepare_source_results(
                    query, _direct_providers()[name](query, num=num, lang=lang), name
                )
            if results:
                log.info("[SEARCH] provider=%s -> %s results", name, len(results))
                return _merge_engine_results({name: results}, num=num)
            log.info("[SEARCH] provider=%s returned 0 results, trying next", name)
        except Exception as exc:
            log.warning("[SEARCH] provider %s failed: %s", name, exc)
        return []

    with_marginalia = requested_provider == "auto+marginalia"
    combined = _run_free_providers(query, num, lang, debug, with_marginalia, freshness)
    free_count = _strong_match_count(query, combined)

    if requested_provider != "scrape" and _provider_strategy() != "merge":
        # Cost-aware: the free tier answers most queries outright. A metered credit is
        # spent only when free results are too thin to be worth ranking, and the
        # provider that gets charged rotates so one quota does not empty first.
        threshold = _min_free_results()
        if free_count >= threshold:
            log.info("[SEARCH] free tier returned %s strong results (>= %s); no metered call",
                     free_count, threshold)
        else:
            tried = []
            while True:
                name = _next_metered_provider(skip=tried)
                if not name:
                    if not tried:
                        log.info("[SEARCH] free tier thin (%s results) and no metered provider available",
                                 free_count)
                    break
                tried.append(name)
                prepared = _call_metered(query, num, lang, name, freshness)
                if prepared:
                    combined[name] = _prepare_source_results(
                        query, combined.get(name, []) + prepared, name
                    )
                    break
                # An empty answer is not a usable one; try one alternate, then stop.
                if len(tried) >= 2:
                    break
    elif requested_provider != "scrape":
        # Legacy merge strategy: every configured provider contributes to every query.
        for name in _provider_order("auto"):
            if name == "searxng" and "searxng" in combined:
                continue
            prepared = _call_metered(query, num, lang, name, freshness)
            if prepared:
                combined[name] = _prepare_source_results(
                    query, combined.get(name, []) + prepared, name
                )

    counts = ", ".join(f"{name.title()}: {len(results)}" for name, results in combined.items())
    log.info("[MERGE] %s; merging", counts)
    return _merge_engine_results(combined, num=num)
