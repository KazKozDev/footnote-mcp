from __future__ import annotations

import os
import random
import time

from curl_cffi import requests as http

from footnote_mcp.extraction.formats import binary_document
from footnote_mcp.infrastructure import http_cache
from footnote_mcp.infrastructure.logging import log
from footnote_mcp.infrastructure.rate_limit import (
    BLOCK_STATUSES,
    BREAKER,
    NEG_CACHE,
    RATE_LIMITER,
    RETRY_STATUSES,
    domain_of,
    retry_after_seconds,
)
from footnote_mcp.infrastructure.tls import CA_VERIFY
from footnote_mcp.infrastructure.url_guard import check_connected_ip, check_url, private_network_blocked


def _imp():
    from footnote_mcp import config as core

    return random.choice(core.IMPERSONATE)


def _headers(lang="en"):
    return {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": f"{lang},en-US;q=0.7,en;q=0.3",
        "Accept-Encoding": "gzip, deflate, br",
        "DNT": "1",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
    }


def _max_retry_sleep() -> float:
    """Longest we are willing to block inside one request waiting out a limit."""
    try:
        return max(0.0, float(os.getenv("FOOTNOTE_RETRY_AFTER_MAX_SECONDS", "30")))
    except ValueError:
        return 30.0


def _backoff(attempt: int) -> float:
    return min(2.0 * (2**attempt), 8.0) + random.uniform(0.0, 0.5)


def _get(url, lang="en", cookies=None, max_retries=2, timeout: float = 15, extra_headers=None, proxies=None):
    """Single HTTP GET with TLS impersonation, per-domain pacing and retries.

    Pace requests per domain and honor Retry-After for 429 and 503 responses.
    Record failures for the browser fallback ladder's circuit breaker.

    ``extra_headers`` (optional) are merged on top of the default browser headers,
    which lets callers attach auth tokens or custom headers for gated pages.
    ``proxies`` (optional) routes the request through a proxy, e.g.
    ``{"http": "http://host:port", "https": "http://host:port"}``.
    """
    check_url(url)
    guarded = private_network_blocked()
    headers = _headers(lang)
    if extra_headers:
        headers.update({str(k): str(v) for k, v in extra_headers.items()})
    domain = domain_of(url)
    cached_reason = NEG_CACHE.get(url)
    if cached_reason:
        raise RuntimeError(f"recently blocked: {cached_reason}")
    last_err = None
    for attempt in range(max_retries + 1):
        RATE_LIMITER.acquire(domain)
        try:
            resp = http.get(
                url,
                headers=headers,
                cookies=cookies,
                impersonate=_imp(),
                timeout=timeout,
                # "safe" makes curl refuse redirects to internal addresses.
                allow_redirects="safe" if guarded else True,
                proxies=proxies,
                verify=CA_VERIFY,
            )
        except Exception as exc:
            last_err = exc
            if attempt < max_retries:
                time.sleep(random.uniform(0.5, 1.5))
                continue
            BREAKER.record_failure(domain)
            raise last_err

        if guarded and not proxies:  # through a proxy this would be the proxy's address
            check_connected_ip(resp.primary_ip)

        if resp.status_code not in RETRY_STATUSES:
            if resp.status_code < 400:
                BREAKER.record_success(domain)
            elif resp.status_code in BLOCK_STATUSES:
                NEG_CACHE.put(url, f"http_{resp.status_code}")
            return resp

        # The server is refusing, not failing. Retrying immediately is what turns a
        # soft rate limit into a ban, so wait for as long as it asked — unless that
        # is longer than a tool call may reasonably block, in which case hand the
        # refusal back and let the breaker keep later calls away.
        server_wait = retry_after_seconds(resp)
        wait = server_wait if server_wait > 0 else _backoff(attempt)
        if attempt >= max_retries or wait > _max_retry_sleep():
            # A rate limit is about our pace, not this address, so the address is not marked blocked.
            BREAKER.record_failure(domain)
            log.warning("[FETCH] %s refused with HTTP %s", domain, resp.status_code)
            return resp
        log.info("[FETCH] %s returned HTTP %s; waiting %.1fs", domain, resp.status_code, wait)
        time.sleep(wait)

    # Unreachable: every path above either returns or raises.
    raise last_err or RuntimeError(f"no response for {url}")


def fetch_page(url, lang="en", *, allow_files=False):
    """Fetch a single page → return (url, raw_html, publish_date, error).

    Sends the stored validators for this URL, so an unchanged page comes back as a
    bodiless 304 and is served from the local copy.
    """
    from footnote_mcp import config as core
    from footnote_mcp.extraction.html import _extract_publish_date

    try:
        validators = http_cache.conditional_headers(url)
        resp = _get(url, lang, timeout=core.FETCH_TIMEOUT, max_retries=1, extra_headers=validators or None)
        if resp.status_code == 304:
            cached = http_cache.load(url)
            if cached and not (allow_files and cached.lstrip().startswith("%PDF-")):
                return (url, cached, _extract_publish_date(cached), None)
            # Unchanged against a copy we no longer hold: ask again in full.
            resp = _get(url, lang, timeout=core.FETCH_TIMEOUT, max_retries=1)
        if resp.status_code == 200:
            if allow_files:
                final_url = str(getattr(resp, "url", None) or url)
                document = binary_document(final_url, resp)
                if document:
                    return final_url, document, None, None
            http_cache.store(url, resp)
            pub_date = _extract_publish_date(resp.text)
            return (url, resp.text, pub_date, None)
        return (url, None, None, f"HTTP {resp.status_code}")
    except Exception as exc:
        return (url, None, None, str(exc))


def fetch_document(url, lang="en"):
    """Like fetch_page, preserving binary responses for the file parser."""
    return fetch_page(url, lang, allow_files=True)
