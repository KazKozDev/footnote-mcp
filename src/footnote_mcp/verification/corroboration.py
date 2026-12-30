"""Compare verdicts across source excerpts."""

from __future__ import annotations

from urllib.parse import urlparse

from footnote_mcp.verification.entailment import evidence_entailment


def corroborate_claim(claim: str, excerpts: list[dict], backend: str = "heuristic") -> dict:
    """Triangulate a claim across multiple source excerpts.

    ``excerpts`` is a list of ``{"source_url": str, "text": str}``. Each is checked
    with evidence_entailment; results are aggregated into a corroboration verdict.
    """
    excerpts = excerpts or []
    per_source = []
    counts: dict[str, int] = {"supported": 0, "contradicted": 0, "neutral": 0, "unsupported": 0}
    supporting_domains: set[str] = set()

    for ex in excerpts:
        if not isinstance(ex, dict):
            continue
        text = ex.get("text", "") or ""
        src = ex.get("source_url", "") or ""
        judged = evidence_entailment(claim, text, backend=backend)
        status = judged.get("status", "unsupported")
        counts[status] = counts.get(status, 0) + 1
        host = (urlparse(src).hostname or "").lower() if src else ""
        if status == "supported" and host:
            supporting_domains.add(host)
        per_source.append({
            "source_url": src,
            "status": status,
            "score": judged.get("score"),
            "reason": judged.get("reason", ""),
        })

    total = len(per_source)
    supporting = counts.get("supported", 0)
    contradicting = counts.get("contradicted", 0)
    independent_domains = len(supporting_domains)

    if total == 0:
        verdict = "no_evidence"
    elif supporting and contradicting:
        verdict = "conflicting"
    elif supporting >= 2 and independent_domains >= 2:
        verdict = "corroborated"
    elif supporting >= 1:
        verdict = "single_source"
    elif contradicting:
        verdict = "contradicted"
    else:
        verdict = "unverified"

    return {
        "claim": claim,
        "verdict": verdict,
        "agreement": round(supporting / total, 3) if total else 0.0,
        "supporting": supporting,
        "contradicting": contradicting,
        "independent_supporting_domains": independent_domains,
        "counts": counts,
        "per_source": per_source,
    }
