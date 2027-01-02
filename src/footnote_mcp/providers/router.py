from __future__ import annotations

import os
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor

from footnote_mcp.infrastructure.logging import log
from footnote_mcp.providers.academic import papers_search
from footnote_mcp.providers.api import (
    _freshness_window,
    _searxng_url,
    search_brave,
    search_ollama,
    search_searxng,
    search_tavily,
)
from footnote_mcp.providers.brave import search_brave_scrape
from footnote_mcp.providers.common import (
    ProviderRefusedError,
    _cooldown_remaining,
    _covers_query,
    _prepare_source_results,
    _provider_on_cooldown,
)
from footnote_mcp.providers.discovery import search_marginalia, search_wiby
from footnote_mcp.providers.duckduckgo import search_ddg
from footnote_mcp.providers.exa import exa_enabled, search_exa
from footnote_mcp.providers.merge import _merge_engine_results, _normalize_url
from footnote_mcp.providers.news import filter_recent, search_news
from footnote_mcp.providers.parallel import parallel_enabled, search_parallel
from footnote_mcp.providers.wikipedia import encyclopedia_search


def _direct_providers():
    return {
        "searxng": search_searxng,
        "tavily": search_tavily,
        "brave": search_brave,
        "ollama": search_ollama,
        "exa": search_exa,
        "parallel": search_parallel,
        "news": search_news,
        "wiby": search_wiby,
        "marginalia": search_marginalia,
    }


# The direct providers that can limit results to a period.
_DATED_PROVIDERS = frozenset({"tavily", "brave", "news"})


def _configured_metered():
    """Which quota-limited providers the user has switched on."""
    return {
        "tavily": bool(os.getenv("TAVILY_API_KEY")),
        "brave": bool(os.getenv("BRAVE_API_KEY")),
        "ollama": bool(os.getenv("OLLAMA_API_KEY")),
    }


def _provider_order(provider):
    """Decide which keyed providers to try, in priority order.

    auto / auto+marginalia: configured SearXNG, then every provider that has its key set.
    A specific name forces just that provider. 'scrape' skips configured providers.
    The free engines are asked separately, by ``_run_free_providers``.
    Marginalia remains available only as an explicit provider because its shared
    public endpoint can be too slow for the default latency-sensitive path.
    """
    provider = (provider or "auto").lower()
    if provider in _direct_providers():
        return [provider]
    if provider == "scrape":
        return []
    configured = {"searxng": bool(_searxng_url()), **_configured_metered()}
    return [name for name, enabled in configured.items() if enabled]


# Providers with a per-account quota or bill. A metered quota is a finite resource shared by every
# question, so calls rotate through them instead of draining the first one listed.
_metered_cursor = 0
_metered_cursor_lock = threading.Lock()


def _metered_pool():
    """Configured metered providers that are not currently resting."""
    return [name for name, enabled in _configured_metered().items() if enabled and not _provider_on_cooldown(name)]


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
    return len({
        _normalize_url(str(row["url"]))
        for rows in engine_results.values()
        for row in rows
        if row.get("url") and _covers_query(query, row)
    })


def has_few_matches(query: str, results: list[dict]) -> bool:
    """Whether these results are too thin to answer the query on their own."""
    return _strong_match_count(query, {"results": results}) < _min_free_results()


def complete_with(query: str, own: list[dict], extra: list[dict], num: int) -> list[dict]:
    """Prefer the original source among matches of comparable relevance."""
    candidates = own + extra
    ranked = [row for row in candidates if _covers_query(query, row)] or candidates
    unique: dict[str, dict] = {}
    for row in ranked:
        unique.setdefault(_normalize_url(str(row.get("url") or "")), row)
    return list(unique.values())[:num]


def _provider_strategy():
    return (os.getenv("FOOTNOTE_PROVIDER_STRATEGY", "cost_aware") or "cost_aware").strip().lower()


def _free_jobs(query, num, lang, debug, with_marginalia, window) -> dict[str, tuple]:
    """The free engines that answer in one request, as engine -> (function, arguments)."""
    from footnote_mcp import config as core

    limit = core.NUM_PER_ENGINE
    jobs: dict[str, tuple] = {"ddg": (search_ddg, (query, limit, lang, debug, window[:1]))}
    if window:
        # Only engines that know dates: undated pages must not pass for recent ones.
        jobs["news"] = (search_news, (query, limit, lang, window))
    else:
        jobs["wiby"] = (search_wiby, (query, limit, lang, debug))
        if exa_enabled():
            jobs["exa"] = (search_exa, (query, limit, lang))
        if parallel_enabled():
            jobs["parallel"] = (search_parallel, (query, limit, lang))
        if with_marginalia:
            jobs["marginalia"] = (search_marginalia, (query, limit, lang, debug))
    if _searxng_url():
        # Self-hosted: keyed, but unmetered, so it belongs with the free tier.
        jobs["searxng"] = (search_searxng, (query, num, lang))
    return jobs


def _engine_answer(engine: str, future: Future) -> tuple[list, str]:
    """An engine's results and a short note for the caller on how it did."""
    try:
        results = future.result()
    except ProviderRefusedError as exc:
        return [], str(exc)
    except Exception as exc:
        log.warning("[%s] Error: %s", engine.upper(), exc)
        return [], f"failed: {str(exc).splitlines()[0] if str(exc) else type(exc).__name__}"
    if results:
        return results, f"{len(results)} results"
    resting = _cooldown_remaining(engine)
    return [], f"rate limited, retry in {resting:.0f}s" if resting else "no matching results"


def _ask(jobs: dict[str, tuple]) -> dict[str, tuple[list, str]]:
    """Ask engines at once; returns each one's results and status note."""
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {name: pool.submit(fn, *args) for name, (fn, args) in jobs.items()}
    return {name: _engine_answer(name, future) for name, future in futures.items()}


def _related_rows(search_fn: Callable[..., dict | list], query: str, num: int, lang: str) -> list[dict]:
    """Rows of a specialized source that answer a general query.

    These sources always return their nearest entries, so keep only those about the query.
    """
    response = search_fn(query, num=num, lang=lang)
    if isinstance(response, dict):
        if response.get("error"):
            raise RuntimeError(response["error"])
        response = response["results"]
    return [row for row in response if _covers_query(query, row)]


def _fallback_jobs(query, num, lang, debug) -> dict[str, tuple]:
    """Where else to look when the web engines found little.

    Brave hides result addresses behind redirects, so one search costs it a dozen requests
    and soon gets us refused. That is worth it only here.
    """
    return {
        "brave": (search_brave_scrape, (query, num, lang, debug)),
        "news": (_related_rows, (search_news, query, num, lang)),
        "encyclopedia": (_related_rows, (encyclopedia_search, query, num, lang)),
        "papers": (_related_rows, (papers_search, query, num, lang)),
    }


def _run_free_providers(
    query, num, lang, debug, with_marginalia=False, freshness=""
) -> tuple[dict[str, list], dict[str, str]]:
    """Ask the free engines. Returns results and a status note per engine."""
    from footnote_mcp import config as core

    window = _freshness_window(freshness)
    answers = _ask(_free_jobs(query, num, lang, debug, with_marginalia, window))
    if window:
        for name, (rows, _) in answers.items():
            if rows:
                recent = filter_recent(rows, window)
                answers[name] = (recent, f"{len(recent)} results" if recent else "no verified dates in range")
    found = _strong_match_count(query, {name: results for name, (results, _) in answers.items()})
    if not window and found < _min_free_results():
        answers = {**answers, **_ask(_fallback_jobs(query, core.NUM_PER_ENGINE, lang, debug))}
    return (
        {name: results for name, (results, _) in answers.items()},
        {name: note for name, (_, note) in answers.items()},
    )


def _call_metered(query, num, lang, name, freshness=""):
    """One metered provider call. Returns prepared results (possibly empty)."""
    try:
        fn = _direct_providers()[name]
        window = _freshness_window(freshness)
        results = fn(query, num=num, lang=lang, freshness=window) if window else fn(query, num=num, lang=lang)
        prepared = _prepare_source_results(query, filter_recent(results, window), name)
        log.info("[SEARCH] metered provider=%s -> %s results", name, len(prepared))
        return prepared
    except Exception as exc:
        log.warning("[SEARCH] metered provider %s failed: %s", name, exc)
        return []


def search(query, num=20, lang="en", debug=False, provider="auto", freshness=""):
    """Merge providers into one ranking. ``freshness`` time-boxes every provider."""
    return search_with_status(query, num, lang, debug, provider, freshness)[0]


def _rank_results(query, combined, num):
    """Keep partial matches only when no provider covers the query."""
    if set(combined) == {"news"}:
        return _merge_engine_results(combined, num=num)
    strong = {
        engine: [row for row in rows if _covers_query(query, row)]
        for engine, rows in combined.items()
    }
    return _merge_engine_results(strong if any(strong.values()) else combined, num=num)


def _explicit_status(name: str, results: list) -> dict[str, str]:
    resting = _cooldown_remaining(name)
    if results:
        return {name: f"{len(results)} results"}
    return {name: f"rate limited, retry in {resting:.0f}s" if resting else "no results; is it configured?"}


def search_with_status(
    query, num=20, lang="en", debug=False, provider="auto", freshness=""
) -> tuple[list[dict], dict[str, str]]:
    """``search``, plus a note per engine on what it returned or why it did not."""
    requested_provider = (provider or "auto").lower()

    # An explicitly selected provider remains isolated by definition.
    if requested_provider in _direct_providers():
        name = requested_provider
        window = _freshness_window(freshness)
        if window and name not in _DATED_PROVIDERS:
            return [], {name: "cannot filter by date"}
        dated = {"freshness": window} if window else {}
        try:
            results = _direct_providers()[name](query, num=num, lang=lang, **dated)
            results = filter_recent(results, window)
            if results:
                log.info("[SEARCH] provider=%s -> %s results", name, len(results))
                return _rank_results(query, {name: results}, num), _explicit_status(name, results)
            log.info("[SEARCH] provider=%s returned 0 results, trying next", name)
        except ProviderRefusedError as exc:
            return [], {name: str(exc)}
        except Exception as exc:
            log.warning("[SEARCH] provider %s failed: %s", name, exc)
            return [], {name: f"failed: {exc}"}
        return [], _explicit_status(name, [])

    with_marginalia = requested_provider == "auto+marginalia"
    combined, status = _run_free_providers(query, num, lang, debug, with_marginalia, freshness)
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
    metered = {name: f"{len(results)} results" for name, results in combined.items() if name not in status}
    return _rank_results(query, combined, num), {**status, **metered}
