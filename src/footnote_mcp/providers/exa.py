"""Keyless web search through Exa's public MCP endpoint."""

from __future__ import annotations

import json
import os
import re
from typing import Any

from curl_cffi import requests as http

from footnote_mcp.infrastructure.rate_limit import BLOCK_STATUSES
from footnote_mcp.infrastructure.tls import CA_VERIFY
from footnote_mcp.providers.api import _freshness_window, _normalize_api
from footnote_mcp.providers.common import (
    _prepare_source_results,
    _provider_on_cooldown,
    _start_provider_cooldown,
)

_ENDPOINT = "https://mcp.exa.ai/mcp"
_MAX_RESULTS = 10
_SNIPPET_CHARS = 500
_RESULT_RE = re.compile(r"^Title: (?P<title>.*)\nURL: (?P<url>https?://\S+)$", re.MULTILINE)


def exa_enabled() -> bool:
    """Off unless asked for: queries go to a third party under its own terms."""
    return os.getenv("FOOTNOTE_EXA_SEARCH", "").strip().lower() in {"1", "true", "yes", "on"}


def _reply_message(body: str) -> dict[str, Any]:
    """The JSON-RPC message, sent either bare or as a server-sent event."""
    events = [line[len("data:"):] for line in body.splitlines() if line.startswith("data:")]
    try:
        message = json.loads(events[-1] if events else body)
    except ValueError as exc:
        raise RuntimeError(f"exa returned invalid JSON: {exc}") from exc
    if not isinstance(message, dict):
        raise RuntimeError("exa returned an unexpected reply")
    return message


def _reply_text(body: str) -> str:
    message = _reply_message(body)
    if message.get("error"):
        raise RuntimeError(f"exa error: {str(message['error'])[:200]}")
    result = message.get("result") or {}
    text = "\n".join(part.get("text", "") for part in result.get("content") or [])
    if result.get("isError"):
        raise RuntimeError(f"exa error: {text[:200]}")
    return text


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


def search_exa(query, num=10, lang="en", freshness=""):
    if not exa_enabled() or _provider_on_cooldown("exa"):
        return []
    if _freshness_window(freshness):
        # The tool has no date filter, and undated results must not pass for recent ones.
        return []
    resp = http.post(
        _ENDPOINT,
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
        json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {
                "name": "web_search_exa",
                "arguments": {
                    "query": query, "objective": query, "numResults": max(1, min(num, _MAX_RESULTS)),
                },
            },
        },
        timeout=20,
        verify=CA_VERIFY,
    )
    if resp.status_code != 200:
        if resp.status_code in BLOCK_STATUSES:
            _start_provider_cooldown("exa", resp)
        raise RuntimeError(f"exa HTTP {resp.status_code}")
    items = _parse_results(_reply_text(resp.content.decode("utf-8", "replace")))
    return _prepare_source_results(query, _normalize_api(items, "exa"), "exa")
