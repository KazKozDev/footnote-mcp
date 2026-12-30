"""Research requirements, evidence records, budgets and shared normalization."""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Callable
from urllib.parse import urlparse

JSONCall = Callable[[list[dict[str, str]]], dict[str, Any]]
DiscoverCall = Callable[..., tuple[list[dict], list[str], dict[str, str]]]
FetchCall = Callable[..., dict[str, Any]]
ProgressCall = Callable[[str, dict[str, Any]], None]

_FILE_EXTENSIONS = (".csv", ".tsv", ".xlsx", ".xls", ".pdf", ".json")
_DOWNLOAD_HINTS = ("csv", "tsv", "xlsx", "excel", "pdf", "download", "meeting minutes", "minutes link")
_MONTHS = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)

_QUALIFIER_GROUNDED = "grounded"
_QUALIFIER_ABSENT = "absent"
_QUALIFIER_CONFLICT = "conflict"

_SCOPE_STOPWORDS = {"the", "of", "and", "for", "a", "an", "de", "la", "del"}

# Scope keys that constrain what a fact is about, and may therefore reject it.
# Everything else the planner puts in scope (dataset, source, publication) names
# a preferred reference and only steers discovery.
_IDENTITY_SCOPE_KEYS = {"organization", "jurisdiction", "geography"}
_MAGNITUDES = ("thousand", "thousands", "million", "millions", "billion", "billions", "trillion", "trillions")

# Ambiguous one-letter abbreviations are deliberately absent: matching "m" or "t"
# inside arbitrary prose invents units that no document actually states.
_UNIT_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("percent", ("percent", "percentage", "percentages", "pct", "%")),
    ("usd", ("usd", "dollar", "dollars", "$")),
    ("eur", ("eur", "euro", "euros", "€")),
    ("gbp", ("gbp", "sterling", "£")),
    ("kilogram", ("kg", "kgs", "kilogram", "kilograms", "kilogramme", "kilogrammes")),
    ("gram", ("gram", "grams")),
    ("tonne", ("tonne", "tonnes")),
    ("pound_mass", ("lb", "lbs", "pound", "pounds")),
    ("metre", ("meter", "meters", "metre", "metres")),
    ("kilometre", ("km", "kilometer", "kilometers", "kilometre", "kilometres")),
    ("mile", ("mile", "miles")),
    ("square_kilometre", ("km2", "sq km", "square kilometer", "square kilometers", "square kilometre", "square kilometres")),
    ("square_mile", ("sq mi", "square mile", "square miles")),
    ("celsius", ("celsius", "centigrade")),
    ("fahrenheit", ("fahrenheit",)),
    ("year", ("year", "years")),
    ("day", ("day", "days")),
    ("hour", ("hour", "hours")),
)

_UNIT_DIMENSIONS = {
    "usd": "currency", "eur": "currency", "gbp": "currency",
    "kilogram": "mass", "gram": "mass", "tonne": "mass", "pound_mass": "mass",
    "metre": "length", "kilometre": "length", "mile": "length",
    "square_kilometre": "area", "square_mile": "area",
    "celsius": "temperature", "fahrenheit": "temperature",
    "year": "duration", "day": "duration", "hour": "duration",
    "percent": "ratio",
}

# Entity-shaped "units" name the row type, not a measurement.  A requirement that
# says unit="people" is describing what is counted; no document must repeat it.
_ENTITY_UNIT_TOKENS = {
    "count", "counts", "number", "numbers", "item", "items", "entry", "entries",
    "person", "persons", "people", "individual", "individuals", "signer", "signers",
    "member", "members", "country", "countries", "state", "states", "species",
    "seat", "seats", "name", "names", "record", "records", "row", "rows",
    "company", "companies", "organization", "organizations", "city", "cities",
}

_ENUMERATION_CUE = re.compile(
    r"(?:^|\n)\s*(?:[-*•·]|\d+[.)])\s+|\bthe following\b|\bas follows\b|\bin attendance\b",
    re.I,
)

# Filter and exclusion steps are operations over other requirements' results;
# they have no independent document to find, so they must not gate the answer.
_SUPPORTING_STEP = re.compile(
    r"^\s*(?:filter|exclude|excluding|remove|restrict|narrow|eliminate|discard|subtract|omit)\b"
    r"|\bexclude any\b|\bexcluding (?:any|those)\b|\bonly (?:those|the ones)\b",
    re.I,
)


def _norm(value: Any) -> str:
    return re.sub(r"[^\w]+", " ", str(value or "").casefold()).strip()


def _url_identity(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = parsed.path.rstrip("/") or "/"
    return f"{host}{path}".lower()


def _stable_id(prefix: str, *parts: Any) -> str:
    raw = "\x1f".join(str(part or "") for part in parts)
    return f"{prefix}_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]}"


def _string_map(value: Any, fallback_key: str) -> dict[str, str]:
    if isinstance(value, dict):
        return {str(key): str(item) for key, item in value.items() if item not in (None, "")}
    if isinstance(value, str) and value.strip():
        return {fallback_key: value.strip()}
    return {}


def _optional_text(value: Any) -> str:
    text = str(value or "").strip()
    return "" if _norm(text) in {"n a", "na", "none", "null", "not applicable", "unspecified"} else text


# Questions that one sentence of the form "X is Y" can answer without a model.
DEFINITION_QUESTION_RE = re.compile(
    r"(?:(?:what|who) is (?:the )?|(?:какой|какая|какое|кто|что такое) )(.+)", re.IGNORECASE
)


@dataclass
class ResearchRequirement:
    id: str
    text: str
    subject: str = ""
    metric: str = ""
    period: str = ""
    unit: str = ""
    scope: dict[str, str] = field(default_factory=dict)
    predicate: str = ""
    qualifiers: dict[str, str] = field(default_factory=dict)
    completion_rule: str = "single"
    expected_count: int | None = None
    necessity: str = "required"
    status: str = "unresolved"
    gap: str = ""
    queries: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    contradiction_ids: list[str] = field(default_factory=list)


@dataclass
class EvidenceItem:
    id: str
    requirement_id: str
    claim: str
    subject: str
    metric: str
    period: str
    value: str
    unit: str
    quote: str
    source_url: str
    source_title: str
    status: str
    score: float
    verification: str
    iteration: int
    extraction_type: str = "text"
    scope: dict[str, str] = field(default_factory=dict)
    entity: str = ""
    predicate: str = ""
    qualifiers: dict[str, str] = field(default_factory=dict)
    fact_quote: str = ""
    context_quote: str = ""
    provenance: dict[str, Any] = field(default_factory=dict)


@dataclass
class ResearchState:
    query: str
    requirements: list[ResearchRequirement]
    answer_type: str = "single"
    iteration: int = 0
    stop_reason: str = ""
    answer_ready: bool = False
    aggregation_plan: dict[str, Any] = field(default_factory=dict)
    derived_answer: list[str] = field(default_factory=list)
    evidence: list[EvidenceItem] = field(default_factory=list)
    contradictions: list[EvidenceItem] = field(default_factory=list)
    seen_urls: list[str] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)
    routed_sources: list[str] = field(default_factory=list)
    discovery_errors: dict[str, str] = field(default_factory=dict)
    diagnostics: dict[str, Any] = field(default_factory=lambda: {
        "iterations": [],
        "model_errors": [],
        "evidence_rejections": {},
        "funnel": {
            "candidates": 0,
            "deduplicated_documents": 0,
            "relevant_documents": 0,
            "fetch_attempts": 0,
            "successful_fetches": 0,
            "structured_rows": 0,
            "ranked_chunks": 0,
            "extracted_facts": 0,
            "verified_evidence": 0,
            "contradictions": 0,
        },
    })

    candidate_entities: list[dict[str, Any]] = field(default_factory=list)

    def unresolved(self) -> list[ResearchRequirement]:
        return [requirement for requirement in self.requirements if requirement.status != "covered"]

    def blocking(self) -> list[ResearchRequirement]:
        """Open gaps that must close before an answer may be produced.

        Filter and exclusion steps are executed over the ledger, so leaving them
        "unresolved" must not veto a question whose evidence requirements are met.
        """
        required = [item for item in self.requirements if item.necessity == "required"]
        candidates = required or self.requirements
        return [item for item in candidates if item.status != "covered"]

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["unresolved_requirements"] = [item.id for item in self.unresolved()]
        payload["blocking_requirements"] = [item.id for item in self.blocking()]
        payload["coverage"] = round(
            sum(item.status == "covered" for item in self.requirements) / max(1, len(self.requirements)),
            4,
        )
        return payload


@dataclass
class ResearchBudget:
    max_iterations: int = 4
    initial_fetch: int = 8
    fetch_growth: int = 4
    max_fetch: int = 28
    max_queries_per_iteration: int = 6
    initial_chunks_per_requirement: int = 8
    chunk_growth: int = 8
    max_chunks_per_requirement: int = 96
    max_structured_files: int = 6
    max_rows_per_table: int = 120
    stall_limit: int = 2
    max_elapsed_seconds: float = 240.0
    max_fetch_seconds: float = 240.0  # per round; pages that are ready by then are used
    per_document_timeout: float = 25.0
    per_file_timeout: float = 35.0
    max_extraction_context_chars: int = 16000
