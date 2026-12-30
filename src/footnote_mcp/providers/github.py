"""GitHub search with optional authentication."""

from __future__ import annotations

import os
from urllib.parse import urlencode

from footnote_mcp.infrastructure.fetch import _get
from footnote_mcp.providers.shared import _empty, _result_match_score


def github_search(query: str, kind: str = "repositories", num: int = 10) -> dict:
    """Search public GitHub data without requiring authentication."""
    kind = (kind or "repositories").lower()
    endpoints = {
        "repositories": "repositories",
        "issues": "issues",
        "code": "code",
        "commits": "commits",
    }
    if kind not in endpoints:
        return _empty(query, "github", f"unsupported kind: {kind}")

    candidate_limit = max(20, min(max(num, 1) * 10, 100))
    params = {"q": query, "per_page": candidate_limit}
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        response = _get(
            f"https://api.github.com/search/{endpoints[kind]}?{urlencode(params)}",
            timeout=20,
            max_retries=1,
            extra_headers=headers,
        )
    except Exception as exc:
        return _empty(query, "github", str(exc))
    if response.status_code != 200:
        return _empty(query, "github", f"GitHub HTTP {response.status_code}")
    try:
        items = response.json().get("items") or []
    except Exception as exc:
        return _empty(query, "github", f"invalid GitHub response: {exc}")

    ranked = []
    for rank, item in enumerate(items):
        repository = item.get("repository") or {}
        owner = item.get("owner") or {}
        if kind == "repositories":
            snippet = item.get("description") or ""
            title = item.get("full_name") or item.get("name") or ""
            published = item.get("pushed_at") or item.get("updated_at")
            identifiers = {"github_id": item.get("id"), "owner": owner.get("login")}
        else:
            snippet = item.get("body") or item.get("path") or item.get("message") or ""
            title = item.get("title") or item.get("name") or item.get("sha") or ""
            published = item.get("created_at") or item.get("updated_at")
            identifiers = {"github_id": item.get("id"), "repository": repository.get("full_name")}
        result = {
                "title": title,
                "url": item.get("html_url") or "",
                "snippet": str(snippet)[:1000],
                "published": published,
                "authors": [owner.get("login")] if owner.get("login") else [],
                "source": "github",
                "source_type": {
                    "repositories": "repository",
                    "issues": "issue",
                    "code": "code",
                    "commits": "commit",
                }[kind],
                "identifiers": {key: value for key, value in identifiers.items() if value is not None},
            }
        score = _result_match_score(query, title, description=str(snippet))
        result["relevance_score"] = score
        ranked.append((score, -rank, result))
    results = [item for _score, _rank, item in sorted(ranked, reverse=True)[: max(1, min(num, 50))]]
    return {"query": query, "source": "github", "kind": kind, "count": len(results), "results": results}
