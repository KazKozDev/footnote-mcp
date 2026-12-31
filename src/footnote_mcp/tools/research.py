"""Budget and discovery settings for iterative research."""

from footnote_mcp.research.models import ResearchBudget
from footnote_mcp.research.pipeline import run_deep_research
from footnote_mcp.research.planner import ollama_json_call
from footnote_mcp.tools.search import discover_sources

# Tried when the first round finds little. The web is asked again by its own fallback.
_WIDER_SOURCES = ("news", "encyclopedia", "papers", "github")
_CALLER_LED_LIMITS = {
    "max_fetch_seconds": 15,
    "max_structured_files": 2,
    "max_elapsed_seconds": 55,
    "initial_chunks_per_requirement": 24,  # enough to pick from several pages
}
_READ_PASSAGES = (
    "Answer from `passages`: they are exact source text, but nothing in them has been verified. Check each "
    "fact you use with verify_claim. If something is missing, call this tool again with new `queries`."
)


def web_deep_search(
    query: str,
    queries: list[str] | None = None,
    lang: str = "en",
    sources: list[str] | None = None,
    provider: str = "auto",
    num: int = 20,
    model: str | None = None,
    max_iterations: int = 4,
    max_fetch: int | None = None,
    entailment_backend: str = "heuristic",
) -> dict:
    """Find and read sources; return verified facts and the best unverified passages."""
    fetch_limit = max_fetch if max_fetch is not None else max(8, num)
    model_json = ollama_json_call(model)
    # A client waits for this answer, often for no more than a minute.
    limits = {} if model_json else _CALLER_LED_LIMITS
    budget = ResearchBudget(
        max_iterations=max(1, max_iterations),
        initial_fetch=min(8, fetch_limit),
        max_fetch=fetch_limit,
        **limits,
    )
    result = run_deep_research(
        query,
        queries=[text for text in map(str.strip, queries or []) if text] or None,
        discover=discover_sources,
        lang=lang,
        requested_sources=sources,
        provider=provider,
        model_json=model_json,
        budget=budget,
        entailment_backend=entailment_backend,
        entailment_model=model,
        widen_to=_WIDER_SOURCES,
    )
    if not result["answer_ready"] and result.get("passages"):
        result["next_step"] = _READ_PASSAGES
    result.update({"query": query, "provider": provider, "model": model})
    return result
