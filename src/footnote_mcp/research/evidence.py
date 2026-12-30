"""Ground evidence in source passages and verify extracted facts."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict
from typing import Any
from urllib.parse import unquote, urlparse

from footnote_mcp.research.models import (
    _ENTITY_UNIT_TOKENS,
    _IDENTITY_SCOPE_KEYS,
    _MAGNITUDES,
    _MONTHS,
    _QUALIFIER_ABSENT,
    _QUALIFIER_CONFLICT,
    _QUALIFIER_GROUNDED,
    _SCOPE_STOPWORDS,
    _UNIT_ALIASES,
    _UNIT_DIMENSIONS,
    DEFINITION_QUESTION_RE,
    EvidenceItem,
    JSONCall,
    ResearchRequirement,
    ResearchState,
    _norm,
    _optional_text,
    _stable_id,
    _string_map,
)
from footnote_mcp.verification.entailment import (
    evidence_entailment,
)
from footnote_mcp.verification.spans import citation_units


def _field_is_grounded(value: str, quote: str) -> bool:
    wanted = _norm(value)
    source = _norm(quote)
    if not wanted:
        return True
    if wanted in source:
        return True
    tokens = [token for token in wanted.split() if len(token) > 2]
    return bool(tokens) and all(token in source for token in tokens)


def _acronym(value: str) -> str:
    words = [word for word in _norm(value).split() if word not in _SCOPE_STOPWORDS]
    return "".join(word[0] for word in words) if len(words) >= 2 else ""


def _scope_is_grounded(value: str, text: str) -> bool:
    """Accept the organization in full, by acronym, or by its distinctive majority.

    Documents shorten their own publisher ("Electoral Commission" for "New Zealand
    Electoral Commission"), so demanding every token rejects the right source.
    A majority of the name still separates it from a different body, which is what
    this check exists to do.
    """
    if _field_is_grounded(value, text):
        return True
    acronym = _acronym(value)
    if acronym and len(acronym) >= 3 and re.search(rf"\b{re.escape(acronym)}\b", _norm(text)):
        return True
    tokens = [token for token in _norm(value).split() if token not in _SCOPE_STOPWORDS]
    if len(tokens) < 3:
        return False
    # Only a contiguous run of the name counts as the same body. Sharing loose
    # tokens does not: "Other Authority" must never satisfy "Target Authority".
    source = f" {_norm(text)} "
    runs = {
        " ".join(tokens[start:start + length])
        for length in range(2, len(tokens))
        for start in range(0, len(tokens) - length + 1)
    }
    return any(f" {run} " in source for run in runs)


def _canonical_unit(text: str) -> str:
    """Map a unit label onto a canonical id; entity-shaped labels map to ''."""
    normalized = _norm(text)
    if not normalized:
        return ""
    meaningful = set(normalized.split()) - set(_MAGNITUDES)
    if meaningful and meaningful <= _ENTITY_UNIT_TOKENS:
        return ""
    found = _units_in_text(text)
    return sorted(found)[0] if found else ""


def _units_in_text(text: str) -> set[str]:
    """Collect the measurement units a piece of text actually states."""
    normalized = _norm(text)
    raw = str(text or "").casefold()
    found = set()
    for canonical, aliases in _UNIT_ALIASES:
        for alias in aliases:
            matched = (
                bool(re.search(rf"\b{re.escape(alias)}\b", normalized))
                if alias.isalpha()
                else alias in raw
            )
            if matched:
                found.add(canonical)
                break
    return found


def _period_signature(text: str) -> tuple[set[str], set[str]]:
    normalized = _norm(text)
    months = {month for month in _MONTHS if re.search(rf"\b{month}\b", normalized)}
    years = set(re.findall(r"\b(?:1[6-9]|20)\d{2}\b", str(text or "")))
    return months, years


def _period_verdict(expected: str, observed: str, grounding_text: str) -> str:
    """A period the document never states is missing context, not a mismatch."""
    if not expected:
        return _QUALIFIER_GROUNDED
    if _field_is_grounded(expected, observed) or _field_is_grounded(expected, grounding_text):
        return _QUALIFIER_GROUNDED
    expected_months, expected_years = _period_signature(expected)
    for candidate in (observed, grounding_text):
        months, years = _period_signature(candidate)
        if expected_years and years and not (expected_years & years):
            return _QUALIFIER_CONFLICT
        if expected_months and months and not (expected_months & months):
            return _QUALIFIER_CONFLICT
    return _QUALIFIER_ABSENT


def _unit_verdict(expected: str, observed: str, grounding_text: str) -> str:
    """Reject a unit the document contradicts; tolerate one it simply omits.

    The planner invents `unit` before any document is seen, so demanding that the
    label appear verbatim rejects correct facts whose unit lives in a column
    header or is implicit.  Only a rival unit of the same dimension is a defect.
    """
    if not expected:
        return _QUALIFIER_GROUNDED
    canonical = _canonical_unit(expected)
    if not canonical:
        # Entity-shaped label: the requirement counts things, it does not measure them.
        return _QUALIFIER_GROUNDED
    stated = _units_in_text(observed) | _units_in_text(grounding_text)
    if canonical in stated:
        return _QUALIFIER_GROUNDED
    dimension = _UNIT_DIMENSIONS.get(canonical)
    if dimension and any(_UNIT_DIMENSIONS.get(unit) == dimension for unit in stated):
        return _QUALIFIER_CONFLICT
    return _QUALIFIER_ABSENT


def _dump_extraction_exchange(
    requirement_id: str,
    section: str,
    payload: dict[str, Any],
    error: str,
    *,
    iteration: int,
) -> None:
    """Record what the extractor was shown and what it answered, when asked to.

    Set FOOTNOTE_EXTRACTION_DUMP to a path. Off by default: this writes whole
    document segments and is a debugging aid, not run output.
    """
    target = os.getenv("FOOTNOTE_EXTRACTION_DUMP")
    if not target:
        return
    try:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "requirement_id": requirement_id,
                "iteration": iteration,
                "section": section,
                "response": payload,
                "error": error,
            }, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _provenance_header_text(chunk: dict) -> str:
    """Surface a segment's own coordinates: column headers, captions, page headers."""
    provenance = chunk.get("provenance") or {}
    parts = [str(value) for value in provenance.get("columns") or []]
    for key in ("caption", "sheet", "page_header", "table_caption"):
        if provenance.get(key):
            parts.append(str(provenance[key]))
    if provenance.get("page"):
        parts.append(f"page {provenance['page']}")
    return " | ".join(part for part in parts if part)


def _direct_answer(question: str, chunk: dict) -> tuple[str, str] | None:
    """Match a complete definition in either order, never just keyword overlap."""
    question = re.sub(r"https?://\S+", "", question).strip().rstrip("?").strip()
    match = DEFINITION_QUESTION_RE.fullmatch(question)
    if not match:
        return None
    topic = match[1].strip()
    if not topic:
        return None
    label = re.escape(topic)
    link = r"\s+(?:is|[—–-])\s+"
    value = r"([\w][\w'’ -]{0,79})"
    # A clause that describes the answer is fine; ", B and C" would be more answers.
    clause = r"(?:, (?:with|which|where|located|situated) .+)?"
    forward = re.compile(rf"(?:the )?{label}{link}{value}{clause}", re.I)
    reverse = re.compile(rf"{value}{link}(?:the )?{label}", re.I)
    # A possessive definition needs the subject from the same document.
    metric, _, subject = topic.casefold().partition(" of ")
    path = unquote(urlparse(chunk.get("source_url", "")).path).rstrip("/").split("/")[-1]
    named_document = _norm(subject) in {_norm(path.replace("_", " ")), _norm(chunk.get("source_title"))}
    for _, _, sentence in citation_units(chunk["text"]):
        if sentence.endswith("?"):
            continue
        statement = sentence.rstrip(".!")
        found = forward.fullmatch(statement) or reverse.fullmatch(statement)
        if not found and subject and named_document:
            found = re.fullmatch(
                rf"Its {re.escape(metric)}(?:, [\w -]{{1,80}})? is {value}{clause}",
                statement, re.I,
            )
        if not found:
            continue
        answer = found[1].strip()
        if re.search(r"\b(not|no|unknown|unclear|не|нет|неизвестно|неизвестна)\b", answer, re.I):
            continue
        return sentence, answer
    return None


def _extract_and_verify_batch(
    requirements: list[ResearchRequirement],
    ranked_chunks: dict[str, list[dict]],
    *,
    iteration: int,
    model_json: JSONCall | None,
    entailment_backend: str,
    entailment_model: str | None,
    state: ResearchState,
    max_context_chars: int,
) -> tuple[list[EvidenceItem], list[EvidenceItem], int]:
    """Verify model pointers or a direct answer within the same context budget."""
    if not requirements:
        return [], [], 0

    active = [item for item in requirements if ranked_chunks.get(item.id)]
    if not active:
        return [], [], 0

    total_budget = max(1000, int(max_context_chars))
    per_requirement_budget = max(600, total_budget // len(active))
    source_lookup: dict[tuple[str, str], dict] = {}
    source_sections: list[tuple[str, str]] = []
    direct_sources: list[tuple[str, str, dict]] = []
    used_total = 0

    for requirement in active:
        used_for_requirement = 0
        sources = []
        for index, chunk in enumerate(ranked_chunks.get(requirement.id, []), 1):
            remaining_for_requirement = per_requirement_budget - used_for_requirement
            remaining_total = total_budget - used_total
            available = min(remaining_for_requirement, remaining_total)
            if available <= 0:
                break
            text = str(chunk.get("text") or "").strip()
            if not text:
                continue
            excerpt = text[:available]
            source_id = f"S{index}"
            used_for_requirement += len(excerpt)
            used_total += len(excerpt)
            if len(state.requirements) == 1 and requirement.completion_rule == "single":
                # Ignore budget-truncated segments to avoid citing an incomplete answer.
                if excerpt == text:
                    direct_sources.append((requirement.id, source_id, chunk))
            if model_json is None:
                continue
            source_lookup[(requirement.id, source_id)] = chunk
            sources.append(
                f"[{source_id}] SEGMENT_ID: {chunk.get('segment_id', '')}\n"
                f"URL: {chunk.get('source_url', '')}\nTITLE: {chunk.get('source_title', '')}\n"
                f"TYPE: {chunk.get('extraction_type', 'text')}\n"
                f"CONTEXT: {chunk.get('context_text', '')}\nFACT_TEXT:\n{excerpt}"
            )
        if sources:
            source_sections.append((requirement.id,
                f"REQUIREMENT_ID: {requirement.id}\nREQUIREMENT: "
                f"{json.dumps(asdict(requirement), ensure_ascii=False)}\nSOURCES:\n"
                + "\n\n".join(sources)
            ))

    instruction = (
            "Extract candidate evidence by selecting pointers for the listed requirements. Return JSON with 'items'. Every item must "
            "contain requirement_id, source_id, entity, predicate, value, and qualifiers (object). Do not return "
            "or invent a quote: the application resolves the selected source_id to immutable FACT_TEXT and "
            "CONTEXT. For lists emit one item per entity. Choose only a source under that exact requirement. "
            "The entity and value must occur in FACT_TEXT. Scope such as organization may occur in CONTEXT, "
            "title, or URL. Period/unit qualifiers may occur in FACT_TEXT or CONTEXT. Return no item when the "
            "pointer does not directly establish the fact. entity and value must each be copied character-for-"
            "character as a contiguous substring of FACT_TEXT. Never normalize them to true/false, a calculated "
            "number, an alias, or a summary; for example copy 'no land borders' rather than returning 0.\n\n"
    )
    extracted_with_scope: list[tuple[str, dict]] = []
    for prompt_requirement_id, section in source_sections:
        assert model_json is not None
        payload: dict[str, Any] = {}
        error = ""
        try:
            payload = model_json([{"role": "user", "content": instruction + section}])
            for row in payload.get("items") or []:
                if isinstance(row, dict):
                    extracted_with_scope.append((prompt_requirement_id, row))
        except Exception as exc:
            error = str(exc)
            state.diagnostics["model_errors"].append(
                f"evidence extraction {prompt_requirement_id}: {exc}"
            )
        _dump_extraction_exchange(prompt_requirement_id, section, payload, error, iteration=iteration)

    # Never replace a rejected model pointer or infer completion of a set.
    if not extracted_with_scope:
        for requirement_id, source_id, chunk in direct_sources:
            direct = _direct_answer(state.query, chunk)
            if not direct:
                continue
            quote, value = direct
            source_lookup[(requirement_id, source_id)] = {
                **chunk, "text": quote,
                "provenance": {**(chunk.get("provenance") or {}), "extraction_method": "direct_match"},
            }
            extracted_with_scope.append((requirement_id, {
                "requirement_id": requirement_id, "source_id": source_id,
                "claim": quote, "value": value,
            }))

    requirement_lookup = {item.id: item for item in requirements}
    extracted = [row for _, row in extracted_with_scope]
    verified = []
    contradictions = []

    def reject(reason: str) -> None:
        counts = state.diagnostics["evidence_rejections"]
        counts[reason] = counts.get(reason, 0) + 1

    for prompt_requirement_id, row in extracted_with_scope:
        requirement_id = str(row.get("requirement_id") or "")
        if requirement_id != prompt_requirement_id:
            reject("cross_requirement_pointer")
            continue
        requirement = requirement_lookup.get(requirement_id)
        source_id = str(row.get("source_id") or "")
        chunk = source_lookup.get((requirement_id, source_id))
        if requirement is None:
            reject("unknown_requirement_id")
            continue
        if not chunk:
            reject("unknown_source_id")
            continue
        fact_text = str(chunk.get("text") or "").strip()
        context_text = str(chunk.get("context_text") or "").strip()
        scope_text = " ".join([
            fact_text,
            context_text,
            str(chunk.get("source_title") or ""),
            str(chunk.get("source_url") or ""),
        ])
        required_scope = dict(requirement.scope)
        identity_scope = {
            key: value for key, value in required_scope.items()
            if key.casefold() in _IDENTITY_SCOPE_KEYS
        }
        # A dataset or publication named in the question ("according to World
        # Atlas") is a routing preference for discovery, not part of what the
        # fact is about: the same island count is still that island count when a
        # different reference work states it. Only a scoping body or place
        # constrains the claim's identity and may therefore reject evidence.
        preferred_sources = {
            key: value for key, value in required_scope.items()
            if key.casefold() not in _IDENTITY_SCOPE_KEYS and value
        }
        if any(value and not _scope_is_grounded(value, scope_text) for value in identity_scope.values()):
            reject("requirement_scope_not_grounded")
            continue
        entity = str(row.get("entity") or row.get("subject") or "").strip()
        predicate = str(row.get("predicate") or row.get("metric") or requirement.predicate or requirement.metric or "").strip()
        value = str(row.get("value") or "").strip()
        qualifiers = _string_map(row.get("qualifiers"), "context")
        legacy_period = _optional_text(row.get("period"))
        legacy_unit = _optional_text(row.get("unit"))
        if legacy_period and "period" not in qualifiers:
            qualifiers["period"] = legacy_period
        if legacy_unit and "unit" not in qualifiers:
            qualifiers["unit"] = legacy_unit
        if not value:
            reject("missing_value")
            continue
        if entity and not _field_is_grounded(entity, fact_text):
            reject("entity_not_grounded_in_segment")
            continue
        if not _field_is_grounded(value, fact_text):
            reject("value_not_grounded_in_segment")
            continue
        # Qualifiers are checked against every coordinate of the same document
        # segment - the row, its surrounding context, the column header, the page
        # header and the document title - because a period or unit legitimately
        # lives in a header rather than in the sentence carrying the value.
        grounding_text = " ".join([
            fact_text,
            context_text,
            str(chunk.get("source_title") or ""),
            _provenance_header_text(chunk),
        ])
        required_qualifiers = {
            key: value for key, value in requirement.qualifiers.items()
            if key.casefold() in {"period", "unit"}
        }
        if requirement.period:
            required_qualifiers.setdefault("period", requirement.period)
        if requirement.unit:
            required_qualifiers.setdefault("unit", requirement.unit)
        qualifier_grounding: dict[str, str] = {}
        conflicting = ""
        for name, expected in required_qualifiers.items():
            if not expected:
                continue
            check = _unit_verdict if name == "unit" else _period_verdict
            outcome = check(expected, qualifiers.get(name, ""), grounding_text)
            qualifier_grounding[name] = outcome
            if outcome == _QUALIFIER_CONFLICT:
                conflicting = name
                break
        if conflicting:
            reject(f"required_{conflicting}_conflicts_with_document")
            continue
        fields = {
            "subject": entity, "metric": predicate,
            "period": qualifiers.get("period", requirement.period),
            "value": value, "unit": qualifiers.get("unit", requirement.unit),
        }
        claim = str(row.get("claim") or " ".join(filter(None, [entity, predicate, value]))).strip()
        verdict = evidence_entailment(
            claim,
            grounding_text,
            backend=entailment_backend,
            model=entailment_model,
        )
        status = str(verdict.get("status") or "unsupported")
        evidence = EvidenceItem(
            id=_stable_id(
                "ev", requirement.id, entity, predicate, fields["period"], value,
                fields["unit"], chunk.get("source_url", ""), chunk.get("segment_id", ""),
            ),
            requirement_id=requirement.id,
            claim=claim,
            quote=fact_text,
            source_url=str(chunk.get("source_url") or ""),
            source_title=str(chunk.get("source_title") or ""),
            status=status,
            score=float(verdict.get("score") or 0.0),
            verification=str(verdict.get("backend") or entailment_backend),
            iteration=iteration,
            extraction_type=str(chunk.get("extraction_type") or "text"),
            scope=dict(required_scope),
            entity=entity,
            predicate=predicate,
            qualifiers=qualifiers,
            fact_quote=fact_text,
            context_quote=context_text,
            provenance={
                "document_id": _stable_id("doc", chunk.get("source_url", "")),
                "segment_id": str(chunk.get("segment_id") or ""),
                **dict(chunk.get("provenance") or {}),
                "qualifier_grounding": qualifier_grounding,
                **({"preferred_sources": preferred_sources} if preferred_sources else {}),
            },
            **fields,
        )
        if status == "supported":
            verified.append(evidence)
        elif status == "contradicted":
            contradictions.append(evidence)
        else:
            reject(f"entailment_{status}")
    return verified, contradictions, len(extracted)


def _merge_evidence(state: ResearchState, verified: list[EvidenceItem], contradictions: list[EvidenceItem]) -> int:
    existing = {item.id for item in state.evidence}
    added = 0
    requirement_map = {item.id: item for item in state.requirements}
    for item in verified:
        if item.id in existing:
            continue
        state.evidence.append(item)
        existing.add(item.id)
        requirement_map[item.requirement_id].evidence_ids.append(item.id)
        added += 1
    contradiction_ids = {item.id for item in state.contradictions}
    for item in contradictions:
        if item.id in contradiction_ids:
            continue
        state.contradictions.append(item)
        contradiction_ids.add(item.id)
        requirement_map[item.requirement_id].contradiction_ids.append(item.id)
    return added
