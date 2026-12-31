"""Route searches and normalize discovery results for research."""

import re
from urllib.parse import urlparse

from footnote_mcp import providers as specialized_sources
from footnote_mcp.providers.api import _freshness_window
from footnote_mcp.providers.router import search_with_status
from footnote_mcp.research.semantic import semantic_rerank
from footnote_mcp.verification.classify import classify_source


def web_search(
    query: str,
    lang: str = "en",
    num: int = 10,
    provider: str = "auto",
    semantic: bool = False,
    source: str = "web",
    freshness: str = "",
    kind: str = "",
    sparql: str = "",
) -> dict:
    """Route specialized searches explicitly and preserve provider-specific metadata."""
    if source == "news":
        if provider != "auto" or semantic:
            raise ValueError("semantic and provider apply only to web search")
        news = web_search(query, lang, num, "news", freshness=freshness or "week")
        # With no article in the feed, any page dated within the period is the next best thing.
        return news if news["count"] else web_search(query, lang, num, freshness=freshness or "week")
    if source != "web" and (freshness or semantic or provider != "auto"):
        raise ValueError("freshness, semantic and provider apply only to web search")
    if kind and source != "github":
        raise ValueError("kind requires source=github")
    if sparql and source not in {"wikidata", "encyclopedia"}:
        raise ValueError("sparql requires source=wikidata or encyclopedia")
    if source == "github":
        return specialized_sources.github_search(query, kind=kind or "repositories", num=num)
    if source in {"papers", "crossref", "arxiv"}:
        backend = "auto" if source == "papers" else source
        return specialized_sources.papers_search(query, source=backend, num=num, lang=lang)
    if source in {"encyclopedia", "wikipedia", "wikidata"}:
        backend = "auto" if source == "encyclopedia" else source
        return specialized_sources.encyclopedia_search(
            query, source=backend, num=num, lang=lang, sparql=sparql
        )
    if source != "web":
        raise ValueError(f"Unknown search source: {source}")
    window = _freshness_window(freshness)
    if freshness and not window:
        raise ValueError("Use day, week, month or year for freshness")
    candidates = max(num * 2, 15) if semantic else num
    results, status = search_with_status(query, num=candidates, lang=lang, provider=provider, freshness=window)

    reranked = False
    if semantic and results:
        ranked = semantic_rerank(query, results)
        if any("semantic_score" in r for r in ranked):
            results, reranked = ranked, True

    results = results[:num]
    return {
        "query": query,
        "provider": provider,
        "semantic": reranked,
        **({"window": window} if window else {}),
        "provider_status": status,
        "count": len(results),
        "results": [
            {
                "title": r["title"],
                "url": r["url"],
                "source_type": classify_source(r["url"]),
                "snippet": r["snippet"],
                "score": r["score"],
                "engines": r["engines"],
                **({"published": r["published"]} if "published" in r else {}),
                **({"attributions": r["attributions"]} if "attributions" in r else {}),
                **({"licenses": r["licenses"]} if "licenses" in r else {}),
                **({"semantic_score": r["semantic_score"]} if "semantic_score" in r else {}),
            }
            for r in results
        ],
    }


_PAPER_HINTS = {
    "arxiv",
    "crossref",
    "doi",
    "journal",
    "paper",
    "papers",
    "publication",
    "research study",
    "scientific",
    "исследование",
    "статья",
    "публикация",
    "научн",
}
_ENCYCLOPEDIA_HINTS = {
    "who is",
    "what is",
    "history of",
    "biography",
    "capital of",
    "wikidata",
    "wikipedia",
    "кто такой",
    "кто такая",
    "что такое",
    "история",
    "биография",
    "столица",
}
_GITHUB_HINTS = {
    "github",
    "repository",
    "repo",
    "source code",
    "release",
    "pull request",
    "issue",
    "репозитор",
    "исходный код",
    "релиз",
}
_ARCHIVE_HINTS = {
    "archive",
    "archived",
    "wayback",
    "common crawl",
    "old version",
    "dead link",
    "архив",
    "старая версия",
    "недоступная ссылка",
}


def _contains_hint(query: str, hints: set[str]) -> bool:
    lowered = query.lower()
    for hint in hints:
        if hint.isascii() and re.fullmatch(r"[a-z0-9_]+", hint):
            if re.search(rf"\b{re.escape(hint)}\b", lowered):
                return True
        elif hint in lowered:
            return True
    return False


def _query_url(query: str) -> str:
    match = re.search(r"https?://[^\s<>\"]+", query)
    if match:
        return match.group(0).rstrip(".,;:!?)")
    stripped = query.strip()
    if " " not in stripped and urlparse(f"https://{stripped}").hostname and "." in stripped:
        return stripped
    return ""


def select_discovery_sources(query: str, requested: list[str] | None = None) -> list[str]:
    """Choose intent-level sources; an explicit list always wins."""
    allowed = {"web", "news", "papers", "encyclopedia", "github", "archive"}
    if requested:
        selected = []
        for source in requested:
            normalized = str(source).lower()
            if normalized in allowed and normalized not in selected:
                selected.append(normalized)
        return selected or ["web"]

    selected = ["web"]
    if _contains_hint(query, _PAPER_HINTS):
        selected.append("papers")
    if _contains_hint(query, _ENCYCLOPEDIA_HINTS):
        selected.append("encyclopedia")
    if _contains_hint(query, _GITHUB_HINTS):
        selected.append("github")
    if _query_url(query) and _contains_hint(query, _ARCHIVE_HINTS):
        selected.append("archive")
    return selected


def _discovery_shape(result: dict, source_name: str, rank: int) -> dict | None:
    url = result.get("url") or ""
    title = result.get("title") or url
    if not url or not title:
        return None
    return {
        "title": title,
        "url": url,
        "snippet": result.get("snippet") or result.get("summary") or "",
        "score": round(1.0 / max(rank, 1), 3),
        "engines": [result.get("source") or source_name],
    }


def discover_sources(
    query: str,
    *,
    lang: str = "en",
    requested: list[str] | None = None,
    provider: str = "auto",
    num: int = 20,
) -> tuple[list[dict], list[str], dict[str, str]]:
    """Run routed discovery and normalize every backend for the fetch pipeline."""
    routed = select_discovery_sources(query, requested)
    per_source = max(3, min(num, 10))
    responses: dict[str, dict] = {}
    for source_name in routed:
        if source_name == "web":
            responses[source_name] = web_search(query, lang=lang, num=per_source, provider=provider)
        elif source_name == "news":
            responses[source_name] = web_search(query, lang=lang, num=per_source, source="news")
        elif source_name == "papers":
            responses[source_name] = specialized_sources.papers_search(query, num=per_source, lang=lang)
        elif source_name == "encyclopedia":
            responses[source_name] = specialized_sources.encyclopedia_search(query, num=per_source, lang=lang)
        elif source_name == "github":
            responses[source_name] = specialized_sources.github_search(query, num=per_source)
        elif source_name == "archive":
            responses[source_name] = specialized_sources.archive_search(
                _query_url(query) or query,
                num=per_source,
                lang=lang,
            )

    merged = []
    seen = set()
    errors = {}
    direct_url = _query_url(query)
    if direct_url:
        normalized_url = direct_url if direct_url.startswith("http") else f"https://{direct_url}"
        merged.append(
            {
                "title": normalized_url,
                "url": normalized_url,
                "snippet": "Direct source supplied in the research query.",
                "score": 1.0,
                "engines": ["direct"],
            }
        )
        seen.add(normalized_url.split("#", 1)[0].rstrip("/").lower())
    for source_name in routed:
        response = responses[source_name]
        if response.get("error"):
            errors[source_name] = response["error"]
    max_results = max((len(response.get("results") or []) for response in responses.values()), default=0)
    for index in range(max_results):
        for source_name in routed:
            response = responses[source_name]
            items = response.get("results") or []
            if index >= len(items):
                continue
            item = items[index]
            rank = index + 1
            normalized = _discovery_shape(item, source_name, rank)
            if not normalized:
                continue
            identity = normalized["url"].split("#", 1)[0].rstrip("/").lower()
            if identity in seen:
                continue
            seen.add(identity)
            merged.append(normalized)
            if len(merged) >= num:
                return merged, routed, errors
    return merged, routed, errors
