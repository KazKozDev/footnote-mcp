"""Iterative, evidence-led deep research orchestration.

This module deliberately sits above the fast search/fetch primitives.  It keeps
research state, searches unresolved requirements, ranks documents and chunks in
two separate stages, extracts structured files/tables, and admits only directly
verified evidence into the ledger.
"""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlparse

from httpx import TimeoutException

from footnote_mcp.research.coverage import (
    _aggregate_evidence,
    _assess_coverage,
    build_evidence_context,
)
from footnote_mcp.research.documents import (
    _fetch_documents,
    _rank_chunks_for_requirements,
    _rank_documents,
    fetch_research_document,
)
from footnote_mcp.research.evidence import _extract_and_verify_batch, _merge_evidence
from footnote_mcp.research.models import (
    DiscoverCall,
    FetchCall,
    JSONCall,
    ProgressCall,
    ResearchBudget,
    ResearchRequirement,
    ResearchState,
    _url_identity,
)
from footnote_mcp.research.passages import has_enough_passages, select_passages
from footnote_mcp.research.planner import (
    _aggregation_plan,
    _plan_gap_queries,
    decompose_requirements,
    requirements_from_queries,
)

_PARALLEL_SEARCHES = 3


def _stop_after_timeout(call: JSONCall) -> JSONCall:
    """Avoid spending another model timeout per stage in the same search."""
    timed_out = False

    def guarded(messages: list[dict[str, str]]) -> dict[str, Any]:
        nonlocal timed_out
        if timed_out:
            raise TimeoutError("skipped after earlier model timeout")
        try:
            return call(messages)
        except (TimeoutError, TimeoutException):
            timed_out = True
            raise

    return guarded


def run_deep_research(
    query: str,
    *,
    queries: list[str] | None = None,
    discover: DiscoverCall,
    lang: str = "en",
    requested_sources: list[str] | None = None,
    provider: str = "auto",
    model_json: JSONCall | None = None,
    budget: ResearchBudget | None = None,
    entailment_backend: str = "heuristic",
    entailment_model: str | None = None,
    fetch_fn: FetchCall = fetch_research_document,
    progress: ProgressCall | None = None,
    widen_to: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Run gap-driven research until coverage, stall, or budget exhaustion.

    ``queries`` is the caller's own breakdown of the question; it replaces planning.
    ``widen_to`` names the sources to try when the first round found little and no model
    is there to plan the next one.
    """
    budget = budget or ResearchBudget()
    started_at = time.monotonic()
    absolute_deadline = started_at + max(0.0, budget.max_elapsed_seconds)

    def emit(stage: str, **details: Any) -> None:
        if progress is not None:
            progress(stage, details)

    def deadline_exhausted() -> bool:
        return time.monotonic() >= absolute_deadline

    def unanswered() -> list[ResearchRequirement]:
        """Requirements to keep working on. Without a model, good passages are the goal."""
        if model_json is not None:
            return state.unresolved()
        return [item for item in state.unresolved() if not has_enough_passages(item, chunk_rounds)]

    if model_json is not None:
        model_json = _stop_after_timeout(model_json)
    emit("requirement_planning")
    if queries:
        requirements, answer_type, planner_error = requirements_from_queries(queries), "single", ""
    else:
        requirements, answer_type, planner_error = decompose_requirements(query, model_json)
    state = ResearchState(
        query=query, requirements=requirements, answer_type=answer_type,
        # Set operations only describe list answers. Running one for a single-answer
        # question would gate that answer on a derived list it never needs.
        aggregation_plan=_aggregation_plan(query) if answer_type == "set" else {},
    )
    emit("requirements_ready", requirements=len(requirements), answer_type=answer_type)
    if planner_error:
        state.diagnostics["model_errors"].append(f"requirement planning: {planner_error}")

    seen_documents: dict[str, dict] = {}
    fetched_identities = set()
    fetched_urls = set()
    structured_files_used = 0
    stalled_iterations = 0
    chunk_rounds: list[dict[str, list[dict]]] = []

    for iteration in range(1, budget.max_iterations + 1):
        state.iteration = iteration
        if deadline_exhausted():
            state.stop_reason = "research_deadline_exhausted"
            break
        emit("iteration_start", iteration=iteration, unresolved=len(state.unresolved()))
        planned = _plan_gap_queries(state, model_json, budget.max_queries_per_iteration)
        if not planned:
            state.stop_reason = "requirements_covered" if state.answer_ready else "no_queries"
            break
        if deadline_exhausted():
            state.stop_reason = "research_deadline_exhausted"
            break
        emit("queries_ready", iteration=iteration, queries=len(planned))

        iteration_candidates = []
        iteration_errors = {}
        open_requirements = unanswered()
        open_ids = {item.id for item in open_requirements}
        planned = [item for item in planned if item[0] in open_ids]
        # Without a model the second round widens the sources; later ones read what is left.
        widen = model_json is None and iteration == 2 and not requested_sources and bool(widen_to)
        round_sources = list(widen_to) if widen else requested_sources
        fresh = [item for item in dict.fromkeys(planned) if widen or item[1] not in state.queries]

        def search(search_query: str, results: int = max(20, budget.initial_fetch + iteration * budget.fetch_growth)):
            if deadline_exhausted():
                return [], [], {}
            return discover(
                search_query, lang=lang, requested=round_sources, provider=provider, num=results
            )

        with ThreadPoolExecutor(max_workers=_PARALLEL_SEARCHES) as pool:
            found = list(pool.map(search, [search_query for _, search_query in fresh]))
        for (requirement_id, search_query), (discovered, routed, errors) in zip(fresh, found, strict=True):
            if search_query not in state.queries:
                state.queries.append(search_query)
            requirement = next(item for item in state.requirements if item.id == requirement_id)
            requirement.queries.append(search_query)
            embedded_urls = [url.rstrip(".,;:!?) }") for url in re.findall(r"https?://[^\s<>\"]+", search_query)]
            for direct_url in embedded_urls:
                iteration_candidates.append({
                    "title": f"Direct source: {urlparse(direct_url).hostname or direct_url}",
                    "url": direct_url,
                    "snippet": requirement.text,
                    "score": 1.0,
                    "engines": ["direct_url"],
                    "requirement_id": requirement_id,
                    "research_query": search_query,
                })
            state.routed_sources = sorted(set(state.routed_sources) | set(routed))
            iteration_errors.update({f"{requirement_id}:{key}": value for key, value in errors.items()})
            for document in discovered:
                item = dict(document)
                item["requirement_id"] = requirement_id
                item["research_query"] = search_query
                iteration_candidates.append(item)

        if deadline_exhausted():
            state.stop_reason = "research_deadline_exhausted"
            break
        emit("discovery_complete", iteration=iteration, candidates=len(iteration_candidates))

        state.discovery_errors.update(iteration_errors)
        funnel = state.diagnostics["funnel"]
        funnel["candidates"] += len(iteration_candidates)
        for document in iteration_candidates:
            identity = _url_identity(document.get("url", ""))
            if not identity:
                continue
            if identity not in seen_documents:
                seen_documents[identity] = {
                    **document,
                    "requirements": [document["requirement_id"]],
                    "research_queries": [document.get("research_query", "")],
                    "query_hits": 1,
                }
            else:
                current = seen_documents[identity]
                current["query_hits"] += 1
                current["requirements"] = sorted(set(current["requirements"]) | {document["requirement_id"]})
                current["research_queries"] = list(dict.fromkeys([
                    *current.get("research_queries", []),
                    document.get("research_query", ""),
                ]))
                current["engines"] = sorted(set(current.get("engines", [])) | set(document.get("engines", [])))
                if len(document.get("snippet", "")) > len(current.get("snippet", "")):
                    current["snippet"] = document["snippet"]
        funnel["deduplicated_documents"] = len(seen_documents)

        fetch_budget = min(
            budget.initial_fetch + (iteration - 1) * budget.fetch_growth,
            budget.max_fetch - len(fetched_identities),
        )
        ranked_by_requirement = {}
        for requirement in open_requirements:
            candidates = [
                document for identity, document in seen_documents.items()
                if identity not in fetched_identities and requirement.id in document.get("requirements", [])
            ]
            ranked_by_requirement[requirement.id] = _rank_documents(
                requirement, candidates, max(1, fetch_budget), lang
            )
        selected_documents = []
        selected_ids = set()
        # Requirement round-robin prevents one easy/high-scoring gap from consuming
        # the entire fetch budget while another requirement receives no document.
        depth = 0
        while len(selected_documents) < fetch_budget:
            added_at_depth = False
            for requirement in open_requirements:
                ranked = ranked_by_requirement.get(requirement.id, [])
                if depth >= len(ranked):
                    continue
                document = ranked[depth]
                identity = _url_identity(document.get("url", ""))
                if identity in selected_ids:
                    continue
                selected_ids.add(identity)
                selected_documents.append(document)
                added_at_depth = True
                if len(selected_documents) >= fetch_budget:
                    break
            if not added_at_depth and all(
                depth >= len(ranked_by_requirement.get(requirement.id, [])) - 1
                for requirement in open_requirements
            ):
                break
            depth += 1
        funnel["relevant_documents"] += len(selected_documents)
        funnel["fetch_attempts"] += len(selected_documents)

        remaining_files = max(0, budget.max_structured_files - structured_files_used)
        fetched = _fetch_documents(
            selected_documents,
            lang=lang,
            max_rows=budget.max_rows_per_table,
            structured_file_budget=remaining_files,
            fetch_fn=fetch_fn,
            deadline=min(absolute_deadline, time.monotonic() + budget.max_fetch_seconds),
            per_document_timeout=budget.per_document_timeout,
            per_file_timeout=budget.per_file_timeout,
        )
        if deadline_exhausted():
            state.stop_reason = "research_deadline_exhausted"
            break
        fetched_identities.update(_url_identity(item.get("url", "")) for item in fetched if item.get("url"))
        fetched_urls.update(item.get("url", "") for item in fetched if item.get("url"))
        state.seen_urls = sorted(fetched_urls)
        successful = [item for item in fetched if item.get("success")]
        funnel["successful_fetches"] += len(successful)
        new_structured_rows = sum(int(item.get("structured_rows") or 0) for item in successful)
        funnel["structured_rows"] += new_structured_rows
        structured_files_used += sum(bool(item.get("parent_url")) for item in successful)
        emit(
            "fetch_complete",
            iteration=iteration,
            attempted=len(selected_documents),
            successful=len(successful),
        )

        chunk_limit = min(
            budget.initial_chunks_per_requirement + (iteration - 1) * budget.chunk_growth,
            budget.max_chunks_per_requirement,
        )
        ranked_chunks = _rank_chunks_for_requirements(
            state.unresolved(),
            successful,
            lang=lang,
            top_k=chunk_limit,
            deadline=absolute_deadline,
        )
        chunk_rounds.append(ranked_chunks)
        funnel["ranked_chunks"] += sum(len(items) for items in ranked_chunks.values())

        if deadline_exhausted():
            state.stop_reason = "research_deadline_exhausted"
            break
        emit(
            "evidence_extraction",
            iteration=iteration,
            requirements=len(state.unresolved()),
            chunks=sum(len(items) for items in ranked_chunks.values()),
        )
        iteration_verified, iteration_contradictions, extracted_count = _extract_and_verify_batch(
            state.unresolved(),
            ranked_chunks,
            iteration=iteration,
            model_json=model_json,
            entailment_backend=entailment_backend,
            entailment_model=entailment_model,
            state=state,
            max_context_chars=budget.max_extraction_context_chars,
        )
        added = _merge_evidence(state, iteration_verified, iteration_contradictions)
        funnel["extracted_facts"] += extracted_count
        funnel["verified_evidence"] = len(state.evidence)
        funnel["contradictions"] = len(state.contradictions)
        emit(
            "evidence_extracted",
            iteration=iteration,
            extracted=extracted_count,
            verified=added,
        )
        if deadline_exhausted():
            state.stop_reason = "research_deadline_exhausted"
            break
        _assess_coverage(state, model_json)
        emit(
            "coverage_assessed",
            iteration=iteration,
            unresolved=len(state.unresolved()),
            blocking=len(state.blocking()),
            answer_ready=state.answer_ready,
        )

        state.diagnostics["iterations"].append({
            "iteration": iteration,
            "queries": len(planned),
            "candidates": len(iteration_candidates),
            "deduplicated_documents": len(seen_documents),
            "relevant_documents": len(selected_documents),
            "fetch_attempts": len(selected_documents),
            "successful_fetches": len(successful),
            "structured_rows": new_structured_rows,
            "ranked_chunks": sum(len(items) for items in ranked_chunks.values()),
            "extracted_facts": extracted_count,
            "new_verified_evidence": added,
            "contradictions": len(iteration_contradictions),
            "unresolved_requirements": [item.id for item in state.unresolved()],
            "blocking_requirements": [item.id for item in state.blocking()],
            "derived_answer": list(state.derived_answer),
            "selected_document_urls": [item.get("url", "") for item in selected_documents],
            "fetch_errors": [
                {"url": item.get("url", ""), "error": str(item.get("error") or "empty document")[:240]}
                for item in fetched if not item.get("success")
            ],
            "successful_fetch_urls": [item.get("url", "") for item in successful],
            "ranked_chunk_sources": {
                requirement_id: list(dict.fromkeys(
                    item.get("source_url", "") for item in items if item.get("source_url")
                ))[:8]
                for requirement_id, items in ranked_chunks.items()
            },
        })
        if state.answer_ready:
            state.stop_reason = "requirements_covered"
            break
        if model_json is None and not unanswered():
            state.stop_reason = "passages_found"
            break
        # Without a model progress means new pages to quote, not extracted facts.
        progressed = added > 0 or (model_json is None and bool(successful))
        stalled_iterations = 0 if progressed else stalled_iterations + 1
        if stalled_iterations >= budget.stall_limit:
            state.stop_reason = "stalled_without_new_evidence"
            break
        if len(fetched_identities) >= budget.max_fetch:
            state.stop_reason = "fetch_budget_exhausted"
            break
    else:
        state.stop_reason = "iteration_budget_exhausted"

    _aggregate_evidence(state)
    state.answer_ready = (
        bool(state.evidence)
        and not state.blocking()
        and (not state.aggregation_plan or bool(state.derived_answer))
    )
    emit(
        "research_complete",
        stop_reason=state.stop_reason,
        answer_ready=state.answer_ready,
        elapsed_seconds=round(time.monotonic() - started_at, 3),
    )
    return {
        "state": state.to_dict(),
        "context": build_evidence_context(state),
        "passages": select_passages(state.requirements, chunk_rounds),
        "sources": list({
            item.source_url: {"title": item.source_title, "url": item.source_url}
            for item in state.evidence
        }.values()),
        "source_count": len({item.source_url for item in state.evidence}),
        "context_length": len(build_evidence_context(state)),
        "answer_ready": state.answer_ready,
    }
