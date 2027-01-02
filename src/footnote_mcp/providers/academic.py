"""Crossref and arXiv publication search."""

from __future__ import annotations

import os
import re
from html import unescape
from urllib.parse import urlencode

from bs4 import BeautifulSoup

from footnote_mcp.extraction.files import _fetch_bytes
from footnote_mcp.providers.shared import _dedupe, _empty, _json_get, _normalized_terms, _round_robin


def _date_parts(message: dict, key: str = "published") -> str | None:
    parts = ((message.get(key) or {}).get("date-parts") or [[]])[0]
    if not parts:
        return None
    return "-".join(str(part).zfill(2) if index else str(part) for index, part in enumerate(parts))


def _prefer_title(query: str, results: list[dict], num: int) -> list[dict]:
    title = _normalized_terms(query)[0]
    ranked = sorted(results, key=lambda row: _normalized_terms(row.get("title", ""))[0] != title)
    return ranked[:max(1, min(num, 50))]


def _arxiv_search(query: str, num: int) -> dict:
    # Include the title phrase in the same request, retaining broad topic matches.
    phrase = query.strip().strip('"')
    expression = f"all:{query}"
    if len(phrase.split()) > 1 and not re.search(r'["():]|\b(?:AND|OR|ANDNOT)\b', phrase):
        expression = f'ti:"{phrase}" OR all:"{phrase}"'
        if '"' not in query:
            terms = " AND ".join(f"all:{word}" for word in phrase.split())
            expression += f" OR ({terms})"
    api = (
        "https://export.arxiv.org/api/query?"
        + urlencode({"search_query": expression, "start": 0, "max_results": max(10, min(num, 50))})
    )
    data, _content_type, error = _fetch_bytes(api, timeout=20)
    if error or not data:
        return _empty(query, "arxiv", error or "empty response")

    soup = BeautifulSoup(data.decode("utf-8", errors="replace"), "xml")
    results = []
    for entry in soup.find_all("entry"):
        title = entry.find("title")
        summary = entry.find("summary")
        entry_id = entry.find("id")
        published = entry.find("published")
        authors = [author.get_text(" ", strip=True) for author in entry.find_all("name")]
        results.append(
            {
                "title": title.get_text(" ", strip=True) if title else "",
                "url": entry_id.get_text(strip=True) if entry_id else "",
                "snippet": (summary.get_text(" ", strip=True) if summary else "")[:1000],
                "published": published.get_text(strip=True) if published else None,
                "authors": authors,
                "source": "arxiv",
                "source_type": "paper",
            }
        )
    results = _prefer_title(query, results, num)
    return {"query": query, "source": "arxiv", "count": len(results), "results": results}


def _crossref_search(query: str, num: int) -> dict:
    params = {"query": query, "rows": max(1, min(num, 50))}
    mailto = os.getenv("CROSSREF_MAILTO", "").strip()
    if mailto:
        params["mailto"] = mailto
    payload, error = _json_get("https://api.crossref.org/works?" + urlencode(params))
    if error or not isinstance(payload, dict):
        return _empty(query, "crossref", error or "invalid Crossref response")

    results = []
    for item in ((payload.get("message") or {}).get("items") or []):
        titles = item.get("title") or []
        doi = item.get("DOI") or ""
        abstract = BeautifulSoup(unescape(item.get("abstract") or ""), "html.parser").get_text(" ", strip=True)
        authors = [
            " ".join(part for part in (author.get("given", ""), author.get("family", "")) if part).strip()
            for author in (item.get("author") or [])
        ]
        results.append(
            {
                "title": titles[0] if titles else "",
                "url": item.get("URL") or (f"https://doi.org/{doi}" if doi else ""),
                "snippet": abstract[:1000],
                "published": _date_parts(item),
                "authors": [author for author in authors if author],
                "source": "crossref",
                "source_type": "paper",
                "identifiers": {"doi": doi} if doi else {},
            }
        )
    results = _prefer_title(query, results, num)
    return {"query": query, "source": "crossref", "count": len(results), "results": results}


def papers_search(query: str, source: str = "auto", num: int = 10, lang: str = "en") -> dict:
    """Search scholarly works through arXiv, Crossref, or both."""
    del lang
    source = (source or "auto").lower()
    if source == "arxiv":
        return _arxiv_search(query, num)
    if source == "crossref":
        return _crossref_search(query, num)
    if source != "auto":
        return _empty(query, source, f"unsupported source: {source}")

    per_source = max(3, min(num, 25))
    responses = [_crossref_search(query, per_source), _arxiv_search(query, per_source)]
    results = _dedupe(_prefer_title(query, _round_robin(responses), 50), num)
    errors = {response["source"]: response["error"] for response in responses if response.get("error")}
    output = {"query": query, "source": "auto", "sources": ["crossref", "arxiv"], "count": len(results), "results": results}
    if errors:
        output["errors"] = errors
    return output
