"""Wikipedia and Wikidata discovery."""

from __future__ import annotations

import re
from urllib.parse import quote, urlencode

from footnote_mcp.providers.shared import (
    _dedupe,
    _empty,
    _json_get,
    _result_match_score,
    _round_robin,
)

_INTRO_CHARS = 600
# Russian articles stress their subject, which would keep its name from matching the query.
_STRESS_MARK = "\u0301"


def _wikipedia_search(query: str, num: int, lang: str) -> dict:
    language = (lang or "en").split("-", 1)[0] or "en"
    params = {
        "action": "query",
        "generator": "search",
        "gsrsearch": query,
        "gsrlimit": max(1, min(num, 50)),
        # The start of an article says who or what it is about; the fragment around a match does not.
        "prop": "extracts|revisions",
        "exintro": 1,
        "explaintext": 1,
        "exchars": _INTRO_CHARS,
        "exlimit": "max",
        "rvprop": "timestamp",
        "format": "json",
        "formatversion": 2,
    }
    payload, error = _json_get(f"https://{language}.wikipedia.org/w/api.php?{urlencode(params)}", lang=language)
    if error or not isinstance(payload, dict):
        return _empty(query, "wikipedia", error or "invalid Wikipedia response")

    pages = (payload.get("query") or {}).get("pages") or []
    results = [
        {
            "title": page.get("title") or "",
            "url": f"https://{language}.wikipedia.org/wiki/{quote((page.get('title') or '').replace(' ', '_'))}",
            "snippet": " ".join((page.get("extract") or "").replace(_STRESS_MARK, "").split()),
            "published": ((page.get("revisions") or [{}])[0]).get("timestamp"),
            "authors": [],
            "source": "wikipedia",
            "source_type": "encyclopedia",
        }
        for page in sorted(pages, key=lambda page: page.get("index", 0))
    ]
    return {"query": query, "source": "wikipedia", "count": len(results), "results": results}


def _wikidata_sitelink_counts(entity_ids: list[str], lang: str) -> dict[str, int]:
    if not entity_ids:
        return {}
    params = {
        "action": "wbgetentities",
        "ids": "|".join(entity_ids),
        "props": "sitelinks",
        "format": "json",
    }
    payload, error = _json_get("https://www.wikidata.org/w/api.php?" + urlencode(params), lang=lang)
    if error or not isinstance(payload, dict):
        return {}
    return {
        entity_id: len((entity.get("sitelinks") or {}))
        for entity_id, entity in (payload.get("entities") or {}).items()
        if isinstance(entity, dict)
    }


def _wikidata_search(query: str, num: int, lang: str) -> dict:
    language = (lang or "en").split("-", 1)[0] or "en"
    candidate_limit = max(10, min(max(num, 1) * 10, 50))
    params = {
        "action": "wbsearchentities",
        "search": query,
        "language": language,
        "uselang": language,
        "format": "json",
        "limit": candidate_limit,
    }
    payload, error = _json_get("https://www.wikidata.org/w/api.php?" + urlencode(params), lang=language)
    if error or not isinstance(payload, dict):
        return _empty(query, "wikidata", error or "invalid Wikidata response")

    candidates = payload.get("search") or []
    sitelinks = _wikidata_sitelink_counts(
        [item.get("id") for item in candidates if item.get("id")],
        language,
    )
    ranked = []
    for rank, item in enumerate(candidates):
        entity_id = item.get("id") or ""
        title = item.get("label") or entity_id
        aliases = item.get("aliases") or []
        ranked.append((
            _result_match_score(query, title, aliases, item.get("description") or ""),
            sitelinks.get(entity_id, 0),
            -rank,
            {
                "title": title,
                "url": item.get("concepturi") or f"https://www.wikidata.org/wiki/{entity_id}",
                "snippet": item.get("description") or "",
                "published": None,
                "authors": [],
                "source": "wikidata",
                "source_type": "knowledge_graph",
                "identifiers": {"wikidata": entity_id} if entity_id else {},
                "aliases": aliases,
                "relevance_score": _result_match_score(query, title, aliases, item.get("description") or ""),
                "sitelink_count": sitelinks.get(entity_id, 0),
            },
        ))
    results = [item for _score, _sitelinks, _rank, item in sorted(ranked, reverse=True)[: max(1, min(num, 50))]]
    return {"query": query, "source": "wikidata", "count": len(results), "results": results}


def _wikidata_sparql(sparql: str, num: int) -> dict:
    operation = re.match(r"\s*(?:PREFIX\s+\S+:\s*<[^>]+>\s*)*(\w+)", sparql, re.IGNORECASE)
    if not operation or operation.group(1).upper() not in {"SELECT", "ASK"}:
        return _empty(sparql, "wikidata_sparql", "only read-only SELECT or ASK queries are allowed")
    url = "https://query.wikidata.org/sparql?" + urlencode({"query": sparql, "format": "json"})
    # The query service refuses some browser signatures, so name the client instead.
    payload, error = _json_get(url, timeout=30, extra_headers={"User-Agent": "footnote-mcp"})
    if error or not isinstance(payload, dict):
        return _empty(sparql, "wikidata_sparql", error or "invalid Wikidata SPARQL response")
    if "boolean" in payload:
        return {
            "query": sparql,
            "source": "wikidata_sparql",
            "count": 1,
            "results": [{"boolean": bool(payload["boolean"])}],
            "variables": [],
        }
    bindings = ((payload.get("results") or {}).get("bindings") or [])[: max(1, min(num, 100))]
    rows = [{key: value.get("value") for key, value in row.items()} for row in bindings]
    return {
        "query": sparql,
        "source": "wikidata_sparql",
        "count": len(rows),
        "results": rows,
        "variables": (payload.get("head") or {}).get("vars") or [],
    }


def encyclopedia_search(
    query: str,
    source: str = "auto",
    num: int = 10,
    lang: str = "en",
    sparql: str = "",
) -> dict:
    """Search Wikipedia/Wikidata, with optional read-only Wikidata SPARQL."""
    source = (source or "auto").lower()
    if sparql:
        return _wikidata_sparql(sparql, num)
    if source == "wikipedia":
        return _wikipedia_search(query, num, lang)
    if source == "wikidata":
        return _wikidata_search(query, num, lang)
    if source != "auto":
        return _empty(query, source, f"unsupported source: {source}")

    per_source = max(3, min(num, 25))
    responses = [_wikipedia_search(query, per_source, lang), _wikidata_search(query, per_source, lang)]
    results = _dedupe(_round_robin(responses), num)
    errors = {response["source"]: response["error"] for response in responses if response.get("error")}
    output = {
        "query": query,
        "source": "auto",
        "sources": ["wikipedia", "wikidata"],
        "count": len(results),
        "results": results,
    }
    if errors:
        output["errors"] = errors
    return output
