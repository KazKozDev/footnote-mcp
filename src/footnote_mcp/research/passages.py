"""Choose unverified source passages for the calling model to read."""

from __future__ import annotations

from collections import Counter
from itertools import chain, zip_longest

from footnote_mcp.research.models import ResearchRequirement
from footnote_mcp.verification.spans import locate_claim_span

MAX_PASSAGES = 12
MAX_PASSAGE_CHARS = 1500
_MAX_PASSAGES_PER_PAGE = 3



def _clip(query: str, text: str) -> str:
    """Cut a long text, such as a PDF page or a wide table, to the part closest to the query."""
    if len(text) <= MAX_PASSAGE_CHARS:
        return text
    spans = locate_claim_span(query, text, max_spans=1)["spans"]
    start = max(0, spans[0]["start"] - MAX_PASSAGE_CHARS // 4) if spans else 0
    return text[start : start + MAX_PASSAGE_CHARS].strip()


def select_passages(
    requirements: list[ResearchRequirement], ranked_chunks: list[dict[str, list[dict]]]
) -> list[dict[str, str]]:
    """Take the best passages of every requirement in turn, so none of them is crowded out.

    ``text`` is the exact source text, ready for ``verify_claim``.
    """
    rankings = [
        [(requirement.text, chunk) for round_chunks in ranked_chunks for chunk in round_chunks.get(requirement.id, [])]
        for requirement in requirements
    ]
    passages: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    per_page: Counter[str] = Counter()
    for query, chunk in filter(None, chain.from_iterable(zip_longest(*rankings))):
        url, text = chunk.get("source_url", ""), _clip(query, str(chunk.get("text") or "").strip())
        if not text or (url, text) in seen or per_page[url] >= _MAX_PASSAGES_PER_PAGE:
            continue
        seen.add((url, text))
        per_page[url] += 1
        passages.append({"query": query, "title": chunk.get("source_title", ""), "url": url, "text": text})
        if len(passages) == MAX_PASSAGES:
            break
    return passages
