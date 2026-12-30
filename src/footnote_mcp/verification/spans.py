"""Locate citable passages and their character offsets."""

from __future__ import annotations

import re
import unicodedata

_STOPWORDS = {
    "the", "and", "for", "are", "was", "were", "that", "this", "with", "from",
    "have", "has", "had", "not", "but", "its", "into", "than", "then", "they",
    "their", "which", "what", "when", "where", "who", "will", "would", "can",
    "could", "been", "being", "also", "such", "per", "via", "about",
}


def word_tokens(text: str) -> set[str]:
    normalized = unicodedata.normalize("NFC", text or "").casefold()
    return {
        word for word in re.findall(r"[^\W_]+", normalized)
        if len(word) >= 3 or not word.isascii()
    }


def _tokenize(text: str) -> set[str]:
    return word_tokens(text) - _STOPWORDS


def citation_units(text: str):
    """Keep offsets in the original string, including when matching normalized words."""
    for line_match in re.finditer(r"[^\r\n]+", text):
        line = line_match.group()
        if line.count("|") >= 2 or line.count("\t") >= 2:
            units = [(0, line)]
        else:
            # Keep decimals and punctuation clusters inside the citation.
            units = [(m.start(), m.group()) for m in re.finditer(
                r".+?(?:[.!?]+(?=\s|$)|[。！？]+|$)", line
            )]
        for offset, raw in units:
            sentence = raw.strip()
            if sentence:
                start = line_match.start() + offset + len(raw) - len(raw.lstrip())
                yield start, start + len(sentence), sentence


def locate_claim_span(claim: str, source_text: str, max_spans: int = 3) -> dict:
    """Locate the sentence(s) in a source that best support a claim.

    Returns spans with character offsets and a containment score, giving
    span-level provenance instead of a whole-document citation.
    """
    text = source_text or ""
    claim_tokens = _tokenize(claim)
    if not claim_tokens or not text.strip():
        return {"claim": claim, "spans": [], "best_score": 0.0}

    spans = []
    for start, end, sentence in citation_units(text):
        s_tokens = _tokenize(sentence)
        overlap = claim_tokens & s_tokens
        if not overlap:
            continue
        spans.append({
            "text": sentence,
            "start": start,
            "end": end,
            "score": round(len(overlap) / len(claim_tokens), 3),
            "matched_terms": sorted(overlap),
        })
    spans.sort(key=lambda s: s["score"], reverse=True)
    top = spans[: max(1, max_spans)]
    return {"claim": claim, "spans": top, "best_score": top[0]["score"] if top else 0.0}
