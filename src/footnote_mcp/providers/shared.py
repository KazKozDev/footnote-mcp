"""Normalization and HTTP helpers for specialized providers."""

from __future__ import annotations

import json
import re

from footnote_mcp.extraction.files import _fetch_bytes


def _empty(query: str, source: str, error: str) -> dict:
    return {"query": query, "source": source, "count": 0, "results": [], "error": error}


def _json_get(
    url: str, *, lang: str = "en", timeout: int = 20, extra_headers: dict | None = None
) -> tuple[object | None, str | None]:
    data, _content_type, error = _fetch_bytes(url, lang=lang, timeout=timeout, extra_headers=extra_headers)
    if error or not data:
        return None, error or "empty response"
    try:
        return json.loads(data.decode("utf-8", errors="replace")), None
    except Exception as exc:
        return None, f"invalid JSON response: {exc}"


def _dedupe(results: list[dict], num: int) -> list[dict]:
    seen: set[str] = set()
    unique = []
    for result in results:
        identity = (result.get("url") or result.get("title") or "").split("#", 1)[0].rstrip("/").lower()
        if not identity or identity in seen:
            continue
        seen.add(identity)
        unique.append(result)
        if len(unique) >= max(1, min(num, 50)):
            break
    return unique


def _round_robin(responses: list[dict]) -> list[dict]:
    groups = [list(response.get("results") or []) for response in responses]
    interleaved = []
    for index in range(max((len(group) for group in groups), default=0)):
        for group in groups:
            if index < len(group):
                interleaved.append(group[index])
    return interleaved


def _normalized_terms(text: str) -> tuple[str, list[str]]:
    normalized = re.sub(r"[^\w]+", " ", (text or "").casefold(), flags=re.UNICODE).strip()
    return normalized, [term for term in normalized.split() if term]


def _result_match_score(query: str, title: str, aliases: list[str] | None = None, description: str = "") -> float:
    """Score a candidate without changing the user's original query.

    Names and repository titles deliberately carry much more weight than a
    descriptive snippet: a query for ``footnote mcp`` should prefer a repository
    named ``footnote-mcp`` over one that merely mentions footnotes in its README.
    """
    query_normalized, query_terms = _normalized_terms(query)
    title_normalized, title_terms = _normalized_terms(title)
    alias_text = " ".join(aliases or [])
    alias_normalized, alias_terms = _normalized_terms(alias_text)
    _, description_terms = _normalized_terms(description)
    if not query_terms:
        return 0.0

    query_set = set(query_terms)
    title_coverage = len(query_set & set(title_terms)) / len(query_set)
    alias_coverage = len(query_set & set(alias_terms)) / len(query_set)
    description_coverage = len(query_set & set(description_terms)) / len(query_set)
    score = title_coverage * 10 + alias_coverage * 4 + description_coverage
    if query_normalized == title_normalized:
        score += 20
    elif query_normalized and query_normalized in title_normalized:
        score += 8
    elif query_normalized and query_normalized in alias_normalized:
        score += 4
    return round(score, 3)
