"""Typed public MCP boundary. Keep provider-specific fields in structured results."""

from typing import Annotated, Any, Literal, TypeVar

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field

from footnote_mcp.extraction import files
from footnote_mcp.providers import archive
from footnote_mcp.verification import corroboration, entailment, spans

from . import read, research, search

Backend = Literal["auto", "heuristic", "ollama", "openai", "local_nli"]
Source = Literal["web", "news", "papers", "crossref", "arxiv", "encyclopedia", "wikipedia", "wikidata", "github"]
Positive = Annotated[int, Field(ge=1)]
Provider = Annotated[
    str,
    Field(
        description="auto, or one search provider: searxng, tavily, brave, ollama, exa, parallel, news, wiby, marginalia or scrape."
    ),
]
Url = Annotated[str, Field(description="Public http or https URL.")]
Lang = Annotated[str, Field(description="Two-letter language code, such as en or ru.")]
UseCache = Annotated[
    bool, Field(description="Set to false to fetch the page again instead of using the local copy.")
]
Claim = Annotated[
    str, Field(description="One factual statement to check, with its numbers, dates and units.")
]
JudgeBackend = Annotated[
    Backend,
    Field(
        description=(
            "How to judge. auto and heuristic compare words and numbers offline and do not understand negation; "
            "ollama, openai and local_nli use a configured model."
        )
    ),
]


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
    passages: list[dict[str, str]] = []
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
    source_url: str = Field(description="URL the excerpt was taken from.")
    text: str = Field(description="Exact text copied from that source.")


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
    query: Annotated[str, Field(description="What to search for.")],
    lang: Lang = "en",
    num: Annotated[int, Field(ge=1, description="Maximum number of results.")] = 10,
    provider: Provider = "auto",
    semantic: Annotated[
        bool, Field(description="Reorder results by meaning. Needs an embedding model.")
    ] = False,
    source: Annotated[
        Source,
        Field(
            description="Where to search. news returns dated articles from the last week, or from freshness; papers covers crossref and arxiv; encyclopedia covers wikipedia and wikidata."
        ),
    ] = "web",
    freshness: Annotated[
        Literal["day", "week", "month", "year"] | None,
        Field(description="Only results from this period. Works with source=web or news."),
    ] = None,
    kind: Annotated[
        Literal["repositories", "issues", "code", "commits"] | None,
        Field(description="What to find on GitHub. Works with source=github."),
    ] = None,
    sparql: Annotated[str, Field(description="Read-only SPARQL query. Works with source=wikidata.")] = "",
) -> SearchResult:
    """Find sources. Use source=news for current events, freshness for web, kind for GitHub and sparql for Wikidata. Read pages before citing."""
    try:
        data = search.web_search(
            query, lang, num, provider, semantic, source, freshness or "", kind or "", sparql
        )
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    return _result(SearchResult, data)


def web_read(url: Url, lang: Lang = "en", use_cache: UseCache = True) -> Page:
    """Read page text, source classification and fetch metadata with automatic browser fallback."""
    return _result(Page, read.web_read(url, lang, use_cache))


def web_deep_search(
    query: Annotated[str, Field(description="The question to research.")],
    queries: Annotated[
        list[str] | None,
        Field(
            max_length=6,
            description=(
                "Your own search queries, one for each part of the question. Recommended for questions with "
                "several parts, and for a second call that fills gaps."
            ),
        ),
    ] = None,
    lang: Lang = "en",
    sources: Annotated[
        list[Literal["web", "news", "papers", "encyclopedia", "github", "archive"]] | None,
        Field(description="Where to look. Use news for current events. Leave out to choose automatically."),
    ] = None,
    provider: Provider = "auto",
    num: Annotated[int, Field(ge=1, description="Search results to consider per query.")] = 20,
    model: Annotated[
        str | None,
        Field(
            description="Optional Ollama model that plans further rounds and extracts facts on the server. Leave it out to do this yourself from the passages."
        ),
    ] = None,
    max_iterations: Annotated[int, Field(ge=1, description="Maximum number of research rounds. More than one needs an Ollama model.")] = 4,
    max_fetch: Annotated[Positive | None, Field(description="Maximum number of pages to fetch.")] = None,
    entailment_backend: JudgeBackend = "heuristic",
) -> ResearchResult:
    """Search, read several pages and return the passages that fit a question best.

    Facts proven automatically are in `context`. When `answer_ready` is false, answer from `passages`:
    exact source text that still has to be checked with verify_claim.
    """
    return _result(
        ResearchResult,
        research.web_deep_search(
            query,
            queries,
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
    url: Url,
    format: Annotated[
        Literal["auto", "html", "csv", "tsv", "xls", "xlsx", "pdf", "json"],
        Field(description="File format. auto detects it."),
    ] = "auto",
    lang: Lang = "en",
    max_rows: Annotated[int, Field(ge=1, description="Maximum rows per table.")] = 200,
    max_tables: Annotated[int, Field(ge=1, description="Maximum tables from an HTML page.")] = 8,
    max_links: Annotated[int, Field(ge=1, description="Maximum download links from an HTML page.")] = 50,
    use_cache: UseCache = True,
) -> Extraction:
    """Extract HTML tables and downloads, JSON, spreadsheets or PDF text with OCR. Auto-detect the format by default."""
    return _result(
        Extraction, files.web_extract(url, format, lang, max_rows, max_tables, max_links, use_cache)
    )


def web_archive(
    url: Annotated[str, Field(description="URL or host pattern to look up.")],
    source: Annotated[
        Literal["auto", "wayback", "common_crawl"], Field(description="Archive to search. auto uses both.")
    ] = "auto",
    num: Annotated[int, Field(ge=1, description="Maximum number of captures.")] = 10,
    timestamp: Annotated[
        str, Field(description="Closest Wayback capture to this time, as YYYYMMDD or YYYYMMDDhhmmss.")
    ] = "",
    lang: Lang = "en",
    fetch_text: Annotated[bool, Field(description="Also return the text of the archived page.")] = False,
) -> SearchResult:
    """Find archived captures. For Wayback, timestamp accepts YYYYMMDD or YYYYMMDDhhmmss."""
    return _result(SearchResult, archive.archive_search(url, source, num, timestamp, lang, fetch_text))


def verify_claim(
    claim: Claim,
    source_excerpt: Annotated[
        str, Field(description="The full exact text to check against, copied from the source.")
    ],
    backend: JudgeBackend = "auto",
    model: Annotated[str | None, Field(description="Judge model for the ollama and openai backends.")] = None,
) -> Verdict:
    """Check whether one excerpt supports or contradicts a claim. Inspect needs_review for uncertain results."""
    return _result(Verdict, entailment.evidence_entailment(claim, source_excerpt, backend, model))


def corroborate_claim(
    claim: Claim,
    excerpts: Annotated[list[Excerpt], Field(description="Excerpts from different sources.")],
    backend: JudgeBackend = "heuristic",
) -> Corroboration:
    """Compare excerpts across sources for agreement and contradictions."""
    return _result(
        Corroboration, corroboration.corroborate_claim(claim, [x.model_dump() for x in excerpts], backend)
    )


def locate_claim_span(
    claim: Claim,
    source_text: Annotated[str, Field(description="Source text to search in.")],
    max_spans: Annotated[int, Field(ge=1, description="Maximum number of passages.")] = 3,
) -> Citation:
    """Locate matching sentences or table rows with character offsets and overlap scores."""
    return _result(Citation, spans.locate_claim_span(claim, source_text, max_spans))
