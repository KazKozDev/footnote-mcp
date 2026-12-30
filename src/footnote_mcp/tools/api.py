"""Typed public MCP boundary. Keep provider-specific fields in structured results."""

from typing import Annotated, Any, Literal, TypeVar

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field

from footnote_mcp.extraction import files
from footnote_mcp.providers import archive
from footnote_mcp.verification import corroboration, entailment, spans

from . import read, research, search

Backend = Literal["auto", "heuristic", "ollama", "openai", "local_nli"]
Source = Literal["web", "papers", "crossref", "arxiv", "encyclopedia", "wikipedia", "wikidata", "github"]
Positive = Annotated[int, Field(ge=1)]


class Result(BaseModel):
    model_config = ConfigDict(extra="allow")


class SearchResult(Result):
    query: str
    count: int
    results: list[dict[str, Any]]


class Page(Result):
    url: str
    text: str
    text_length: int


class ResearchResult(Result):
    context: str
    sources: list[dict[str, Any]]
    source_count: int
    answer_ready: bool
    state: dict[str, Any]


class Extraction(Result):
    url: str
    file_type: str
    cached: bool


class Verdict(Result):
    status: str
    score: float
    reason: str
    backend: str


class Excerpt(BaseModel):
    source_url: str
    text: str


class Corroboration(Result):
    claim: str
    verdict: str
    agreement: float
    per_source: list[dict[str, Any]]


class Span(Result):
    start: int
    end: int
    text: str
    score: float


class Citation(Result):
    claim: str
    spans: list[Span]
    best_score: float


T = TypeVar("T", bound=Result)


def _result(model: type[T], data: dict) -> T:
    if data.get("error"):
        raise ToolError(str(data["error"]))
    return model.model_validate(data)


def web_search(
    query: str,
    lang: str = "en",
    num: Positive = 10,
    provider: str = "auto",
    semantic: bool = False,
    source: Source = "web",
    freshness: Literal["day", "week", "month", "year"] | None = None,
    kind: Literal["repositories", "issues", "code", "commits"] | None = None,
    sparql: str = "",
) -> SearchResult:
    """Find sources. Use freshness for web, kind for GitHub and sparql for Wikidata. Read pages before citing."""
    try:
        data = search.web_search(
            query, lang, num, provider, semantic, source, freshness or "", kind or "", sparql
        )
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    return _result(SearchResult, data)


def web_read(url: str, lang: str = "en", use_cache: bool = True) -> Page:
    """Read page text, source classification and fetch metadata with automatic browser fallback."""
    return _result(Page, read.web_read(url, lang, use_cache))


def web_deep_search(
    query: str,
    lang: str = "en",
    sources: list[Literal["web", "papers", "encyclopedia", "github", "archive"]] | None = None,
    provider: str = "auto",
    num: Positive = 20,
    model: str | None = None,
    max_iterations: Positive = 4,
    max_fetch: Positive | None = None,
    entailment_backend: Backend = "heuristic",
) -> ResearchResult:
    """Research a question iteratively. Return verified evidence, sources and coverage gaps."""
    return _result(
        ResearchResult,
        research.web_deep_search(
            query,
            lang,
            list(sources) if sources else None,
            provider,
            num,
            model,
            max_iterations,
            max_fetch,
            entailment_backend,
        ),
    )


def web_extract(
    url: str,
    format: Literal["auto", "html", "csv", "tsv", "xls", "xlsx", "pdf", "json"] = "auto",
    lang: str = "en",
    max_rows: Positive = 200,
    max_tables: Positive = 8,
    max_links: Positive = 50,
    use_cache: bool = True,
) -> Extraction:
    """Extract HTML tables and downloads, JSON, spreadsheets or PDF text with OCR. Auto-detect the format by default."""
    return _result(
        Extraction, files.web_extract(url, format, lang, max_rows, max_tables, max_links, use_cache)
    )


def web_archive(
    url: str,
    source: Literal["auto", "wayback", "common_crawl"] = "auto",
    num: Positive = 10,
    timestamp: str = "",
    lang: str = "en",
    fetch_text: bool = False,
) -> SearchResult:
    """Find archived captures. For Wayback, timestamp accepts YYYYMMDD or YYYYMMDDhhmmss."""
    return _result(SearchResult, archive.archive_search(url, source, num, timestamp, lang, fetch_text))


def verify_claim(
    claim: str, source_excerpt: str, backend: Backend = "auto", model: str | None = None
) -> Verdict:
    """Check whether one excerpt supports or contradicts a claim. Inspect needs_review for uncertain results."""
    return _result(Verdict, entailment.evidence_entailment(claim, source_excerpt, backend, model))


def corroborate_claim(claim: str, excerpts: list[Excerpt], backend: Backend = "heuristic") -> Corroboration:
    """Compare excerpts across sources for agreement and contradictions."""
    return _result(
        Corroboration, corroboration.corroborate_claim(claim, [x.model_dump() for x in excerpts], backend)
    )


def locate_claim_span(claim: str, source_text: str, max_spans: Positive = 3) -> Citation:
    """Locate matching sentences or table rows with character offsets and overlap scores."""
    return _result(Citation, spans.locate_claim_span(claim, source_text, max_spans))
