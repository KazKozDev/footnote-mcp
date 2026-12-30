"""Aggregate verified evidence and assess coverage of the original question."""

from __future__ import annotations

import json
from typing import Any

from footnote_mcp.research.models import (
    EvidenceItem,
    JSONCall,
    ResearchRequirement,
    ResearchState,
    _norm,
)


def _compare_count(value: int, operator: str, threshold: int) -> bool:
    return {
        ">": value > threshold, ">=": value >= threshold,
        "<": value < threshold, "<=": value <= threshold, "==": value == threshold,
    }.get(operator, False)


def _candidate_entity_table(state: ResearchState) -> dict[str, dict[str, Any]]:
    """Collapse the ledger into one row per entity, keyed by normalized name.

    This is the shared table every set operation runs over, so join, intersection
    and exclusion all see the same entities rather than each re-deriving them.
    """
    table: dict[str, dict[str, Any]] = {}
    for item in state.evidence:
        entity = item.entity or item.subject
        if not entity:
            continue
        row = table.setdefault(_norm(entity), {
            "label": entity, "requirements": set(), "periods": set(), "sources": set(),
        })
        row["requirements"].add(item.requirement_id)
        row["periods"].add(item.qualifiers.get("period") or item.period or item.requirement_id)
        row["sources"].add(item.source_url)
    return table


def _aggregate_evidence(state: ResearchState) -> None:
    """Derive the answer set from the ledger with code, never with the model."""
    table = _candidate_entity_table(state)
    state.candidate_entities = [
        {
            "entity": row["label"],
            "requirements": sorted(row["requirements"]),
            "periods": sorted(row["periods"]),
            "sources": sorted(row["sources"]),
        }
        for _, row in sorted(table.items())
    ]
    operation = str(state.aggregation_plan.get("operation") or "")
    if not operation:
        state.derived_answer = []
        return
    required_ids = {item.id for item in state.requirements if item.necessity == "required"}
    supporting_ids = {item.id for item in state.requirements if item.necessity == "supporting"}
    if operation == "group_count_filter":
        operator = str(state.aggregation_plan.get("operator") or ">")
        threshold = int(state.aggregation_plan.get("threshold") or 0)
        selected = [
            row["label"] for row in table.values()
            if _compare_count(len(row["periods"]), operator, threshold)
        ]
    elif operation == "set_difference":
        # Membership comes from the requirements that gather; exclusion comes from
        # the filter steps. An entity survives only when no filter step matched it.
        selected = [
            row["label"] for row in table.values()
            if (not required_ids or row["requirements"] & required_ids)
            and not (row["requirements"] & supporting_ids)
        ]
    elif operation == "set_intersection":
        selected = [
            row["label"] for row in table.values()
            if required_ids and row["requirements"] >= required_ids
        ]
    else:
        selected = []
    state.derived_answer = sorted(dict.fromkeys(selected), key=str.casefold)


def _set_is_closed(requirement: ResearchRequirement, evidence: list[EvidenceItem]) -> bool:
    """Decide whether an exhaustive requirement may be treated as complete.

    An authoritative container (an untruncated table, an explicit attendance
    block) closes the set outright.  Absent that, a met expected_count or two
    independent documents carrying the same enumeration are the only completeness
    signals actually available, and requiring the container alone left every set
    question permanently `partially_covered`.
    """
    if any(bool(item.provenance.get("complete_set")) for item in evidence):
        return True
    if requirement.expected_count is not None and len(evidence) >= requirement.expected_count:
        return True
    enumerated = [item for item in evidence if item.provenance.get("enumeration")]
    return len({item.source_url for item in enumerated}) >= 2


def _assess_coverage(state: ResearchState, model_json: JSONCall | None = None) -> None:
    """Apply deterministic completeness rules; the model cannot declare a set complete."""
    evidence_by_requirement = {
        requirement.id: [item for item in state.evidence if item.requirement_id == requirement.id]
        for requirement in state.requirements
    }
    for requirement in state.requirements:
        evidence = evidence_by_requirement[requirement.id]
        if requirement.completion_rule == "single" and evidence:
            requirement.status = "covered"
        elif requirement.completion_rule == "count" and requirement.expected_count is not None and len(evidence) >= requirement.expected_count:
            requirement.status = "covered"
        elif requirement.completion_rule == "all_items" and evidence:
            requirement.status = "covered" if _set_is_closed(requirement, evidence) else "partially_covered"
        if requirement.status != "covered":
            requirement.gap = requirement.gap or requirement.text
    _aggregate_evidence(state)
    state.answer_ready = bool(state.evidence) and not state.blocking()
    if state.aggregation_plan and not state.derived_answer:
        # An empty derived list can be a valid answer only with explicit negative-set evidence,
        # which is not represented yet.
        state.answer_ready = False


def build_evidence_context(state: ResearchState) -> str:
    """Render only verified ledger rows into an answer context."""
    parts = []
    for index, item in enumerate(state.evidence, 1):
        parts.append(
            f"[{index}] {item.source_title}\nURL: {item.source_url}\nREQUIREMENT: {item.requirement_id}\n"
            f"SUBJECT: {item.subject}\nMETRIC: {item.metric}\nPERIOD: {item.period}\nVALUE: {item.value}\n"
            f"UNIT: {item.unit}\nCLAIM: {item.claim}\nFACT: {item.fact_quote or item.quote}\n"
            f"CONTEXT: {item.context_quote}\nPROVENANCE: {json.dumps(item.provenance, ensure_ascii=False)}"
        )
    return "\n\n".join(parts) if parts else "No verified evidence found."
