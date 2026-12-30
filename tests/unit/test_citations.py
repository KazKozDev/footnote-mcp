from footnote_mcp.verification import corroboration, spans


def test_corroborate_claim_corroborated_across_domains():
    excerpts = [
        {"source_url": "https://a.gov/p", "text": "The capital of France is Paris."},
        {"source_url": "https://b.org/p", "text": "Paris is the capital of France."},
    ]
    result = corroboration.corroborate_claim("The capital of France is Paris.", excerpts, backend="heuristic")
    assert result["supporting"] >= 2
    assert result["independent_supporting_domains"] >= 2
    assert result["verdict"] == "corroborated"


def test_corroborate_claim_no_evidence():
    result = corroboration.corroborate_claim("x", [], backend="heuristic")
    assert result["verdict"] == "no_evidence"
    assert result["agreement"] == 0.0


# ── locate_claim_span ──

def test_locate_claim_span_finds_best_sentence():
    source = "The sky is blue. The capital of France is Paris. Water boils at 100 degrees."
    result = spans.locate_claim_span("capital of France is Paris", source, max_spans=2)
    assert result["spans"]
    top = result["spans"][0]
    assert "Paris" in top["text"]
    assert source[top["start"]:top["end"]].strip().startswith("The capital of France")
    assert result["best_score"] > 0


def test_locate_claim_span_cites_a_whole_table_row():
    """Sentence punctuation inside a cell — the "." of 2.0%, the "," of 196,650 —
    used to cut a row up, so a span opened mid-cell on the wrong number."""
    source = (
        "| Rank | Name | Industry | Revenue | Growth | Employees | Headquarters |\n"
        "| 55 | Albertsons | Retail | 79,238 | 2.0% | 196,650 | Boise, Idaho |"
    )
    span = spans.locate_claim_span("Albertsons is headquartered in Boise, Idaho", source)["spans"][0]
    assert span["text"] == "| 55 | Albertsons | Retail | 79,238 | 2.0% | 196,650 | Boise, Idaho |"
    assert source[span["start"]:span["end"]] == span["text"]


def test_locate_claim_span_still_splits_prose_into_sentences():
    source = "Paris is the capital. Lyon is not the capital. Both are in France."
    span = spans.locate_claim_span("Paris is the capital", source)["spans"][0]
    assert span["text"] == "Paris is the capital."


def test_locate_claim_span_empty_inputs():
    assert spans.locate_claim_span("", "text")["spans"] == []
    assert spans.locate_claim_span("claim", "")["spans"] == []


def test_unicode_verification_and_original_offsets():
    from footnote_mcp.verification.entailment import evidence_entailment

    claim = "Париж — столица Франции."
    source = "Введение.   " + claim.upper() + "  \r\n"
    assert evidence_entailment(claim, source)["status"] == "supported"
    excerpts = [{"source_url": url, "text": source} for url in ("https://a.org", "https://b.org")]
    assert corroboration.corroborate_claim(claim, excerpts)["verdict"] == "corroborated"
    span = spans.locate_claim_span(claim, source)["spans"][0]
    assert source[span["start"]:span["end"]] == span["text"] == claim.upper()
    assert spans.locate_claim_span("Café", "  Cafe\u0301.")["best_score"] == 1
    assert evidence_entailment("東京", "東京")["status"] == "supported"


def test_span_offsets_for_whitespace_and_decimals():
    for quote in ("Paris is the capital of France.", "Growth was 2.5%.", "| Income | 2.5% |"):
        source = "Intro.\r\n   " + quote + "   \r\n"
        span = spans.locate_claim_span(quote, source)["spans"][0]
        assert source[span["start"]:span["end"]] == span["text"] == quote
