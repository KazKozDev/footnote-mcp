"""One simple tool per kind of source, so that a model can pick it by name."""

from typing import Annotated, Literal

from pydantic import Field

from footnote_mcp.providers import encyclopedia_search as find_entries
from footnote_mcp.providers import github_search as find_on_github
from footnote_mcp.providers import papers_search as find_papers
from footnote_mcp.providers.router import complete_with, has_few_matches

from . import search
from .api import Lang, Period, Query, ResultCount, SearchResult, blank_as, to_result

_LOOK_ELSEWHERE = (
    "Little was found. Before answering, search again in other words or with another tool: web_search, "
    "news_search, encyclopedia_search, papers_search or github_search."
)
# Press reports seldom repeat the words of the query, so their fit cannot be measured here.
_IF_NOT_IN_THE_PRESS = (
    "If these articles do not answer the question, search again: papers_search for research, "
    "encyclopedia_search for background, web_search for anything else."
)


def _answer(data: dict, next_step: str = "") -> SearchResult:
    return to_result(SearchResult, {**data, "next_step": next_step})


def _or_the_web(data: dict, lang: str, num: int) -> SearchResult:
    """The answer of one source, completed from the web when that source has little on the query."""
    if not has_few_matches(data["query"], data["results"]):
        return _answer(data)
    web = search.web_search(data["query"], lang, num)
    if data.get("error") and not web["results"]:
        return _answer(data, _LOOK_ELSEWHERE)
    results = complete_with(data["query"], data["results"], web["results"], num)
    note = f"failed: {data['error']}" if data.get("error") else f"{data['count']} results, few on the query"
    combined = {
        **{key: value for key, value in data.items() if key != "error"},
        "count": len(results),
        "results": results,
        "provider_status": {data["source"]: note, **web["provider_status"]},
    }
    return _answer(combined, _LOOK_ELSEWHERE if has_few_matches(data["query"], results) else "")


def news_search(
    query: Query,
    freshness: Annotated[
        Period, blank_as("week"), Field(description="How recent the articles must be.")
    ] = "week",
    lang: Lang = "en",
    num: ResultCount = 10,
) -> SearchResult:
    """Find press reports of current events, with their dates. For research articles use papers_search."""
    data = search.news_search(query, freshness, lang, num)
    return _answer(data, _IF_NOT_IN_THE_PRESS if data["results"] else _LOOK_ELSEWHERE)


def web_search_recent(
    query: Query,
    freshness: Annotated[
        Period, blank_as("month"), Field(description="How recent the pages must be.")
    ] = "month",
    lang: Lang = "en",
    num: ResultCount = 10,
) -> SearchResult:
    """Search the web for pages from the last day, week, month or year."""
    data = search.web_search(query, lang, num, freshness=freshness)
    return _answer(data, "" if data["results"] else _LOOK_ELSEWHERE)


def encyclopedia_search(
    query: Annotated[str, Field(description="Person, place, thing or topic.")],
    lang: Lang = "en",
    num: ResultCount = 10,
    source: Annotated[
        Literal["auto", "wikipedia", "wikidata"], blank_as("auto"), Field(description="auto searches both.")
    ] = "auto",
    sparql: Annotated[str, Field(description="Optional read-only SPARQL query for Wikidata.")] = "",
) -> SearchResult:
    """Look up people, places and concepts in Wikipedia and Wikidata."""
    data = find_entries(query, source, num, lang, sparql)
    return to_result(SearchResult, data) if sparql else _or_the_web(data, lang, num)


def papers_search(
    query: Annotated[str, Field(description="Topic, title or author. English finds the most.")],
    lang: Lang = "en",
    num: ResultCount = 10,
    source: Annotated[
        Literal["auto", "crossref", "arxiv"], blank_as("auto"), Field(description="auto searches both.")
    ] = "auto",
) -> SearchResult:
    """Find scientific papers, research articles, studies and preprints in Crossref and arXiv."""
    return _or_the_web(find_papers(query, source, num), lang, num)


def github_search(
    query: Query,
    kind: Annotated[
        Literal["repositories", "issues", "code", "commits"],
        blank_as("repositories"),
        Field(description="What to look for."),
    ] = "repositories",
    lang: Lang = "en",
    num: ResultCount = 10,
) -> SearchResult:
    """Find public GitHub repositories, issues, code or commits."""
    return _or_the_web(find_on_github(query, kind, num), lang, num)
