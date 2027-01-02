from __future__ import annotations

import functools
import hashlib
import inspect
import json
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

from footnote_mcp.infrastructure.fetch import _get
from footnote_mcp.infrastructure.logging import log
from footnote_mcp.infrastructure.rate_limit import retry_after_seconds
from footnote_mcp.providers.merge import _normalize_url

# Words that carry no topic. A result matching only one of these has shown no
# connection to the query, and treating one as evidence is how a natural-language
# question let dictionary pages through: "how many countries use the euro" made
# "many" a distinctive term, so Bing's definition-of-MANY rows matched it and
# were certified relevant. Tokens of two characters or fewer are dropped by
# _search_terms already, so only longer function words need listing here.
_SEARCH_STOPWORDS = {
    "the", "and", "for", "from", "with", "that", "this", "what", "where", "when",
    # interrogatives and the auxiliaries that frame a question
    "how", "why", "who", "whom", "whose", "which",
    "does", "did", "are", "was", "were", "been", "being",
    "will", "would", "can", "could", "should", "must", "have", "has", "had",
    # bare quantifiers and pronouns
    "many", "much", "more", "most", "some", "any", "all",
    "you", "your", "its", "they", "them", "their", "there", "here", "not", "but", "than", "then",
    "как", "для", "или", "что", "это", "где", "когда", "при", "про",
    "почему", "зачем", "кто", "кого", "кому", "чей",
    "какой", "какая", "какое", "какие", "сколько", "чего", "чему", "чем",
    "был", "была", "было", "были", "будет", "есть", "может", "можно", "нужно",
    "если", "чтобы", "также", "тоже", "они", "них", "его", "она", "оно",
}
_GENERIC_SEARCH_TERMS = {
    "context", "documentation", "docs", "guide", "github", "language", "model", "official",
    "programming", "protocol", "search", "today", "tutorial", "weather",
    "документация", "официальный", "официальная", "поиск", "погода", "сегодня",
}


def _on_domain(url: str, *domains: str) -> bool:
    """Whether ``url`` is on one of the domains or their subdomains."""
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return any(host == domain or host.endswith(f".{domain}") for domain in domains)


def _element_text(element) -> str:
    """Text as the page shows it: highlighted words keep the spaces around them."""
    return " ".join(element.get_text().split())


_PROVIDER_COOLDOWN_UNTIL: dict[str, float] = {}
_PROVIDER_COOLDOWN_LOCK = threading.Lock()
# An engine rests only for as long as it asked us to (Retry-After). Without a term the next
# query asks it again: Exa and Parallel answer within seconds of refusing.
# The term also survives a restart, because the provider keys it to our address. Deadlines are
# persisted as wall-clock epochs; the in-memory copy stays monotonic.
_PERSISTED_COOLDOWNS_LOADED = False
_PERSISTED_COOLDOWN_UNTIL: dict[str, float] = {}


def _cooldown_state_path() -> Path:
    root = os.getenv("FOOTNOTE_SOURCE_CACHE", "").strip() or "~/.footnote-mcp/source_cache"
    return Path(root).expanduser() / "provider_cooldowns.json"


class ProviderRefusedError(RuntimeError):
    """The engine declined this request. The next query asks it again."""


# The free engines a general search asks. Used to tell "this one is resting" from "there is
# nothing left to ask", which must never happen.
_BACKOFF_ENGINES = ("ddg", "brave", "exa", "parallel", "wiby")


def _provider_cooldown_seconds(engine, response=None):
    """How long the engine asked us to wait; 0 when it named no term."""
    env_name = f"FOOTNOTE_{engine.upper()}_COOLDOWN_SECONDS"
    try:
        seconds = max(0.0, float(os.getenv(env_name, "0")))
    except ValueError:
        seconds = 0.0
    return retry_after_seconds(response, default=seconds, cap=3600.0)


def _load_persisted_cooldowns():
    """Read cooldown deadlines left behind by an earlier process."""
    global _PERSISTED_COOLDOWNS_LOADED
    if _PERSISTED_COOLDOWNS_LOADED:
        return
    _PERSISTED_COOLDOWNS_LOADED = True
    try:
        raw = json.loads(_cooldown_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(raw, dict):
        return
    now = time.time()
    for engine, until in raw.items():
        try:
            until = float(until)
        except (TypeError, ValueError):
            continue
        if until > now:
            _PERSISTED_COOLDOWN_UNTIL[str(engine)] = until


def _save_persisted_cooldowns():
    """Best-effort: a lost cooldown file costs politeness, never correctness."""
    now = time.time()
    live = {name: until for name, until in _PERSISTED_COOLDOWN_UNTIL.items() if until > now}
    try:
        path = _cooldown_state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(live), encoding="utf-8")
    except OSError as exc:
        log.debug("[cooldown] could not persist state: %s", exc)


def _start_provider_cooldown(engine, response=None):
    seconds = _provider_cooldown_seconds(engine, response)
    if seconds <= 0:
        return
    until = time.monotonic() + seconds
    with _PROVIDER_COOLDOWN_LOCK:
        _load_persisted_cooldowns()
        _PROVIDER_COOLDOWN_UNTIL[engine] = max(_PROVIDER_COOLDOWN_UNTIL.get(engine, 0.0), until)
        _PERSISTED_COOLDOWN_UNTIL[engine] = max(
            _PERSISTED_COOLDOWN_UNTIL.get(engine, 0.0), time.time() + seconds
        )
        _save_persisted_cooldowns()
    log.warning("[%s] Rate limited; cooling down for %.0fs", engine.upper(), seconds)


def _refused(engine, response=None) -> ProviderRefusedError:
    """Note a refusal, and return the error that tells it apart from an empty answer."""
    _start_provider_cooldown(engine, response)
    return ProviderRefusedError("refused this request, will be asked again next time")


def _cooldown_remaining(engine) -> float:
    """Seconds until ``engine`` may be asked again; 0 when it is not resting."""
    with _PROVIDER_COOLDOWN_LOCK:
        _load_persisted_cooldowns()
        return max(
            0.0,
            _PROVIDER_COOLDOWN_UNTIL.get(engine, 0.0) - time.monotonic(),
            _PERSISTED_COOLDOWN_UNTIL.get(engine, 0.0) - time.time(),
        )


def _provider_on_cooldown(engine):
    now = time.monotonic()
    with _PROVIDER_COOLDOWN_LOCK:
        _load_persisted_cooldowns()
        carried = _PERSISTED_COOLDOWN_UNTIL.get(engine, 0.0) - time.time()
        if carried > 0:
            # Deadline set before this process started; fold it into the
            # monotonic clock so the rest of the logic stays unchanged.
            _PROVIDER_COOLDOWN_UNTIL[engine] = max(
                _PROVIDER_COOLDOWN_UNTIL.get(engine, 0.0), now + carried
            )
        until = _PROVIDER_COOLDOWN_UNTIL.get(engine, 0.0)
        remaining = until - now
        if remaining <= 0:
            _PROVIDER_COOLDOWN_UNTIL.pop(engine, None)
            _PERSISTED_COOLDOWN_UNTIL.pop(engine, None)
            return False
        everything_resting = all(
            _PROVIDER_COOLDOWN_UNTIL.get(name, 0.0) > now for name in _BACKOFF_ENGINES
        )
    if everything_resting:
        # Backoff exists to stop paying for a broken endpoint, not to switch
        # search off. With nothing else left to ask, a blocked attempt still
        # beats returning no candidates at all.
        log.warning("[%s] Every provider is resting; querying anyway", engine.upper())
        return False
    log.debug("[%s] Cooldown active; skipping request for %.0fs", engine.upper(), remaining)
    return True


def _search_terms(text):
    return {
        token
        for token in re.findall(r"[\w]+", unquote(text).lower(), flags=re.UNICODE)
        if len(token) > 2 and token not in _SEARCH_STOPWORDS
    }


def _covers_query(query, result) -> bool:
    """Whether a result mentions at least half of the query's distinctive terms."""
    query_terms = _search_terms(query)
    distinctive = query_terms - _GENERIC_SEARCH_TERMS or query_terms
    if not distinctive:
        return True
    needed = 1 if len(distinctive) == 1 else max(2, (len(distinctive) + 1) // 2)
    text = f"{result.get('title', '')} {result.get('snippet', '')} {result.get('url', '')}"
    return len(distinctive & _search_terms(text)) >= needed


def _validate_result_relevance(query, results, engine):
    """Reject result pages with no meaningful lexical connection to the query.

    Some zero-key sources return HTTP 200 with results unrelated to the query.
    Require either a distinctive query term or broad coverage across generic
    terms, then discard individual rows with no lexical connection to the query.
    """
    query_terms = _search_terms(query)
    if not query_terms or not results:
        return results

    matched_terms = set()
    overlaps = []
    for result in results:
        result_terms = _search_terms(
            f"{result.get('title', '')} {result.get('snippet', '')} {result.get('url', '')}"
        )
        overlap = query_terms & result_terms
        overlaps.append(overlap)
        matched_terms.update(overlap)

    distinctive_terms = query_terms - _GENERIC_SEARCH_TERMS
    broad_coverage = 1 if len(query_terms) == 1 else max(2, (len(query_terms) * 3 + 4) // 5)
    has_distinctive_match = bool(matched_terms & distinctive_terms)
    has_broad_coverage = len(matched_terms) >= broad_coverage
    if not has_distinctive_match and not has_broad_coverage:
        log.warning(
            "[%s] Rejected unrelated result page for query %r (matched %s/%s query terms)",
            engine.upper(),
            query,
            len(matched_terms),
            len(query_terms),
        )
        return []

    return [
        result
        for result, overlap in zip(results, overlaps)
        if (overlap & distinctive_terms) or len(overlap) >= broad_coverage
    ]


def _dedupe_source_results(results):
    """Deduplicate one provider without turning repeated rows into rank votes."""
    deduped = {}
    order = []
    for result in results:
        url = str(result.get("url") or "")
        if not url:
            continue
        norm = _normalize_url(url)
        if norm not in deduped:
            deduped[norm] = dict(result)
            order.append(norm)
            continue
        current = deduped[norm]
        if len(str(result.get("title") or "")) > len(str(current.get("title") or "")):
            current["title"] = result["title"]
        if len(str(result.get("snippet") or "")) > len(str(current.get("snippet") or "")):
            current["snippet"] = result["snippet"]
        for key in ("attribution", "license"):
            if result.get(key) and not current.get(key):
                current[key] = result[key]
    return [deduped[norm] for norm in order]


def _prepare_source_results(query, results, engine):
    """Apply the mandatory per-source relevance and deduplication contract."""
    relevant = _validate_result_relevance(query, results, engine)
    return _dedupe_source_results(relevant)


# ── Search-result cache ────────────────────────────────────────────────────
#
# A repeated query used to spend a fresh request against the provider's rate
# limit for an answer we already had. Results are keyed by everything that can
# change them and kept on disk, so the budget survives a restart too. Only
# non-empty result sets are stored: a block must never be cached as "no hits".

_SEARCH_CACHE_DEFAULT_TTL = 86400.0
# "The last day" goes stale much sooner than an ordinary query.
_TIME_BOXED_CACHE_TTL = 900.0


def _search_cache_dir() -> Path:
    root = os.getenv("FOOTNOTE_SEARCH_CACHE", "").strip() or "~/.footnote-mcp/search_cache"
    return Path(root).expanduser()


def _search_cache_ttl() -> float:
    try:
        return max(0.0, float(os.getenv("FOOTNOTE_SEARCH_CACHE_TTL", _SEARCH_CACHE_DEFAULT_TTL)))
    except (TypeError, ValueError):
        return _SEARCH_CACHE_DEFAULT_TTL


def _search_cache_key(engine, query, lang, num, extra="") -> str:
    # Old entries may have already discarded distinct document IDs.
    raw = "|".join(str(part) for part in ("v3", engine, query, lang, num, extra))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _search_cache_get(key, ttl):
    if ttl <= 0:
        return None
    path = _search_cache_dir() / f"{key}.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if time.time() - float(payload.get("stored_at", 0.0)) > ttl:
        try:
            path.unlink()
        except OSError:
            pass
        return None
    results = payload.get("results")
    return results if isinstance(results, list) and results else None


def _search_cache_put(key, results):
    if not results or _search_cache_ttl() <= 0:
        return
    try:
        directory = _search_cache_dir()
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{key}.json").write_text(
            json.dumps({"stored_at": time.time(), "results": results}), encoding="utf-8"
        )
    except (OSError, TypeError, ValueError) as exc:
        log.debug("[cache] could not store %s results: %s", key[:8], exc)


def _cached_search(engine):
    """Serve a scraped provider's results from disk when they are still fresh.

    Applied to the scraped engines only: the keyed APIs are paid for and their
    callers expect live answers, while these are the ones whose budget is a
    rate limit we keep running into.
    """
    def wrap(fn):
        # Bind against the wrapped function's own signature rather than
        # restating it here: a provider that grows a parameter (ddg's df) used
        # to reach a wrapper that took four positionals and raise a TypeError
        # naming the provider, which reads as a broken provider rather than a
        # stale decorator.
        sig = inspect.signature(fn)

        @functools.wraps(fn)
        def inner(*args, **kwargs):
            from footnote_mcp import config as core

            bound = sig.bind(*args, **kwargs)
            bound.apply_defaults()
            call = dict(bound.arguments)
            query = call["query"]
            lang = call.get("lang", "en")
            num = call.get("num")

            resolved = core.NUM_PER_ENGINE if num is None else num
            extra = {k: v for k, v in call.items() if k not in ("query", "num", "lang", "debug")}
            key = _search_cache_key(
                engine, query, lang, resolved,
                "&".join(f"{k}={v}" for k, v in sorted(extra.items())),
            )
            ttl = _search_cache_ttl()
            hit = _search_cache_get(key, min(ttl, _TIME_BOXED_CACHE_TTL) if any(extra.values()) else ttl)
            if hit is not None:
                log.debug("[%s] cache hit for %r", engine.upper(), query)
                return hit[:resolved]
            results = fn(**call)
            _search_cache_put(key, results)
            return results
        return inner
    return wrap


# ── Escalation for a refused search request ────────────────────────────────
#
# The scraped engines used to give up on the first 202/429. Two tiers already exist in infrastructure/browser.py for pages;
# a refused search page is the same problem, so they are reused here:
# a proxy (a different exit address) and headless Chromium (a real browser
# fingerprint executing the page's JavaScript).

# Rendering a search page in Chromium only helps where the engine serves a real
# page to a real browser. Measured against each endpoint:
#   search.brave.com  -> 20 result snippets, parses
#   html/lite.duckduckgo.com -> a 273-byte "please email us" stub
#   duckduckgo.com    -> 56 KB shell with no result nodes
# So DuckDuckGo opts out: sending it through the browser would trade a clean
# refusal for an empty page that parses to nothing and hides the refusal.
_BROWSER_TIER_ENGINES = ("brave",)

# Those engines are asked last, when the others found little, so waiting out one refusal is
# worth it. The rest answer alongside each other, where one waiting would delay them all.
_LAST_RESORT_RETRIES = 1

# A rendered search page that is this small is an error stub, not results.
_MIN_RENDERED_SEARCH_BYTES = 2000


def _search_fetch(engine, url, lang="en", headers=None, debug=False):
    """Fetch a search-results page. Returns (html, refusal).

    `refusal` is the 202/429 response only when every tier was refused; the
    caller reports that. A non-refusal failure returns
    (None, None) so the caller can try another endpoint.
    """
    from footnote_mcp.infrastructure import browser as scraper

    browser_can_help = engine.split("/")[0] in _BROWSER_TIER_ENGINES
    try:
        resp = _get(url, lang, extra_headers=headers, max_retries=_LAST_RESORT_RETRIES if browser_can_help else 0)
    except Exception as exc:
        log.warning("[%s] request failed: %s", engine.upper(), exc)
        return None, None

    if resp.status_code == 200:
        blocked, reason = scraper.detect_block(200, resp.text)
        if not blocked:
            return resp.text, None
        # Some engines answer a bot check with HTTP 200 and a challenge page
        # instead of 429/202. Treat it as a refusal so the proxy and
        # browser tiers still see it.
        log.debug("[%s] HTTP 200 body looks blocked (%s)", engine.upper(), reason)
    elif resp.status_code not in (202, 429):
        log.warning("[%s] HTTP %s", engine.upper(), resp.status_code)
        return None, None

    refusal = resp
    domain = urlparse(url).hostname or engine

    # tier 2: a different exit address.
    if scraper._proxy_enabled(None) and scraper._PROXIES.available():
        proxy = scraper._PROXIES.get(domain, rotate=True)
        if proxy:
            try:
                retry = _get(
                    url, lang, extra_headers=headers, max_retries=1,
                    proxies={"http": proxy, "https": proxy},
                )
            except Exception as exc:
                scraper._PROXIES.report(proxy, ok=False)
                log.debug("[%s] proxy attempt failed: %s", engine.upper(), exc)
            else:
                ok = retry.status_code == 200 and not scraper.detect_block(200, retry.text)[0]
                scraper._PROXIES.report(proxy, ok=ok)
                if ok:
                    log.debug("[%s] answered through a proxy after HTTP %s", engine.upper(), refusal.status_code)
                    return retry.text, None
                refusal = retry if retry.status_code in (202, 429) or retry.status_code == 200 else refusal

    # tier 3: a real browser, for the engines that serve one a real page.
    if browser_can_help and scraper._browser_enabled(None):
        html, _status, error = scraper._RENDERER.render(url, lang=lang)
        if error:
            log.debug("[%s] browser tier failed: %s", engine.upper(), error)
        elif not html or len(html) < _MIN_RENDERED_SEARCH_BYTES:
            log.debug("[%s] browser tier returned %s bytes; treating as refused",
                      engine.upper(), len(html or ""))
        elif scraper.detect_block(200, html)[0]:
            log.debug("[%s] browser tier hit a block page", engine.upper())
        else:
            log.debug("[%s] answered through the browser tier after HTTP %s",
                      engine.upper(), refusal.status_code)
            return html, None

    return None, refusal


def reset_state():
    """Drop provider backoff, on disk as well as in memory. Used by tests."""
    global _PERSISTED_COOLDOWNS_LOADED
    with _PROVIDER_COOLDOWN_LOCK:
        _PROVIDER_COOLDOWN_UNTIL.clear()
        _PERSISTED_COOLDOWN_UNTIL.clear()
        _PERSISTED_COOLDOWNS_LOADED = False
        try:
            _cooldown_state_path().unlink()
        except OSError:
            pass
