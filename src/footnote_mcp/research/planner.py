"""Decompose a question and plan follow-up queries for unmet requirements."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, replace
from typing import Any

from footnote_mcp.research.models import (
    _MONTHS,
    _SUPPORTING_STEP,
    JSONCall,
    ResearchRequirement,
    ResearchState,
    _norm,
    _optional_text,
    _string_map,
)
from footnote_mcp.verification.entailment import (
    _extract_json_object,
)


def ollama_json_call(model: str | None = None, timeout: int = 60, retries: int = 2) -> JSONCall | None:
    """Build a strict JSON caller; return None when no research model is configured."""
    selected = model or os.getenv("FOOTNOTE_RESEARCH_MODEL") or os.getenv("OLLAMA_MODEL")
    if not selected:
        return None

    def call(messages: list[dict[str, str]]) -> dict[str, Any]:
        import ollama

        deadline = time.monotonic() + max(1, timeout)
        attempt_messages = list(messages)
        last_error: Exception | None = None
        for attempt in range(retries + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"research model call exceeded {timeout}s total deadline")
            client = ollama.Client(timeout=max(1, remaining))
            response = client.chat(
                model=selected,
                messages=attempt_messages,
                format="json",
                think=False,
                options={"temperature": 0},
            )
            content = response.message.content or ""
            parsed = _extract_json_object(content)
            if parsed:
                return parsed
            last_error = ValueError("research model returned invalid JSON")
            if attempt < retries:
                attempt_messages = [
                    *messages,
                    {"role": "assistant", "content": content[:4000]},
                    {"role": "user", "content": "Return exactly one valid JSON object and no other text."},
                ]
        raise last_error or ValueError("research model returned invalid JSON")

    return call


def _heuristic_requirement(query: str) -> ResearchRequirement:
    exhaustive = bool(re.search(r"\b(all|every|complete list|which countries|what companies)\b", query, re.I))
    return ResearchRequirement(
        id="r1",
        text=query.strip(),
        completion_rule="all_items" if exhaustive else "single",
        gap=query.strip(),
    )


def _classify_necessity(text: str, declared: Any = "") -> str:
    """Demote filter/exclusion steps: they consume evidence, they do not gather it."""
    if _SUPPORTING_STEP.search(str(text or "")):
        return "supporting"
    return "supporting" if str(declared or "").strip().casefold() == "supporting" else "required"


def _aggregation_plan(query: str) -> dict[str, Any]:
    """Recognize list operations that must be executed deterministically."""
    normalized = _norm(query)
    if "more than once" in normalized:
        return {"operation": "group_count_filter", "group_by": "entity", "operator": ">", "threshold": 1}
    match = re.search(r"\bat least\s+(\d+)\b", normalized)
    if match:
        return {
            "operation": "group_count_filter", "group_by": "entity",
            "operator": ">=", "threshold": int(match.group(1)),
        }
    if re.search(
        r"\b(excluding|except|other than|but not|apart from|did not|never|were not|was not|without)\b",
        normalized,
    ):
        return {"operation": "set_difference", "group_by": "entity"}
    if re.search(r"\b(as well as|in addition to|common to|appear in both|intersection)\b", normalized) or re.search(
        r"\bboth\b.+\band\b", normalized
    ):
        return {"operation": "set_intersection", "group_by": "entity"}
    return {}


def _expand_repeated_period_requirements(
    query: str,
    requirements: list[ResearchRequirement],
) -> list[ResearchRequirement]:
    """Turn cross-period attendance questions into atomic event requirements."""
    query_norm = _norm(query)
    months = [month for month in _MONTHS if re.search(rf"\b{month}\b", query_norm)]
    attendance_question = bool(re.search(r"\b(absent|absence|attendance|present|missing)\b", query_norm))
    repeated_period_question = bool(re.search(r"\b(more than once|across|meetings?)\b", query_norm))
    if len(months) < 2 or not attendance_question or not repeated_period_question:
        return requirements

    target = max(
        requirements,
        key=lambda item: len(
            set(_norm(f"{item.text} {item.metric}").split())
            & {"absent", "absence", "attendance", "present", "missing"}
        ),
        default=None,
    )
    if target is None:
        return requirements
    years = re.findall(r"\b(?:19|20)\d{2}\b", query)
    year = years[0] if years else ""
    metric = target.metric if _norm(target.metric) in {"absent", "absence", "attendance", "present", "missing"} else "absent"
    entity_match = (
        re.search(r"for the ([^,?.]*?committee of the [^,?.]*?authority)", query, flags=re.I)
        or re.search(r"(?:for|of) the ([^,?.]+?(?:authority|committee|board))", query, flags=re.I)
    )
    entity = entity_match.group(1).strip() if entity_match else "committee"
    expanded = []
    for index, month in enumerate(months, 1):
        period = f"{month.title()} {year}".strip()
        expanded.append(ResearchRequirement(
            id=f"attendance_{index}_{month}",
            text=f"Each board member absent from the {entity} meeting in {period}, according to official meeting minutes",
            subject=entity,
            metric=metric,
            period=period,
            unit="",
            scope={"organization": entity},
            predicate=metric,
            qualifiers={"period": period},
            completion_rule="all_items",
            gap=f"{entity} {period} meeting minutes absent members",
        ))
    return expanded


def requirements_from_queries(queries: list[str]) -> list[ResearchRequirement]:
    """Take the caller's own breakdown of the question, one requirement per query."""
    return [replace(_heuristic_requirement(text), id=f"q{index}") for index, text in enumerate(queries, 1)]


def decompose_requirements(query: str, model_json: JSONCall | None = None) -> tuple[list[ResearchRequirement], str, str]:
    """Create explicit verifiable requirements without inventing missing targets."""
    if model_json is None:
        requirement = _heuristic_requirement(query)
        requirements = _expand_repeated_period_requirements(query, [requirement])
        return requirements, "set" if requirement.completion_rule == "all_items" else "single", ""
    prompt = [{
        "role": "user",
        "content": (
            "Decompose the research question into independently verifiable requirements. Return JSON with "
            "'answer_type' ('single' or 'set') and 'requirements'. Each requirement must contain: id, text, "
            "subject, metric, period, unit, scope (object), predicate, qualifiers (object), "
            "completion_rule ('single', 'count', or 'all_items'), necessity, and optional "
            "expected_count. Set necessity to 'required' for a requirement that needs its own source "
            "document, and to 'supporting' for a step that only filters or excludes items already "
            "gathered by another requirement. "
            "Scope may contain only literal organization, dataset, jurisdiction, source, or "
            "geography names that an authoritative document should state; otherwise use an empty object. "
            "Do not put entity types such as Country/Person or logical conditions in scope. Do not answer the "
            "question and do not invent a period or unit.\n\nQUESTION:\n" + query
        ),
    }]
    try:
        payload = model_json(prompt)
    except Exception as exc:
        requirement = _heuristic_requirement(query)
        return [requirement], "set" if requirement.completion_rule == "all_items" else "single", str(exc)
    requirements = []
    for index, row in enumerate(payload.get("requirements") or [], 1):
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        rule = str(row.get("completion_rule") or "single").lower()
        if rule not in {"single", "count", "all_items"}:
            rule = "single"
        expected = row.get("expected_count")
        try:
            expected = int(expected) if expected not in (None, "") else None
        except (TypeError, ValueError):
            expected = None
        requirements.append(ResearchRequirement(
            id=str(row.get("id") or f"r{index}"),
            text=text,
            subject=str(row.get("subject") or "").strip(),
            metric=str(row.get("metric") or "").strip(),
            period=_optional_text(row.get("period")),
            unit=_optional_text(row.get("unit")),
            scope=_string_map(row.get("scope"), "scope"),
            predicate=str(row.get("predicate") or row.get("metric") or "").strip(),
            qualifiers=_string_map(row.get("qualifiers"), "context"),
            completion_rule=rule,
            expected_count=expected,
            necessity=_classify_necessity(text, row.get("necessity")),
            gap=text,
        ))
        requirement = requirements[-1]
        if requirement.period and "period" not in requirement.qualifiers:
            requirement.qualifiers["period"] = requirement.period
        if requirement.unit and "unit" not in requirement.qualifiers:
            requirement.qualifiers["unit"] = requirement.unit
    if not requirements:
        requirement = _heuristic_requirement(query)
        requirements = _expand_repeated_period_requirements(query, [requirement])
        return requirements, "set" if requirement.completion_rule == "all_items" else "single", "empty requirements"
    answer_type = str(payload.get("answer_type") or "single").lower()
    requirements = _expand_repeated_period_requirements(query, requirements)
    if answer_type != "set":
        for requirement in requirements:
            if requirement.completion_rule == "all_items":
                requirement.completion_rule = "single"
    return requirements, "set" if answer_type == "set" else "single", ""


def _plan_gap_queries(
    state: ResearchState,
    model_json: JSONCall | None,
    limit: int,
) -> list[tuple[str, str]]:
    unresolved = state.unresolved()
    if not unresolved:
        return []
    if model_json is None and state.iteration > 1:
        # Nobody here can reword the question. The same words go to other sources instead.
        return [(requirement.id, requirement.text) for requirement in unresolved][:limit]
    direct_urls = re.findall(r"https?://[^\s<>\"]+", state.query)
    direct_plans = []
    if state.iteration == 1 and direct_urls:
        for requirement in unresolved:
            for url in direct_urls:
                clean_url = url.rstrip(".,;:!?) }")
                direct_plans.append((requirement.id, f"{requirement.text} {clean_url}"))
    if state.iteration == 1:
        planned = list(direct_plans)
        for requirement in unresolved:
            if requirement.id.startswith("attendance_"):
                query = f"{requirement.subject} {requirement.period} meeting minutes".strip()
            else:
                parts = [requirement.subject, requirement.metric, requirement.period, requirement.text]
                base = " ".join(dict.fromkeys(part.strip() for part in parts if part.strip()))
                # Asking for data files helps the extracting model, but buries ordinary pages.
                query = requirement.text if model_json is None else f"{base} official data table pdf csv".strip()
            if query not in state.queries and (requirement.id, query) not in planned:
                planned.append((requirement.id, query))
        return planned[:limit]
    if model_json is not None:
        compact_evidence = [
            {key: getattr(item, key) for key in ("requirement_id", "subject", "metric", "period", "value", "unit")}
            for item in state.evidence
        ]
        prompt = [{
            "role": "user",
            "content": (
                "Plan targeted web searches only for unresolved evidence gaps. Return JSON with 'queries'; each "
                "entry must contain requirement_id and query. Prefer official datasets, tables, CSV, XLSX, PDF, "
                "or primary sources when appropriate. Do not answer the question.\n\nQUESTION:\n"
                + state.query
                + "\n\nUNRESOLVED REQUIREMENTS:\n"
                + json.dumps([asdict(item) for item in unresolved], ensure_ascii=False)
                + "\n\nVERIFIED SO FAR:\n"
                + json.dumps(compact_evidence, ensure_ascii=False)
                + "\n\nALREADY USED QUERIES (do not repeat):\n"
                + json.dumps(state.queries, ensure_ascii=False)
            ),
        }]
        try:
            payload = model_json(prompt)
            planned = []
            valid_ids = {item.id for item in unresolved}
            for row in payload.get("queries") or []:
                requirement_id = str(row.get("requirement_id") or "")
                query = str(row.get("query") or "").strip()
                if requirement_id in valid_ids and query and query not in state.queries:
                    planned.append((requirement_id, query))
            if planned:
                combined = direct_plans + [item for item in planned if item not in direct_plans]
                return combined[:limit]
        except Exception as exc:
            state.diagnostics["model_errors"].append(f"query planning: {exc}")

    queries = list(direct_plans)
    for requirement in unresolved:
        base = requirement.gap or requirement.text
        suffix = "official data table csv" if state.iteration == 1 else "primary source downloadable dataset"
        query = f"{base} {suffix}".strip()
        if query in state.queries:
            query = f"{query} alternative source {state.iteration}"
        queries.append((requirement.id, query))
    return queries[:limit]
