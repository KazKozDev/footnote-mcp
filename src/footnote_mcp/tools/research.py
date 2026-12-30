"""Budget and discovery settings for iterative research."""

from footnote_mcp.research.models import ResearchBudget
from footnote_mcp.research.pipeline import run_deep_research
from footnote_mcp.research.planner import ollama_json_call
from footnote_mcp.tools.search import discover_sources


def web_deep_search(
    query: str,
    lang: str = "en",
    sources: list[str] | None = None,
    provider: str = "auto",
    num: int = 20,
    model: str | None = None,
    max_iterations: int = 4,
    max_fetch: int | None = None,
    entailment_backend: str = "heuristic",
) -> dict:
    """Run iterative gap-driven research and return only verified evidence context."""
    fetch_limit = max(8, max_fetch if max_fetch is not None else num)
    budget = ResearchBudget(
        max_iterations=max(1, max_iterations),
        initial_fetch=min(8, fetch_limit),
        max_fetch=fetch_limit,
    )
    result = run_deep_research(
        query,
        discover=discover_sources,
        lang=lang,
        requested_sources=sources,
        provider=provider,
        model_json=ollama_json_call(model),
        budget=budget,
        entailment_backend=entailment_backend,
        entailment_model=model,
    )
    result.update({"query": query, "provider": provider, "model": model})
    return result
