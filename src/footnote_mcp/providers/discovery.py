from __future__ import annotations

from urllib.parse import quote, urlencode

from footnote_mcp.infrastructure.fetch import _get
from footnote_mcp.infrastructure.logging import log
from footnote_mcp.infrastructure.rate_limit import BLOCK_STATUSES
from footnote_mcp.providers.common import (
    _covers_query,
    _prepare_source_results,
    _provider_on_cooldown,
    _start_provider_cooldown,
)


def search_wiby(query, num=None, lang="en", debug=False):
    """Search Wiby's public zero-key JSON endpoint."""
    from footnote_mcp import config as core

    if num is None:
        num = core.NUM_PER_ENGINE

    if _provider_on_cooldown("wiby"):
        return []

    url = f"https://wiby.me/json/?{urlencode({'q': query})}"
    if debug:
        log.debug("[WIBY] %s", url)

    try:
        resp = _get(
            url,
            lang,
            max_retries=0,
            timeout=10,
            extra_headers={"Accept": "application/json"},
        )
    except Exception as exc:
        log.warning("[WIBY] Request failed: %s", exc)
        return []

    if resp.status_code != 200:
        if resp.status_code == 202 or resp.status_code in BLOCK_STATUSES:
            _start_provider_cooldown("wiby", resp)
        log.warning("[WIBY] HTTP %s", resp.status_code)
        return []

    try:
        payload = resp.json()
    except Exception as exc:
        log.warning("[WIBY] Invalid JSON response: %s", exc)
        return []
    if not isinstance(payload, list):
        log.warning("[WIBY] Unexpected JSON payload")
        return []

    results = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        link = str(item.get("URL") or "").strip()
        title = str(item.get("Title") or "").strip()
        if not link.startswith("http") or not title:
            continue
        snippet = str(item.get("Snippet") or item.get("Description") or "").strip()
        results.append({
            "title": title,
            "url": link,
            "snippet": snippet,
            "attribution": "https://wiby.me/",
        })
        if len(results) >= num:
            break

    # Wiby matches any single word of the query, so most rows are about something else.
    results = _prepare_source_results(query, [row for row in results if _covers_query(query, row)], "wiby")
    if debug:
        log.debug("[WIBY] %s results", len(results))
    return results


def search_marginalia(query, num=None, lang="en", debug=False):
    """Search Marginalia's shared public zero-registration API."""
    from footnote_mcp import config as core

    if num is None:
        num = core.NUM_PER_ENGINE

    if _provider_on_cooldown("marginalia"):
        return []

    count = max(1, min(num, 20))
    url = f"https://api.marginalia.nu/public/search/{quote(query, safe='')}?{urlencode({'count': count})}"
    if debug:
        log.debug("[MARGINALIA] %s", url)

    try:
        resp = _get(
            url,
            lang,
            max_retries=0,
            timeout=10,
            extra_headers={"Accept": "application/json"},
        )
    except Exception as exc:
        log.warning("[MARGINALIA] Request failed: %s", exc)
        return []

    if resp.status_code != 200:
        if resp.status_code == 202 or resp.status_code in BLOCK_STATUSES:
            _start_provider_cooldown("marginalia", resp)
        log.warning("[MARGINALIA] HTTP %s", resp.status_code)
        return []

    try:
        payload = resp.json()
    except Exception as exc:
        log.warning("[MARGINALIA] Invalid JSON response: %s", exc)
        return []
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        log.warning("[MARGINALIA] Unexpected JSON payload")
        return []

    license_name = str(payload.get("license") or "CC-BY-NC-SA 4.0").strip()
    results = []
    for item in payload["results"]:
        if not isinstance(item, dict):
            continue
        link = str(item.get("url") or "").strip()
        title = str(item.get("title") or "").strip()
        if not link.startswith("http") or not title:
            continue
        results.append({
            "title": title,
            "url": link,
            "snippet": str(item.get("description") or "").strip(),
            "license": license_name,
            "attribution": "https://search.marginalia.nu/",
        })
        if len(results) >= count:
            break

    results = _prepare_source_results(query, results, "marginalia")
    if debug:
        log.debug("[MARGINALIA] %s results", len(results))
    return results
