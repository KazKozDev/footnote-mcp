from __future__ import annotations

import io
import json
from types import SimpleNamespace

import pytest

from footnote_mcp.extraction import files, tables
from footnote_mcp.infrastructure import cache
from footnote_mcp.infrastructure import health as diagnostics
from footnote_mcp.verification import classify, entailment

HTML = """<!doctype html>
<html>
  <head><title>Data</title></head>
  <body>
    <table>
      <caption>Rates</caption>
      <tr><th>date</th><th>pair</th><th>rate</th></tr>
      <tr><td>2026-05-01</td><td>EUR/RUB</td><td>90.1</td></tr>
      <tr><td>2026-05-02</td><td>EUR/RUB</td><td>91.2</td></tr>
    </table>
    <a href="/files/rates.csv">CSV</a>
    <a href="https://example.com/report.pdf">Download report</a>
  </body>
</html>"""


def _patch_cache_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)


def _response(url, content, mime="text/html", status=200):
    return SimpleNamespace(url=url, status_code=status, headers={"content-type": mime}, content=content)


def test_web_extract_html_parses_and_caches(monkeypatch, tmp_path):
    _patch_cache_dir(monkeypatch, tmp_path)
    calls = {"count": 0}

    def fake_get(url, **kwargs):
        calls["count"] += 1
        return _response(url, HTML.encode())

    monkeypatch.setattr(files, "_get", fake_get)

    first = files.web_extract("https://example.com/data", use_cache=True)
    second = files.web_extract("https://example.com/data", use_cache=True)

    assert first["cached"] is False
    assert first["table_count"] == 1
    assert first["tables"][0]["caption"] == "Rates"
    assert first["tables"][0]["columns"] == ["date", "pair", "rate"]
    assert first["tables"][0]["rows"][0]["rate"] == "90.1"
    assert second["cached"] is True
    assert calls["count"] == 1


def test_web_extract_does_not_cache_failure(monkeypatch, tmp_path):
    _patch_cache_dir(monkeypatch, tmp_path)
    monkeypatch.setattr(files, "_get", lambda url, **kwargs: _response(url, b"", status=500))

    result = files.web_extract("https://example.com/bad")

    assert result["error"] == "HTTP 500"
    assert cache._read_cache("https://example.com/bad") is None


def test_web_extract_finds_downloads(monkeypatch, tmp_path):
    _patch_cache_dir(monkeypatch, tmp_path)
    monkeypatch.setattr(files, "_get", lambda url, **kwargs: _response(url, HTML.encode()))

    result = files.web_extract("https://example.com/page", max_links=10)

    urls = [item["url"] for item in result["downloads"]]
    assert "https://example.com/files/rates.csv" in urls
    assert "https://example.com/report.pdf" in urls
    assert result["download_count"] == 2


def test_web_parse_file_parses_csv_tsv_xlsx_json_and_cache(monkeypatch, tmp_path):
    _patch_cache_dir(monkeypatch, tmp_path)

    xlsx_buffer = io.BytesIO()
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Rates"
    sheet.append(["date", "rate"])
    sheet.append(["2026-05-01", 90.1])
    workbook.save(xlsx_buffer)

    payloads = {
        "https://example.com/rates.csv": (b"date,rate\n2026-05-01,90.1\n", "text/csv", None),
        "https://example.com/rates.tsv": (b"date\trate\n2026-05-01\t90.1\n", "text/tab-separated-values", None),
        "https://example.com/rates.xlsx": (xlsx_buffer.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", None),
        "https://example.com/rates.json": (json.dumps({"rows": [{"date": "2026-05-01"}]}).encode(), "application/json", None),
    }
    calls = {"count": 0}

    def fake_fetch_bytes(url, lang="en", timeout=20):
        calls["count"] += 1
        return payloads[url]

    monkeypatch.setattr(files, "_fetch_bytes", fake_fetch_bytes)

    csv_result = files.web_parse_file("https://example.com/rates.csv", use_cache=True)
    cached_csv = files.web_parse_file("https://example.com/rates.csv", use_cache=True)
    tsv_result = files.web_parse_file("https://example.com/rates.tsv", use_cache=False)
    xlsx_result = files.web_parse_file("https://example.com/rates.xlsx", use_cache=False)
    json_result = files.web_parse_file("https://example.com/rates.json", use_cache=False)

    assert csv_result["file_type"] == "csv"
    assert csv_result["tables"][0]["rows"][0]["rate"] == "90.1"
    assert cached_csv["cached"] is True
    assert tsv_result["tables"][0]["columns"] == ["date", "rate"]
    assert xlsx_result["file_type"] == "xlsx"
    assert xlsx_result["tables"][0]["sheet"] == "Rates"
    assert json_result["json"]["rows"][0]["date"] == "2026-05-01"
    assert calls["count"] == 4


def test_parse_csv_bytes_decodes_non_utf8_encodings():
    def city(data, content_type=""):
        parsed = tables._parse_csv_bytes(data, max_rows=10, content_type=content_type)
        return parsed["tables"][0]["rows"][0]["city"]

    # UTF-8 with and without a BOM works as before.
    assert city("city\nKöln\n".encode()) == "Köln"
    assert city(b"\xef\xbb\xbf" + "city\nKöln\n".encode()) == "Köln"
    # UTF-16 with a BOM (Excel's "Unicode text" export).
    assert city("city\nМосква\n".encode("utf-16")) == "Москва"
    # A charset in the Content-Type header is honoured.
    assert city("city\nМосква\n".encode("cp1251"), "text/csv; charset=windows-1251") == "Москва"
    assert city("city\nKöln\n".encode("cp1252"), 'text/csv; charset="iso-8859-1"') == "Köln"
    # No charset and not valid UTF-8: fall back to a sensible guess.
    assert city("city\nKöln\n".encode("cp1252")) == "Köln"
    assert city("city\nMálaga\n".encode("cp1252")) == "Málaga"
    assert city("city\nМосква\n".encode("cp1251")) == "Москва"
    # An unknown charset label is ignored instead of breaking parsing.
    assert city("city\nKöln\n".encode(), "text/csv; charset=not-a-real-charset") == "Köln"
    # UTF-16 without a BOM, mostly Cyrillic: only the header and the line
    # separators carry NUL bytes, but they all sit on the same side.
    assert city(("city\n" + "Москва\n" * 10).encode("utf-16-le")) == "Москва"
    assert city(("city\n" + "Москва\n" * 10).encode("utf-16-be")) == "Москва"
    # Mostly UTF-8 with one damaged byte: the valid Cyrillic survives and
    # only the damaged byte is replaced, instead of the whole file being
    # recoded as windows-1251.
    damaged = "city\nМосква,Санкт-Петербург,Новосибирск\n".encode()[:-5] + b"\xff\n"
    assert city(damaged) == "Москва"


def test_web_parse_file_reports_download_and_unknown_type(monkeypatch, tmp_path):
    _patch_cache_dir(monkeypatch, tmp_path)
    monkeypatch.setattr(files, "_fetch_bytes", lambda url, lang="en", timeout=20: (None, "", "boom"))
    assert files.web_parse_file("https://example.com/missing.csv")["error"] == "boom"

    monkeypatch.setattr(files, "_fetch_bytes", lambda url, lang="en", timeout=20: (b"hello", "text/plain", None))
    result = files.web_parse_file("https://example.com/file.bin", use_cache=False)
    assert result["file_type"] == "unknown"
    assert "Unsupported" in result["error"]

    monkeypatch.setattr(files, "_fetch_bytes", lambda url, lang="en", timeout=20: (b"not-json", "application/json", None))
    invalid_json = files.web_parse_file("https://example.com/file.json", use_cache=False)
    assert invalid_json["file_type"] == "json"
    assert invalid_json["error"].startswith("Invalid JSON:")


def test_web_extract_json_errors_and_cache(monkeypatch, tmp_path):
    _patch_cache_dir(monkeypatch, tmp_path)
    calls = {"count": 0}

    def fake_get(url, **kwargs):
        calls["count"] += 1
        if url.endswith("/bad"):
            return _response(url, b"not-json", "application/json")
        if url.endswith("/missing"):
            return _response(url, b"", status=404)
        return _response(url, b'{"rows":[{"date":"2026-05-01","rate":90.1}]}', "application/json")

    monkeypatch.setattr(files, "_get", fake_get)

    first = files.web_extract("https://example.com/api", use_cache=True)
    cached = files.web_extract("https://example.com/api", use_cache=True)
    bad = files.web_extract("https://example.com/bad", use_cache=False)
    missing = files.web_extract("https://example.com/missing", use_cache=False)

    assert first["cached"] is False
    assert first["json"]["rows"][0]["rate"] == 90.1
    assert cached["cached"] is True
    assert calls["count"] == 3
    assert "Invalid JSON" in bad["error"]
    assert missing["error"] == "HTTP 404"


def test_cache_put_merges_payloads(monkeypatch, tmp_path):
    _patch_cache_dir(monkeypatch, tmp_path)
    url = "https://example.com/cache"

    cache._write_cache(url, {"web_read": {"text": "a"}})
    cache._write_cache(url, {"tables": [{"rows": []}]})
    cached = cache._read_cache(url)

    assert cached is not None
    assert cached["web_read"]["text"] == "a"
    assert cached["tables"] == [{"rows": []}]


def test_classify_source_categories():
    assert classify.classify_source("https://data.gov/example")["source_type"] == "official"
    assert classify.classify_source("https://reddit.com/r/data")["source_type"] == "forum"
    assert classify.classify_source("https://example.substack.com/post")["source_type"] == "blog"
    assert classify.classify_source("https://example.com", status_code=403)["source_type"] == "blocked"
    assert classify.classify_source("https://example.com", status_code=500)["source_type"] == "error"
    assert classify.classify_source("https://example.com", text_sample="Please enable JavaScript")["source_type"] == "interactive"


def test_classify_source_official_government_domains():
    official = [
        "https://www.cdc.gov/x",
        "https://www.gov.uk/x",
        "https://www.abs.gov.au/x",
        "https://www.legifrance.gouv.fr/x",
        "https://ec.europa.eu/x",
        "https://www.india.gov.in/x",
        "https://pib.gov.in/x",
        "https://www.nic.in/x",
        "https://www.govt.nz/x",
        "https://www.canada.gc.ca/x",
        "https://www.canada.ca/x",
    ]
    for url in official:
        assert classify.classify_source(url)["source_type"] == "official", url

    lookalikes = [
        "https://gov.uk.example.com/x",
        "https://notgov.uk/x",
        "https://fakegov.in/x",
        "https://fakecanada.ca/x",
        "https://gov.in.example.com/x",
        "https://example.com/gov.uk",
    ]
    for url in lookalikes:
        assert classify.classify_source(url)["source_type"] != "official", url


def test_entailment_heuristic_auto_and_ollama_fallback(monkeypatch):
    contradicted = entailment.evidence_entailment("2026-05-01 rate 90.1", "2026-05-01 rate 91.2", backend="heuristic")
    invalid = entailment.evidence_entailment("a", "a", backend="bad")

    calls = []

    def fake_ollama(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("ollama down")

    monkeypatch.setattr(entailment, "_ollama_entailment", fake_ollama)
    auto = entailment.evidence_entailment("bank cut rates", "central bank reduced interest rates", backend="auto")
    forced = entailment.evidence_entailment("bank cut rates", "central bank reduced interest rates", backend="ollama")

    monkeypatch.setattr(
        entailment,
        "_local_nli_entailment",
        lambda **kwargs: {"status": "supported", "score": 0.9, "reason": "nli", "backend": "local_nli", "model": "m"},
    )
    local_nli = entailment.evidence_entailment("bank cut rates", "central bank reduced interest rates", backend="local_nli")

    assert contradicted["status"] == "contradicted"
    assert invalid["reason"] == "unknown backend: bad"
    # auto never reaches for a local model: an uncertain deterministic verdict is
    # handed back for the caller to judge, with the spans to read.
    assert auto["backend"] == "heuristic"
    assert auto["needs_review"] is True
    assert auto["explicit_backends"] == ["local_nli", "ollama", "openai"]
    assert isinstance(auto["spans"], list)
    assert calls == [1], "only the explicitly forced call should have reached ollama"
    # A judge that raised has said nothing about the claim, so the deterministic
    # verdict stands in flagged for review — it is not replaced by a denial.
    assert forced["backend"] == "heuristic"
    assert forced["needs_review"] is True
    assert forced["requested_backend"] == "ollama"
    assert "ollama down" in forced["judge_error"]
    assert local_nli["backend"] == "local_nli"
    assert local_nli["heuristic_precheck"]["backend"] == "heuristic"


def test_json_object_extraction_for_llm_responses():
    parsed = entailment._extract_json_object('prefix {"status":"supported","reason":"ok"} suffix')
    assert parsed == {"status": "supported", "reason": "ok"}
    assert entailment._extract_json_object("no json") == {}


def test_debug_report_and_startup_health(monkeypatch, tmp_path):
    _patch_cache_dir(monkeypatch, tmp_path)
    cache._write_cache("https://example.com/source", {"source_quality": {"source_type": "official"}})

    report = diagnostics.build_research_debug_report(
        task="task",
        requirements={"target": "rates"},
        search_memory={"attempted_queries": ["q"], "read_urls": ["u"], "failed_urls": ["f"], "search_rounds": [{"query": "q"}]},
        sources=[{"title": "S", "url": "https://example.com/source", "kind": "page", "content": "abc"}],
        verification={"task_complete": False, "gaps": ["missing date"]},
    )
    health = diagnostics.startup_health_check()

    assert report["attempted_queries"] == ["q"]
    assert report["sources"][0]["quality"]["source_type"] == "official"
    assert report["verification"]["gaps"] == ["missing date"]
    assert "checks" in health
    assert "cache_dir" in health["checks"]


def test_entailment_counts_a_bare_plural_as_its_singular():
    """A table names its unit in the header ("USD millions") while the claim
    about one row says "million"; scoring that as a miss cost a correct numeric
    claim its verdict."""
    from footnote_mcp.verification.entailment import evidence_entailment

    source = ("| Rank | Name | Industry | Revenue (USD millions) |\n"
              "| 27 | Kroger | Retail | 147,123 | -1.9% | 409,000 | Cincinnati, Ohio |")
    verdict = evidence_entailment("Kroger reported revenue of 147,123 million USD.", source, backend="heuristic")
    assert verdict["status"] == "supported"


def test_entailment_still_rejects_a_wrong_number_in_the_same_row():
    from footnote_mcp.verification.entailment import evidence_entailment

    source = ("| Rank | Name | Industry | Revenue (USD millions) |\n"
              "| 27 | Kroger | Retail | 147,123 | -1.9% | 409,000 | Cincinnati, Ohio |")
    verdict = evidence_entailment("Kroger reported revenue of 900,000 million USD.", source, backend="heuristic")
    assert verdict["status"] == "unsupported"


def test_unreachable_judge_is_not_a_verdict_against_the_claim():
    """A judge that could not be reached has said nothing. Reporting that as
    "unsupported" turned a network blip into a verdict against the evidence."""
    import footnote_mcp.verification.entailment as ent

    def boom(**kwargs):
        raise OSError("connection refused")

    original = ent._openai_entailment
    ent._openai_entailment = boom
    try:
        verdict = ent.evidence_entailment(
            "Paris is the capital of France.",
            "Paris is the capital of France.",
            backend="openai",
        )
    finally:
        ent._openai_entailment = original

    assert verdict["needs_review"] is True
    assert "connection refused" in verdict["judge_error"]
    assert verdict["requested_backend"] == "openai"
    # the deterministic verdict stands in; it is not overwritten with a denial
    assert verdict["status"] == "supported"


def test_openai_backend_posts_to_a_chat_completions_endpoint(monkeypatch):
    import footnote_mcp.verification.entailment as ent

    seen = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            body = {"choices": [{"message": {"content": '{"status":"supported","score":0.9,"reason":"ok"}'}}]}
            return json.dumps(body).encode()

    def fake_urlopen(req, timeout=None):
        seen["url"] = req.full_url
        seen["body"] = json.loads(req.data.decode())
        return FakeResponse()

    monkeypatch.setenv("FOOTNOTE_OPENAI_BASE_URL", "http://127.0.0.1:8080/v1")
    monkeypatch.setenv("FOOTNOTE_ENTAILMENT_MODEL", "auto")
    monkeypatch.setattr(ent, "urlopen", fake_urlopen)

    verdict = ent.evidence_entailment("a claim", "a source", backend="openai")
    assert seen["url"] == "http://127.0.0.1:8080/v1/chat/completions"
    assert seen["body"]["model"] == "auto"
    assert verdict["status"] == "supported"
    assert verdict["backend"] == "openai"


def test_web_extract_extensionless_and_cache_limits(monkeypatch, tmp_path):
    _patch_cache_dir(monkeypatch, tmp_path)
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        return SimpleNamespace(url=url, status_code=200, headers={"content-type": "text/csv"},
                               content=b"key,value\na,1\nb,2\n")

    monkeypatch.setattr(files, "_get", get)
    url = "https://example.org/download"
    assert files.web_extract(url, max_rows=1)["tables"][0]["truncated"]
    assert files.web_extract(url, max_rows=1)["cached"]
    assert files.web_extract(url, max_rows=2)["tables"][0]["row_count"] == 2
    assert len(calls) == 2
    assert files.web_extract(url, format="json")["error"].startswith("Invalid JSON")


def test_concurrent_cache_updates_merge_fields(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    _patch_cache_dir(monkeypatch, tmp_path)
    url = "https://example.com/source"
    payloads = [{str(i): "источник"} for i in range(16)]
    with ThreadPoolExecutor(max_workers=4) as workers:
        list(workers.map(lambda payload: cache._write_cache(url, payload), payloads))
    saved = cache._read_cache(url)
    assert saved is not None
    assert all(saved[str(i)] == "источник" for i in range(len(payloads)))
    assert len(list(tmp_path.glob("*.json"))) == 1


def test_table_spans_and_duplicate_headers():
    from bs4 import BeautifulSoup

    from footnote_mcp.extraction.tables import _table_to_rows

    table = BeautifulSoup("""
        <table><tr><th>City</th><th colspan="2">Change</th><th>Change_2</th></tr>
        <tr><td rowspan="2">Oslo</td><td colspan="2">3</td><td>4</td></tr>
        <tr><td>5</td><td>6</td><td>7</td></tr></table>
    """, "html.parser").table
    result = _table_to_rows(table)
    assert len(set(result["columns"])) == 4
    assert [list(row.values()) for row in result["rows"]] == [
        ["Oslo", "3", "3", "4"], ["Oslo", "5", "6", "7"],
    ]


def test_table_rejects_unreasonable_spans():
    from bs4 import BeautifulSoup

    from footnote_mcp.extraction.tables import _table_to_rows

    table = BeautifulSoup("""
        <table><tr><th>Name</th><th>Value</th></tr>
        <tr><td rowspan="oops">a</td><td colspan="999999999">1</td></tr>
        <tr><td rowspan="-3">b</td><td colspan="0">2</td></tr></table>
    """, "html.parser").table
    assert _table_to_rows(table)["rows"] == [{"Name": "a", "Value": "1"}, {"Name": "b", "Value": "2"}]



def test_span_expansion_limit_marks_partial_results(monkeypatch):
    from bs4 import BeautifulSoup

    from footnote_mcp.extraction import tables

    monkeypatch.setattr(tables, "_MAX_TABLE_CELLS", 6)
    soup = BeautifulSoup("""
        <table><tr><th>A</th><th>B</th></tr>
        <tr><td colspan="2">one</td></tr>
        <tr><td colspan="3">two</td></tr></table>
    """, "html.parser")
    result = tables._html_tables(soup, max_tables=1, max_rows=10)[0]
    assert result["truncated"] is True
    assert result["rows"] == [{"A": "one", "B": "one"}]


@pytest.mark.parametrize("body", [
    '<tbody><tr><td rowspan="2">a</td><td>1</td></tr></tbody>'
    '<tbody><tr><td>b</td><td>2</td></tr></tbody>',
    '<tr><td><table><tr><td rowspan="2">a</td></tr></table></td><td>1</td></tr>'
    '<tr><td>b</td><td>2</td></tr>',
])
def test_rowspans_stay_in_their_own_table_and_group(body):
    from bs4 import BeautifulSoup

    from footnote_mcp.extraction.tables import _table_to_rows

    header = "<thead><tr><th>Name</th><th>Value</th></tr></thead>"
    table = BeautifulSoup(f"<table>{header}{body}</table>", "html.parser").table
    result = _table_to_rows(table)
    assert result["columns"] == ["Name", "Value"]
    assert result["rows"] == [{"Name": "a", "Value": "1"}, {"Name": "b", "Value": "2"}]


def test_csv_repeated_and_empty_headers_preserve_every_cell():
    table = tables._parse_csv_bytes(b"city,sales,sales,sales_2,,\nMadrid,10,20,30,40,50\n", 10)["tables"][0]
    assert len(set(table["columns"])) == 6
    assert list(table["rows"][0].values()) == ["Madrid", "10", "20", "30", "40", "50"]
    assert table["rows"][0]["sales_2"] == "30"


def test_source_cache_expires_each_result_independently(monkeypatch, tmp_path):
    import time

    _patch_cache_dir(monkeypatch, tmp_path)
    monkeypatch.setenv("FOOTNOTE_SOURCE_CACHE_TTL", "60")
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    url = "https://example.org/daily"
    cache._write_cache(url, {"web_read": {"text": "old"}})
    now += 45
    cache._write_cache(url, {"web_extract": {"result": "new"}})
    now += 15
    saved = cache._read_cache(url)
    assert saved and "web_read" not in saved and saved["web_extract"]["result"] == "new"
    now += 45
    assert cache._read_cache(url) is None
    monkeypatch.setenv("FOOTNOTE_SOURCE_CACHE_TTL", "0")
    cache._write_cache(url, {"web_read": {"text": "disabled"}})
    assert cache._read_cache(url) is None


def test_old_source_cache_without_field_timestamps_is_refetched(monkeypatch, tmp_path):
    _patch_cache_dir(monkeypatch, tmp_path)
    url = "https://example.org/old"
    cache._cache_path(url).write_text(json.dumps({"cached_at": "2020-01-01", "web_read": {"text": "old"}}))
    assert cache._read_cache(url) is None
