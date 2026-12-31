"""Keyless web search through Exa's public MCP endpoint."""

from __future__ import annotations

import re

from footnote_mcp.providers.api import _freshness_window, _normalize_api
from footnote_mcp.providers.common import _cached_search, _dedupe_source_results, _provider_on_cooldown
from footnote_mcp.providers.mcp_client import call_tool, keyless_enabled

_ENDPOINT = "https://mcp.exa.ai/mcp"
_MAX_RESULTS = 10
_SNIPPET_CHARS = 500
_RESULT_RE = re.compile(r"^Title: (?P<title>.*)\nURL: (?P<url>https?://\S+)$", re.MULTILINE)


def exa_enabled() -> bool:
    return keyless_enabled("FOOTNOTE_EXA_SEARCH")


def _parse_results(text: str) -> list[dict[str, str]]:
    matches = list(_RESULT_RE.finditer(text))
    ends = [match.start() for match in matches[1:]] + [len(text)]
    items = []
    for match, end in zip(matches, ends, strict=True):
        _, _, highlights = text[match.end():end].partition("Highlights:")
        title = match["title"].strip()
        items.append({
            "title": "" if title == "N/A" else title,
            "url": match["url"],
            "snippet": " ".join(highlights.split())[:_SNIPPET_CHARS],
        })
    return items


@_cached_search("exa")
def search_exa(query, num=10, lang="en", freshness=""):
    if not exa_enabled() or _provider_on_cooldown("exa"):
        return []
    if _freshness_window(freshness):
        # The tool has no date filter, and undated results must not pass for recent ones.
        return []
    text = call_tool("exa", _ENDPOINT, "web_search_exa", {
        "query": query, "objective": query, "numResults": max(1, min(num, _MAX_RESULTS)),
    })
    items = _parse_results(text)
    # Exa matches by meaning, so a good answer may share no word with the query.
    return _dedupe_source_results(_normalize_api(items, "exa"))
