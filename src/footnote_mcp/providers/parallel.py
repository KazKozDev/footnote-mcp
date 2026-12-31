"""Keyless web search through Parallel's public MCP endpoint."""

from __future__ import annotations

import json

from footnote_mcp.providers.api import _freshness_window, _normalize_api
from footnote_mcp.providers.common import _dedupe_source_results, _provider_on_cooldown
from footnote_mcp.providers.mcp_client import call_tool, keyless_enabled

_ENDPOINT = "https://search.parallel.ai/mcp"
_SNIPPET_CHARS = 500


def parallel_enabled() -> bool:
    return keyless_enabled("FOOTNOTE_PARALLEL_SEARCH")


def search_parallel(query, num=10, lang="en", freshness=""):
    """Results are not cached: Parallel's customer terms forbid storing them."""
    if not parallel_enabled() or _provider_on_cooldown("parallel"):
        return []
    if _freshness_window(freshness):
        # Most results carry no date, and undated results must not pass for recent ones.
        return []
    text = call_tool("parallel", _ENDPOINT, "web_search", {"objective": query, "search_queries": [query]})
    try:
        rows = json.loads(text)["results"]
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(f"parallel returned an unexpected reply: {exc}") from exc
    items = [
        {**row, "snippet": " ".join(" ".join(row.get("excerpts") or []).split())[:_SNIPPET_CHARS]}
        for row in rows
    ]
    return _dedupe_source_results(_normalize_api(items, "parallel"))[:num]
