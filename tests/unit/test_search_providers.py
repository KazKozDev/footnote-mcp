from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import pytest

from footnote_mcp.providers import api, common, discovery, duckduckgo, mcp_client, merge, news
from footnote_mcp.providers import router as search


class FakeResp:
    def __init__(self, status_code=200, payload=None, headers=None, content=b""):
        self.content = content
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {}

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def clear_keys(monkeypatch):
    common._PROVIDER_COOLDOWN_UNTIL.clear()
    # Asked when the web engines find little; tests that need them put their own in place.
    for source in ("encyclopedia_search", "papers_search"):
        monkeypatch.setattr(search, source, lambda *a, **k: {"results": []})
    monkeypatch.setattr(search, "search_news", lambda *a, **k: [])
    for var in (
        "FOOTNOTE_SEARXNG_URL",
        "SEARXNG_URL",
        "TAVILY_API_KEY",
        "BRAVE_API_KEY",
        "OLLAMA_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)
    # Keyless services are on by default; tests that need them switch them back on.
    for var in ("FOOTNOTE_EXA_SEARCH", "FOOTNOTE_PARALLEL_SEARCH"):
        monkeypatch.setenv(var, "0")


# ── provider order ──

def test_provider_order_auto_uses_only_keyed(monkeypatch):
    assert search._provider_order("auto") == []
    monkeypatch.setenv("FOOTNOTE_SEARXNG_URL", "http://localhost:8080")
    assert search._provider_order("auto") == ["searxng"]
    monkeypatch.setenv("BRAVE_API_KEY", "k")
    assert search._provider_order("auto") == ["searxng", "brave"]
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    assert search._provider_order("auto") == ["searxng", "tavily", "brave"]


def test_provider_order_explicit_and_scrape():
    assert search._provider_order("tavily") == ["tavily"]
    assert search._provider_order("wiby") == ["wiby"]
    assert search._provider_order("marginalia") == ["marginalia"]
    assert search._provider_order("scrape") == []


# ── provider parsing → merged shape ──

def test_search_tavily_parses(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    payload = {"results": [{"title": "A", "url": "https://a.com", "content": "snip a"},
                           {"title": "B", "url": "https://b.com", "content": "snip b"}]}
    monkeypatch.setattr(api.http, "post", lambda *a, **k: FakeResp(200, payload))
    out = search.search_tavily("q", num=5)
    assert [r["url"] for r in out] == ["https://a.com", "https://b.com"]
    assert out[0]["engines"] == ["tavily"]
    assert out[0]["score"] > out[1]["score"]


def test_search_brave_parses(monkeypatch):
    monkeypatch.setenv("BRAVE_API_KEY", "k")
    payload = {"web": {"results": [{"title": "A", "url": "https://a.com", "description": "d"}]}}
    monkeypatch.setattr(api.http, "get", lambda *a, **k: FakeResp(200, payload))
    out = search.search_brave("q")
    assert out[0]["url"] == "https://a.com"
    assert out[0]["snippet"] == "d"
    assert out[0]["engines"] == ["brave"]


def test_search_ollama_parses_and_respects_api_limits(monkeypatch):
    monkeypatch.setenv("OLLAMA_API_KEY", "k")
    sent = {}

    def fake_post(url, *, headers, json, **kwargs):
        sent.update({"url": url, "auth": headers["Authorization"], **json})
        return FakeResp(200, {"results": [{"title": "A", "url": "https://a.com", "content": "word " * 1000}]})

    monkeypatch.setattr(api.http, "post", fake_post)
    out = search.search_ollama("q", num=20)

    assert sent == {
        "url": "https://ollama.com/api/web_search", "auth": "Bearer k", "query": "q", "max_results": 10,
    }
    assert out[0]["engines"] == ["ollama"]
    assert len(out[0]["snippet"]) <= 500
    assert search._provider_order("auto") == ["ollama"]


_EXA_TEXT = (
    "Title: First\nURL: https://a.com/x\nPublished: N/A\nAuthor: N/A\nHighlights:\nsome\n\n---\n\ntext\n\n---\n\n"
    "Title: N/A\nURL: https://b.com\nPublished: N/A\nAuthor: N/A\nHighlights:\nother"
)


def _exa_reply(result):
    body = f"event: message\ndata: {json.dumps({'jsonrpc': '2.0', 'id': 1, 'result': result})}\n\n"
    return FakeResp(200, content=body.encode())


def test_search_exa_parses_results(monkeypatch):
    monkeypatch.delenv("FOOTNOTE_EXA_SEARCH")
    monkeypatch.setattr(mcp_client.http, "post", lambda *a, **k: _exa_reply({"content": [{"type": "text", "text": _EXA_TEXT}]}))
    out = search.search_exa("q")

    assert [(r["title"], r["url"], r["snippet"]) for r in out] == [
        ("First", "https://a.com/x", "some --- text ---"), ("", "https://b.com", "other"),
    ]


def test_search_exa_reports_tool_errors(monkeypatch):
    monkeypatch.setenv("FOOTNOTE_EXA_SEARCH", "1")
    failed = {"isError": True, "content": [{"type": "text", "text": "limit reached"}]}
    monkeypatch.setattr(mcp_client.http, "post", lambda *a, **k: _exa_reply(failed))
    with pytest.raises(RuntimeError, match="limit reached"):
        search.search_exa("q")


def test_search_ollama_skips_time_boxed_queries(monkeypatch):
    monkeypatch.setenv("OLLAMA_API_KEY", "k")
    monkeypatch.setattr(api.http, "post", lambda *a, **k: pytest.fail("no date filter to honour"))
    assert search.search_ollama("q", freshness="week") == []


def test_search_searxng_parses_zero_key_json(monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://searx.test/")
    payload = {"results": [{"title": "A", "url": "https://a.com", "content": "result text"}]}
    monkeypatch.setattr(api.http, "get", lambda *a, **k: FakeResp(200, payload))

    out = search.search_searxng("q")

    assert out[0]["url"] == "https://a.com"
    assert out[0]["snippet"] == "result text"
    assert out[0]["engines"] == ["searxng"]


def test_provider_without_key_returns_empty():
    assert search.search_searxng("q") == []
    assert search.search_tavily("q") == []
    assert search.search_brave("q") == []
    assert search.search_ollama("q") == []


def test_provider_http_error_raises(monkeypatch):
    monkeypatch.setenv("BRAVE_API_KEY", "k")
    monkeypatch.setattr(api.http, "get", lambda *a, **k: FakeResp(429, {}))
    with pytest.raises(RuntimeError):
        search.search_brave("q")


# ── brave HTML scraping (no key) ──

class FakeHtmlResp:
    def __init__(self, text, status_code=200):
        self.text = text
        self.status_code = status_code


class FakeJsonResp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


BRAVE_HTML = """
<div id="results">
  <div class="snippet" data-type="web">
    <a href="https://example.com/a"><div class="title">Title A</div></a>
    <div class="snippet-description">Desc A</div>
  </div>
  <div class="snippet" data-type="web">
    <a href="https://example.org/b"><div class="title">Title B</div></a>
    <div class="snippet-description">Desc B</div>
  </div>
  <div class="snippet" data-type="web">
    <a href="https://example.com/a"><div class="title">Dup</div></a>
  </div>
</div>
"""


def test_search_brave_scrape_parses(monkeypatch):
    monkeypatch.setattr(common, "_get", lambda *a, **k: FakeHtmlResp(BRAVE_HTML))
    out = search.search_brave_scrape("q", num=10)
    assert [r["url"] for r in out] == ["https://example.com/a", "https://example.org/b"]
    assert out[0]["title"] == "Title A"
    assert out[0]["snippet"] == "Desc A"


def test_search_brave_scrape_resolves_cloaked_links(monkeypatch):
    """Brave now serves /go/v1/<token> anchors; the interstitial names the target."""
    cloaked = """
    <div id="results">
      <div class="snippet" data-type="web">
        <a href="/go/v1/TOKEN123">
          <cite class="snippet-url">https://example.com</cite>
          <div class="title search-snippet-title">Cloaked title</div>
        </a>
        <div class="snippet-description">Cloaked desc</div>
      </div>
    </div>
    """
    interstitial = (
        '<html><body><a class="destination" href="https://example.com/article">'
        "https://example.com/article</a></body></html>"
    )
    seen = []

    def fake_get(url, *args, **kwargs):
        seen.append(url)
        if "/go/v1/" in url:
            return FakeHtmlResp(interstitial)
        return FakeHtmlResp(cloaked)

    monkeypatch.setattr(common, "_get", fake_get)
    out = search.search_brave_scrape("q", num=10)
    assert out == [{"title": "Cloaked title", "url": "https://example.com/article", "snippet": "Cloaked desc"}]
    assert seen == [
        "https://search.brave.com/search?q=q&source=web&spellcheck=0",
        "https://search.brave.com/go/v1/TOKEN123",
    ]


def test_search_brave_scrape_does_not_call_captcha_string_a_block(monkeypatch, caplog):
    """Brave's own bundle contains the word 'captcha'; that is not a challenge page."""
    page = "<html><head><script>var labels={'Switch to traditional captcha':'x'}</script></head><body></body></html>"
    monkeypatch.setattr(common, "_get", lambda *a, **k: FakeHtmlResp(page))
    with caplog.at_level("WARNING"):
        assert search.search_brave_scrape("q", num=10) == []
    assert "Blocked by anti-bot challenge" not in caplog.text


def test_search_brave_skips_requests_while_cooling_down(monkeypatch):
    calls = []
    monkeypatch.setenv("FOOTNOTE_BRAVE_COOLDOWN_SECONDS", "30")
    common._start_provider_cooldown("brave", FakeResp(429))
    monkeypatch.setattr(common, "_get", lambda *a, **k: calls.append(a[0]) or FakeHtmlResp(""))

    assert search.search_brave_scrape("python programming language") == []
    assert calls == []


@pytest.mark.parametrize("engine", ["wiby", "marginalia"])
@pytest.mark.parametrize("status_code", [202, 429, 503])
def test_a_refusal_without_a_term_does_not_switch_the_engine_off(monkeypatch, engine, status_code):
    asked = []
    monkeypatch.setattr(discovery, "_get", lambda *a, **k: asked.append(engine) or FakeResp(status_code))

    for query in ("first", "second"):
        with pytest.raises(common.ProviderRefusedError):
            getattr(search, f"search_{engine}")(query)

    assert len(asked) == 2


def test_search_wiby_skips_requests_while_cooling_down(monkeypatch):
    calls = []
    monkeypatch.setenv("FOOTNOTE_WIBY_COOLDOWN_SECONDS", "30")
    common._start_provider_cooldown("wiby", FakeResp(429))
    monkeypatch.setattr(discovery, "_get", lambda *a, **k: calls.append(a[0]) or FakeResp(200, {}))
    assert search.search_wiby("q") == []
    assert calls == []


def test_search_http_200_challenge_is_treated_as_a_refusal(monkeypatch):
    challenge = "<html><body><h1>Verify you are human</h1></body></html>"
    monkeypatch.setattr(common, "_get", lambda *a, **k: FakeHtmlResp(challenge, 200))
    with pytest.raises(common.ProviderRefusedError):
        search.search_brave_scrape("python programming language")


def test_search_200_challenge_escalates_to_the_browser_tier(monkeypatch):
    from footnote_mcp.infrastructure import browser as scraper

    monkeypatch.setenv("FOOTNOTE_BROWSER_FALLBACK", "1")
    attempts = []
    monkeypatch.setattr(
        common, "_get",
        lambda *a, **k: (attempts.append("http"), FakeHtmlResp("<html><body>Verify you are human</body></html>", 200))[1],
    )
    monkeypatch.setattr(
        scraper._RENDERER, "render",
        lambda url, lang="en", proxy=None, timeout=None: (
            attempts.append("browser"), ('<li class="b_algo">x</li>' * 200, 200, None)
        )[1],
    )
    search.search_brave_scrape("browser please", num=3)
    assert attempts == ["http", "browser"]


def test_an_engine_rests_for_the_term_it_asked_for(monkeypatch):
    calls = []

    def fake_get(*args, **kwargs):
        calls.append(args[0])
        return FakeResp(429, headers={"Retry-After": "30"})

    monkeypatch.setattr(common, "_get", fake_get)

    with pytest.raises(common.ProviderRefusedError):
        search.search_brave_scrape("first")
    assert search.search_brave_scrape("second") == []
    assert len(calls) == 1
    assert common._PROVIDER_COOLDOWN_UNTIL["brave"] > common.time.monotonic()


def test_duckduckgo_is_asked_again_after_a_refusal(monkeypatch):
    calls = []

    def fake_get(*args, **kwargs):
        calls.append(args[0])
        return FakeResp(202)

    monkeypatch.setattr(common, "_get", fake_get)

    for query in ("first", "second"):
        with pytest.raises(common.ProviderRefusedError):
            search.search_ddg(query)
    assert len(calls) == 2


def test_search_brave_scrape_respects_num(monkeypatch):
    monkeypatch.setattr(common, "_get", lambda *a, **k: FakeHtmlResp(BRAVE_HTML))
    assert len(search.search_brave_scrape("q", num=1)) == 1


def test_search_wiby_parses_public_json_and_preserves_attribution(monkeypatch):
    payload = [
        {"URL": "https://example.com/a", "Title": "Title A", "Snippet": "Snippet A", "Description": "Desc A"},
        {"URL": "https://example.org/b", "Title": "Title B", "Description": "Desc B"},
    ]
    monkeypatch.setattr(discovery, "_get", lambda *a, **k: FakeJsonResp(payload))

    out = search.search_wiby("q", num=1)

    assert out == [{
        "title": "Title A",
        "url": "https://example.com/a",
        "snippet": "Snippet A",
        "attribution": "https://wiby.me/",
    }]


def test_search_wiby_rejects_broad_but_unrelated_results(monkeypatch):
    payload = [{
        "URL": "https://example.com/geocoding",
        "Title": "Geocoding API Documentation",
        "Snippet": "Parameters and programming tutorials",
    }]
    monkeypatch.setattr(discovery, "_get", lambda *a, **k: FakeJsonResp(payload))
    assert search.search_wiby("Model Context Protocol official documentation") == []


def test_search_wiby_drops_generic_rows_beside_relevant_rows(monkeypatch):
    payload = [
        {"URL": "https://example.com/geocoding", "Title": "API Documentation", "Snippet": "Reference"},
        {"URL": "https://example.org/mcp", "Title": "Model Context Protocol", "Snippet": "Official docs"},
    ]
    monkeypatch.setattr(discovery, "_get", lambda *a, **k: FakeJsonResp(payload))
    out = search.search_wiby("Model Context Protocol official documentation")
    assert [item["url"] for item in out] == ["https://example.org/mcp"]


def test_search_marginalia_parses_public_json_and_preserves_license(monkeypatch):
    payload = {
        "license": "CC-BY-NC-SA 4.0",
        "results": [{"url": "https://example.com/a", "title": "Title A", "description": "Desc A"}],
    }
    monkeypatch.setattr(discovery, "_get", lambda *a, **k: FakeJsonResp(payload))

    out = search.search_marginalia("q", num=5)

    assert out == [{
        "title": "Title A",
        "url": "https://example.com/a",
        "snippet": "Desc A",
        "license": "CC-BY-NC-SA 4.0",
        "attribution": "https://search.marginalia.nu/",
    }]


def test_zero_key_json_providers_fail_closed(monkeypatch):
    monkeypatch.setattr(discovery, "_get", lambda *a, **k: FakeJsonResp({}, status_code=500))
    assert search.search_wiby("q") == []
    assert search.search_marginalia("q") == []


def test_merge_preserves_zero_key_attribution_and_license():
    shared = {"title": "Shared", "url": "https://example.com/a", "snippet": ""}
    out = merge._merge_engine_results({
        "ddg": [shared],
        "wiby": [{**shared, "attribution": "https://wiby.me/"}],
        "marginalia": [{**shared, "attribution": "https://search.marginalia.nu/", "license": "CC-BY-NC-SA 4.0"}],
    }, num=5)
    assert out[0]["engines"] == ["ddg", "marginalia", "wiby"]
    assert out[0]["attributions"] == ["https://search.marginalia.nu/", "https://wiby.me/"]
    assert out[0]["licenses"] == ["CC-BY-NC-SA 4.0"]


@pytest.mark.parametrize(
    "engine",
    ["ddg", "brave", "wiby", "marginalia", "searxng", "tavily"],
)
def test_every_provider_uses_the_same_relevance_contract(engine):
    unrelated = [{"title": "Property for sale", "url": "https://example.com/house", "snippet": "Apartments"}]
    assert common._prepare_source_results("Model Context Protocol", unrelated, engine) == []


def test_source_deduplication_keeps_one_row_and_best_text():
    rows = [
        {"title": "Alpha", "url": "https://example.com/a?utm_source=one", "snippet": "short"},
        {"title": "Alpha result", "url": "http://www.example.com/a#section", "snippet": "a much longer snippet"},
    ]
    out = common._prepare_source_results("Alpha", rows, "test")
    assert out == [{
        "title": "Alpha result",
        "url": "https://example.com/a?utm_source=one",
        "snippet": "a much longer snippet",
    }]


def test_duplicate_rows_from_one_engine_do_not_add_rank_votes():
    duplicate = {"title": "Alpha", "url": "https://example.com/a", "snippet": "Alpha result"}
    out = merge._merge_engine_results({"ddg": [duplicate, duplicate]}, num=5)
    assert out[0]["score"] == 1.0
    assert out[0]["engines"] == ["ddg"]


def _site_rows(site, count):
    return [{"title": "Alpha", "url": f"https://{site}/{n}", "snippet": "Alpha"} for n in range(count)]


def test_one_site_does_not_fill_the_results():
    out = merge._merge_engine_results({"ddg": [*_site_rows("a.example", 9), *_site_rows("b.example", 1)]}, num=3)
    assert "https://b.example/0" in [row["url"] for row in out]


def test_pages_of_a_single_site_keep_their_order():
    rows = _site_rows("a.example", 5)
    out = merge._merge_engine_results({"ddg": rows}, num=5)
    assert [row["url"] for row in out] == [row["url"] for row in rows]


# ── search() routing + fallback ──

def test_search_auto_merges_configured_and_zero_key_providers(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    monkeypatch.setattr(search, "search_tavily",
                        lambda q, num=10, lang="en": [{"title": "T", "url": "https://t.com", "snippet": "s", "score": 1.0, "engines": ["tavily"]}])
    monkeypatch.setattr(search, "search_ddg", lambda *a, **k: [{"title": "D", "url": "https://d.com", "snippet": ""}])
    monkeypatch.setattr(search, "search_brave_scrape", lambda *a, **k: [])
    monkeypatch.setattr(search, "search_wiby", lambda *a, **k: [])
    monkeypatch.setattr(search, "search_marginalia", lambda *a, **k: [])
    out = search.search("q", num=5)
    assert {item["url"] for item in out} == {"https://t.com", "https://d.com"}
    assert {engine for item in out for engine in item["engines"]} == {"tavily", "ddg"}


def test_explicit_provider_remains_isolated(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    monkeypatch.setattr(
        search,
        "search_tavily",
        lambda *a, **k: [{"title": "T", "url": "https://t.com", "snippet": "", "score": 1.0, "engines": ["tavily"]}],
    )
    monkeypatch.setattr(search, "search_ddg", lambda *a, **k: pytest.fail("fallback should not run"))
    out = search.search("q", num=5, provider="tavily")
    assert [item["url"] for item in out] == ["https://t.com"]
    assert out[0]["engines"] == ["tavily"]


def test_search_falls_back_to_scrape_when_provider_fails(monkeypatch):
    monkeypatch.setenv("BRAVE_API_KEY", "k")
    monkeypatch.setattr(search, "search_brave", lambda q, num=10, lang="en": (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(search, "search_ddg", lambda *a, **k: [{"title": "Dg", "url": "https://ddg.com/y", "snippet": ""}])
    monkeypatch.setattr(search, "search_brave_scrape", lambda *a, **k: [])
    monkeypatch.setattr(search, "search_wiby", lambda *a, **k: [])
    monkeypatch.setattr(search, "search_marginalia", lambda *a, **k: [])
    out = search.search("q", num=5)
    assert [r["url"] for r in out] == ["https://ddg.com/y"]


def test_search_scrape_when_no_keys(monkeypatch):
    monkeypatch.setattr(search, "search_ddg", lambda *a, **k: [{"title": "Dg", "url": "https://ddg.com/y", "snippet": ""}])
    monkeypatch.setattr(search, "search_brave_scrape", lambda *a, **k: [{"title": "Br", "url": "https://brave-hit.com/z", "snippet": ""}])
    monkeypatch.setattr(search, "search_wiby", lambda *a, **k: [{"title": "Wi", "url": "https://wiby-hit.com/w", "snippet": "", "attribution": "https://wiby.me/"}])
    monkeypatch.setattr(search, "search_marginalia", lambda *a, **k: pytest.fail("marginalia must be explicit-only"))
    out = search.search("q", num=5)
    urls = {r["url"] for r in out}
    assert {
        "https://ddg.com/y", "https://brave-hit.com/z",
        "https://wiby-hit.com/w",
    } <= urls


def test_search_auto_marginalia_merges_opt_in_provider(monkeypatch):
    monkeypatch.setattr(search, "search_ddg", lambda *a, **k: [])
    monkeypatch.setattr(search, "search_brave_scrape", lambda *a, **k: [])
    monkeypatch.setattr(search, "search_wiby", lambda *a, **k: [])
    monkeypatch.setattr(
        search,
        "search_marginalia",
        lambda *a, **k: [{
            "title": "Marginalia result",
            "url": "https://marginalia-hit.example/q",
            "snippet": "query result",
            "license": "CC-BY-NC-SA 4.0",
            "attribution": "https://search.marginalia.nu/",
        }],
    )

    out = search.search("query", num=5, provider="auto+marginalia")

    assert [item["url"] for item in out] == ["https://marginalia-hit.example/q"]
    assert out[0]["engines"] == ["marginalia"]
    assert out[0]["licenses"] == ["CC-BY-NC-SA 4.0"]


def test_a_rate_limit_never_silences_every_provider(monkeypatch):
    import time as _time

    resting = {name: _time.monotonic() + 300 for name in common._BACKOFF_ENGINES}
    monkeypatch.setattr(common, "_PROVIDER_COOLDOWN_UNTIL", resting)

    # With nothing left to ask, every engine must still be queried.
    for engine in common._BACKOFF_ENGINES:
        assert common._provider_on_cooldown(engine) is False


def test_one_resting_provider_is_skipped_while_others_work(monkeypatch):
    import time as _time

    monkeypatch.setattr(
        common, "_PROVIDER_COOLDOWN_UNTIL", {"marginalia": _time.monotonic() + 300}
    )

    assert common._provider_on_cooldown("marginalia") is True
    assert common._provider_on_cooldown("brave") is False


# ── cost-aware provider rotation ──

def _free_tier(monkeypatch, results):
    monkeypatch.setattr(search, "search_ddg", lambda *a, **k: results)
    monkeypatch.setattr(search, "search_brave_scrape", lambda *a, **k: [])
    monkeypatch.setattr(search, "search_wiby", lambda *a, **k: [])
    monkeypatch.setattr(search, "search_marginalia", lambda *a, **k: [])


def _rows(n, host="free"):
    return [
        {"title": f"quantum tunneling result {i}", "url": f"https://{host}.example/{i}", "snippet": "quantum tunneling"}
        for i in range(n)
    ]


def test_a_healthy_free_tier_spends_no_metered_credit(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    monkeypatch.setenv("FOOTNOTE_MIN_FREE_RESULTS", "3")
    _free_tier(monkeypatch, _rows(5))
    monkeypatch.setattr(search, "search_tavily", lambda *a, **k: pytest.fail("must not be charged"))

    out = search.search("quantum tunneling", num=5)

    assert out


def test_a_thin_free_tier_escalates_to_one_metered_provider(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    monkeypatch.setenv("FOOTNOTE_MIN_FREE_RESULTS", "5")
    charged = []
    _free_tier(monkeypatch, _rows(1))

    def fake_tavily(q, num=10, lang="en"):
        charged.append("tavily")
        return _rows(3, host="tavily")

    monkeypatch.setattr(search, "search_tavily", fake_tavily)

    out = search.search("quantum tunneling", num=5)

    assert charged == ["tavily"]
    assert any("tavily.example" in item["url"] for item in out)


def test_metered_providers_take_turns_instead_of_draining_the_first(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    monkeypatch.setenv("BRAVE_API_KEY", "k")
    monkeypatch.setenv("FOOTNOTE_MIN_FREE_RESULTS", "5")
    monkeypatch.setattr(search, "_metered_cursor", 0)
    charged = []
    _free_tier(monkeypatch, _rows(1))
    monkeypatch.setattr(search, "search_tavily",
                        lambda q, num=10, lang="en": charged.append("tavily") or _rows(3, "tavily"))
    monkeypatch.setattr(search, "search_brave",
                        lambda q, num=10, lang="en": charged.append("brave") or _rows(3, "brave"))

    for _ in range(4):
        search.search("quantum tunneling", num=5)

    assert charged == ["tavily", "brave", "tavily", "brave"]


def test_a_resting_metered_provider_is_skipped(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    monkeypatch.setenv("BRAVE_API_KEY", "k")
    monkeypatch.setenv("FOOTNOTE_MIN_FREE_RESULTS", "5")
    monkeypatch.setattr(search, "_metered_cursor", 0)
    charged = []
    _free_tier(monkeypatch, _rows(1))
    monkeypatch.setattr(search, "search_tavily",
                        lambda q, num=10, lang="en": charged.append("tavily") or _rows(3, "tavily"))
    monkeypatch.setattr(search, "search_brave",
                        lambda q, num=10, lang="en": charged.append("brave") or _rows(3, "brave"))
    monkeypatch.setattr(search, "_provider_on_cooldown", lambda name: name == "tavily")

    search.search("quantum tunneling", num=5)

    assert charged == ["brave"]


def test_merge_strategy_still_queries_every_configured_provider(monkeypatch):
    monkeypatch.setenv("FOOTNOTE_PROVIDER_STRATEGY", "merge")
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    monkeypatch.setenv("FOOTNOTE_MIN_FREE_RESULTS", "1")
    charged = []
    _free_tier(monkeypatch, _rows(5))
    monkeypatch.setattr(search, "search_tavily",
                        lambda q, num=10, lang="en": charged.append("tavily") or _rows(2, "tavily"))

    search.search("quantum tunneling", num=5)

    assert charged == ["tavily"]  # merge mode pays on every query, by design


def test_on_topic_noise_does_not_count_as_a_strong_free_result(monkeypatch):
    """"Geography of Spain" survives the permissive per-provider filter but answers
    nothing about August 2026; counting it as a hit kept Tavily from being asked."""
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    monkeypatch.setenv("FOOTNOTE_MIN_FREE_RESULTS", "3")
    monkeypatch.setattr(search, "_metered_cursor", 0)
    charged = []
    noise = [
        {"title": "Geography of Spain - Wikipedia", "url": "https://w.example/geo", "snippet": "Spain"},
        {"title": "100 landmarks in Spain", "url": "https://w.example/marks", "snippet": "Spain"},
        {"title": "Spain travel guide", "url": "https://w.example/guide", "snippet": "Spain"},
        {"title": "Spain photos", "url": "https://w.example/photos", "snippet": "Spain"},
    ]
    _free_tier(monkeypatch, noise)
    monkeypatch.setattr(
        search, "search_tavily",
        lambda q, num=10, lang="en": charged.append("tavily") or [
            {"title": "Spain Events August 2026 calendar", "url": "https://t.example/e",
             "snippet": "events in Spain in August 2026"}
        ],
    )

    out = search.search("Spain events August 2026", num=5)

    assert charged == ["tavily"]
    assert any("t.example" in item["url"] for item in out)
    assert all("w.example" not in item["url"] for item in out)


def test_results_that_cover_the_query_keep_the_metered_provider_unused(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    monkeypatch.setenv("FOOTNOTE_MIN_FREE_RESULTS", "3")
    real = [
        {"title": f"Spain events August 2026 guide {i}", "url": f"https://f.example/{i}",
         "snippet": "events in Spain in August 2026"}
        for i in range(4)
    ]
    _free_tier(monkeypatch, real)
    monkeypatch.setattr(search, "search_tavily", lambda *a, **k: pytest.fail("must not be charged"))

    assert search.search("Spain events August 2026", num=5)


# ── recency reaches every provider, not just the one engine that had a df param ──

def test_a_recency_window_is_translated_per_provider(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    monkeypatch.setenv("BRAVE_API_KEY", "k")
    seen = {}

    def fake_post(url, headers=None, json=None, timeout=None, **kwargs):
        seen["tavily"] = (json or {}).get("time_range")
        return FakeJsonResp({"results": []})

    def fake_get(url, headers=None, params=None, timeout=None, **kwargs):
        seen["brave"] = (params or {}).get("freshness")
        return FakeJsonResp({"web": {"results": []}})

    monkeypatch.setattr(api.http, "post", fake_post)
    monkeypatch.setattr(api.http, "get", fake_get)

    search.search_tavily("q", num=5, freshness="week")
    search.search_brave("q", num=5, freshness="week")

    assert seen == {"tavily": "week", "brave": "pw"}


def test_no_recency_window_leaves_provider_requests_untouched(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    seen = {}

    def fake_post(url, headers=None, json=None, timeout=None, **kwargs):
        seen["payload"] = json or {}
        return FakeJsonResp({"results": []})

    monkeypatch.setattr(api.http, "post", fake_post)

    search.search_tavily("q", num=5)

    assert "time_range" not in seen["payload"]


def test_a_time_boxed_free_tier_asks_only_the_engines_that_know_dates(monkeypatch):
    """Merging undated engines into a recency-filtered query is how stale content
    farms outranked the dated results."""
    asked = []
    monkeypatch.setattr(search, "search_ddg",
                        lambda q, num=None, lang="en", debug=False, df="": asked.append(("ddg", df)) or [])
    monkeypatch.setattr(search, "search_news",
                        lambda q, num=10, lang="en", freshness="week": asked.append(("news", freshness)) or [])
    monkeypatch.setattr(search, "search_brave_scrape", lambda *a, **k: asked.append(("brave", None)) or [])
    monkeypatch.setattr(search, "search_wiby", lambda *a, **k: asked.append(("wiby", None)) or [])

    search._run_free_providers("q", 5, "en", False, freshness="day")

    assert sorted(asked) == [("ddg", "d"), ("news", "day")]


# ── search-result cache, proxy and browser escalation ──

class _Resp:
    def __init__(self, status_code=200, text="", headers=None):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}


def _ddg_page(query):
    return (
        f'<div class="result"><a class="result__a" href="https://ok.example/a">{query} guide</a>'
        f'<a class="result__snippet">all about {query}</a></div>'
    )


def test_search_cache_serves_repeat_query_without_a_request(monkeypatch, tmp_path):
    monkeypatch.setenv("FOOTNOTE_SEARCH_CACHE", str(tmp_path))
    monkeypatch.setenv("FOOTNOTE_SEARCH_CACHE_TTL", "3600")
    calls = []
    monkeypatch.setattr(
        common, "_get",
        lambda url, *a, **k: (calls.append(url), _Resp(200, _ddg_page("postgres vacuum")))[1],
    )

    first = search.search_ddg("postgres vacuum", num=3)
    assert first and len(calls) == 1

    second = search.search_ddg("postgres vacuum", num=3)
    assert second == first
    assert len(calls) == 1, "a cached query must not reach the network"

    search.search_ddg("something else", num=3)
    assert len(calls) == 2, "a different query must not be served from the first one's entry"


def test_search_cache_never_stores_a_block(monkeypatch, tmp_path):
    monkeypatch.setenv("FOOTNOTE_SEARCH_CACHE", str(tmp_path))
    monkeypatch.setenv("FOOTNOTE_SEARCH_CACHE_TTL", "3600")
    monkeypatch.setattr(common, "_get", lambda url, *a, **k: _Resp(202))
    with pytest.raises(common.ProviderRefusedError):
        search.search_ddg("kafka rebalance", num=3)

    calls = []
    monkeypatch.setattr(
        common, "_get",
        lambda url, *a, **k: (calls.append(url), _Resp(200, _ddg_page("kafka rebalance")))[1],
    )
    assert search.search_ddg("kafka rebalance", num=3)
    assert calls, "a refusal must not be cached as an empty result set"


def test_refused_search_retries_through_a_proxy(monkeypatch):
    monkeypatch.setenv("FOOTNOTE_PROXIES", "http://proxy.invalid:8080")
    attempts = []

    def fake_get(url, lang="en", **kwargs):
        if kwargs.get("proxies"):
            attempts.append("proxy")
            return _Resp(200, _ddg_page("proxy probe"))
        attempts.append("direct")
        return _Resp(202)

    monkeypatch.setattr(common, "_get", fake_get)
    assert search.search_ddg("proxy probe", num=3)
    assert attempts == ["direct", "proxy"]


def test_browser_tier_is_used_for_brave_but_not_duckduckgo(monkeypatch):
    """DuckDuckGo serves Chromium an error stub, so it opts out of the tier."""
    from footnote_mcp.infrastructure import browser as scraper

    monkeypatch.setenv("FOOTNOTE_BROWSER_FALLBACK", "1")
    attempts = []
    monkeypatch.setattr(
        common, "_get", lambda url, *a, **k: (attempts.append("http"), _Resp(202))[1]
    )
    monkeypatch.setattr(
        scraper._RENDERER, "render",
        lambda url, lang="en", proxy=None, timeout=None: (
            attempts.append("browser"), ('<li class="b_algo">x</li>' * 200, 200, None)
        )[1],
    )

    with pytest.raises(common.ProviderRefusedError):
        search.search_ddg("no browser here", num=3)
    assert attempts == ["http"]

    attempts.clear()
    search.search_brave_scrape("browser please", num=3)
    assert attempts == ["http", "browser"]


def test_browser_tier_rejects_a_too_small_page(monkeypatch):
    from footnote_mcp.infrastructure import browser as scraper

    monkeypatch.setenv("FOOTNOTE_BROWSER_FALLBACK", "1")
    monkeypatch.setattr(common, "_get", lambda url, *a, **k: _Resp(202))
    monkeypatch.setattr(
        scraper._RENDERER, "render",
        lambda url, lang="en", proxy=None, timeout=None: ("<html><body>stub</body></html>", 200, None),
    )
    with pytest.raises(common.ProviderRefusedError):
        search.search_brave_scrape("tiny stub", num=3)


def test_cached_search_wrapper_accepts_provider_specific_positional_args(monkeypatch):
    """The cache wrapper binds each provider's own signature, so a parameter
    only one provider has (ddg's df) survives a positional call."""
    monkeypatch.setattr(duckduckgo, "_search_fetch", lambda *a, **k: ("", None))
    monkeypatch.setattr(search, "_provider_on_cooldown", lambda engine: False)
    assert search.search_ddg("q", 5, "en", False, "w") == []


def test_dictionary_rows_matching_only_a_question_word_are_dropped():
    """A natural-language question used to make its own function words
    distinctive, so a definition page for "many" counted as relevant."""
    rows = [
        {"title": "MANY Definition & Meaning", "url": "https://dictionary.example/many", "snippet": "A large number."},
        {"title": "Eurozone", "url": "https://en.wikipedia.org/wiki/Eurozone", "snippet": "The euro is the currency."},
    ]
    out = common._prepare_source_results("how many countries use the euro", rows, "ddg")
    assert [item["url"] for item in out] == ["https://en.wikipedia.org/wiki/Eurozone"]


def test_question_words_are_not_search_terms():
    assert common._search_terms("how many countries use the euro") == {"countries", "use", "euro"}
    assert common._search_terms("сколько стран используют евро") == {"стран", "используют", "евро"}


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://bing.com/x", True),
        ("https://www.bing.com/x", True),
        ("//www.bing.com/x", True),
        ("https://climbing.com/x", False),
        ("https://bing.com.example.org/", False),
        ("https://example.org/?u=bing.com", False),
    ],
)
def test_on_domain_matches_only_the_domain_and_its_subdomains(url, expected):
    assert common._on_domain(url, "bing.com") is expected


def test_brave_waits_out_a_rate_limit_then_opens_the_browser(monkeypatch):
    from footnote_mcp.infrastructure import browser as scraper

    retries = []
    monkeypatch.setenv("FOOTNOTE_BROWSER_FALLBACK", "1")
    monkeypatch.setattr(common, "_get", lambda *a, **k: retries.append(k["max_retries"]) or _Resp(429))
    monkeypatch.setattr(scraper._RENDERER, "render", lambda *a, **k: (None, None, "refused too"))

    with pytest.raises(common.ProviderRefusedError):
        search.search_brave_scrape("limited", num=3)
    assert retries == [1]


# ── other sources when the web has little ──

def _empty_web(monkeypatch):
    for engine in ("search_ddg", "search_wiby", "search_exa", "search_parallel", "search_brave_scrape"):
        monkeypatch.setattr(search, engine, lambda *a, **k: [])


def test_other_sources_answer_when_the_web_finds_nothing(monkeypatch):
    _empty_web(monkeypatch)
    entry = {"title": "Vasily Klyuchevsky", "url": "https://en.wikipedia.org/wiki/K", "snippet": "historian"}
    stray = {"title": "Peter the Great", "url": "https://en.wikipedia.org/wiki/P", "snippet": "tsar"}
    monkeypatch.setattr(search, "encyclopedia_search", lambda *a, **k: {"results": [entry, stray]})
    monkeypatch.setattr(search, "papers_search", lambda *a, **k: {"results": [], "error": "HTTP 500"})

    results, status = search.search_with_status("Vasily Klyuchevsky")

    assert [row["url"] for row in results] == [entry["url"]]
    assert results[0]["engines"] == ["encyclopedia"]
    assert status["papers"] == "failed: HTTP 500"


def test_undated_sources_do_not_answer_a_time_boxed_search(monkeypatch):
    _empty_web(monkeypatch)
    for source in ("encyclopedia_search", "papers_search"):
        monkeypatch.setattr(search, source, lambda *a, **k: pytest.fail("has no dates to filter by"))

    assert search.search_with_status("q", freshness="day")[0] == []


def test_a_rate_limit_sent_as_a_protocol_error_is_a_refusal(monkeypatch):
    body = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "You've hit the free-tier rate limit"}}
    monkeypatch.setattr(mcp_client.http, "post", lambda *a, **k: FakeResp(200, content=json.dumps(body).encode()))
    with pytest.raises(common.ProviderRefusedError):
        mcp_client.call_tool("parallel", "https://example.org", "search", {})
    assert not common._provider_on_cooldown("parallel")


# ── news ──

def _feed(*articles):
    items = "".join(
        f"<item><title>{title}</title><link>http://www.bing.com/news/apiclick.aspx?ref=x&amp;url={link}&amp;c=1</link>"
        f"<description>text</description><pubDate>{date}</pubDate></item>"
        for title, link, date in articles
    )
    return f'<?xml version="1.0"?><rss><channel>{items}</channel></rss>'


def _rfc822(**ago):
    return format_datetime(datetime.now(timezone.utc) - timedelta(**ago))


def test_news_returns_publisher_links_with_dates_and_drops_old_articles(monkeypatch):
    feed = _feed(
        ("Fresh", "https%3a%2f%2fa.example%2f1", _rfc822(hours=2)),
        ("Also fresh", "https%3a%2f%2fb.example%2f2", _rfc822(hours=3)),
        ("Old", "https%3a%2f%2fa.example%2f3", _rfc822(days=3)),
        ("Undated", "https%3a%2f%2fa.example%2f4", ""),
    )
    monkeypatch.setattr(common, "_get", lambda *a, **k: _Resp(200, feed))

    out = news.search_news("noticias", lang="es", freshness="day")

    assert [row["url"] for row in out] == ["https://a.example/1", "https://b.example/2"]
    assert all(row["published"] for row in out)


def test_time_boxed_results_are_cached_only_briefly(monkeypatch, tmp_path):
    monkeypatch.setenv("FOOTNOTE_SEARCH_CACHE", str(tmp_path))
    monkeypatch.setenv("FOOTNOTE_SEARCH_CACHE_TTL", "86400")
    calls = []
    feed = _feed(("Fresh", "https%3a%2f%2fa.example%2f1", _rfc822(hours=2)))
    monkeypatch.setattr(common, "_get", lambda *a, **k: calls.append(1) or _Resp(200, feed))

    news.search_news("noticias", freshness="day")
    news.search_news("noticias", freshness="day")
    assert len(calls) == 1

    monkeypatch.setattr(common, "_TIME_BOXED_CACHE_TTL", 0.0)
    news.search_news("noticias", freshness="day")
    assert len(calls) == 2


def test_status_explains_an_empty_engine_while_news_still_answers(monkeypatch):
    monkeypatch.setenv("FOOTNOTE_DDG_COOLDOWN_SECONDS", "80")
    common._start_provider_cooldown("ddg", FakeResp(202))
    row = {"title": "T", "url": "https://a.example/1", "snippet": "", "published": datetime.now(timezone.utc).isoformat()}
    monkeypatch.setattr(search, "search_news", lambda *a, **k: [row])

    results, status = search.search_with_status("noticias", freshness="day")

    assert results[0]["published"] == row["published"]
    assert status["news"] == "1 results"
    assert status["ddg"].startswith("rate limited, retry in")


def test_status_says_when_an_engine_refused(monkeypatch):
    monkeypatch.setattr(common, "_get", lambda *a, **k: FakeResp(202))
    monkeypatch.setattr(search, "search_news", lambda *a, **k: [])
    status = search.search_with_status("noticias", freshness="day")[1]
    assert status["ddg"] == "refused this request, will be asked again next time"


def test_keyless_services_join_the_free_engines_unless_switched_off(monkeypatch):
    _free_tier(monkeypatch, _rows(5))
    monkeypatch.setattr(search, "search_exa", lambda *a, **k: _rows(2, "exa"))
    monkeypatch.setattr(search, "search_parallel", lambda *a, **k: _rows(3, "parallel"))
    assert not {"exa", "parallel"} & set(search.search_with_status("quantum tunneling")[1])

    monkeypatch.delenv("FOOTNOTE_EXA_SEARCH")
    monkeypatch.delenv("FOOTNOTE_PARALLEL_SEARCH")
    status = search.search_with_status("quantum tunneling")[1]
    assert (status["exa"], status["parallel"]) == ("2 results", "3 results")


def test_search_parallel_parses_results(monkeypatch):
    monkeypatch.delenv("FOOTNOTE_PARALLEL_SEARCH")
    text = json.dumps({"results": [{"url": "https://a.com", "title": "A", "excerpts": ["one\ntwo", "three"]}]})
    reply = _exa_reply({"content": [{"type": "text", "text": text}]})
    monkeypatch.setattr(mcp_client.http, "post", lambda *a, **k: reply)

    out = search.search_parallel("q")

    assert [(row["title"], row["url"], row["snippet"]) for row in out] == [("A", "https://a.com", "one two three")]


def test_a_rate_limit_told_in_words_is_a_refusal(monkeypatch):
    monkeypatch.delenv("FOOTNOTE_EXA_SEARCH")
    reply = _exa_reply({"isError": True, "content": [{"type": "text", "text": "You've hit the rate limit"}]})
    monkeypatch.setattr(mcp_client.http, "post", lambda *a, **k: reply)
    with pytest.raises(common.ProviderRefusedError):
        search.search_exa("q")
    assert not common._provider_on_cooldown("exa")


def test_brave_is_asked_only_when_the_other_free_engines_found_little(monkeypatch):
    asked = []
    _free_tier(monkeypatch, _rows(5))
    monkeypatch.setattr(search, "search_brave_scrape", lambda *a, **k: asked.append("brave") or [])
    search.search("quantum tunneling")
    assert asked == []

    _free_tier(monkeypatch, _rows(1))
    monkeypatch.setattr(search, "search_brave_scrape", lambda *a, **k: asked.append("brave") or [])
    search.search("quantum tunneling")
    assert asked == ["brave"]


def test_news_keeps_articles_that_share_no_word_with_the_query(monkeypatch):
    feed = _feed(("Feijóo inicia los contactos", "https%3a%2f%2fa.example%2f1", _rfc822(hours=2)))
    monkeypatch.setattr(common, "_get", lambda *a, **k: _Resp(200, feed))
    monkeypatch.setattr(search, "search_news", news.search_news)
    assert len(search.search("noticias España", provider="news", freshness="day")) == 1


def test_a_provider_without_dates_says_so_instead_of_failing():
    assert search.search_with_status("q", provider="wiby", freshness="week") == ([], {"wiby": "cannot filter by date"})


def test_distinct_documents_survive_source_deduplication_and_merge():
    base = "https://example.org/report?"
    rows = [{"url": base + query, "title": "Report", "snippet": ""} for query in (
        "id=1", "id=2", "id=A", "id=a", "id=1&utm_source=feed#page=3",
    )]
    prepared = common._prepare_source_results("Report", rows, "ddg")
    assert [r["url"] for r in prepared] == [r["url"] for r in rows[:4]]
    merged = merge._merge_engine_results({"ddg": prepared, "brave": [rows[-1]]})
    assert len(merged) == 4
    assert merged[0]["engines"] == ["brave", "ddg"]
    assert merge._normalize_url(base + "id=1&lang=en") == merge._normalize_url(base + "lang=en&id=1")


def test_ref_can_identify_a_document():
    rows = [{"title": "Report", "url": f"https://example.org/view?ref={ref}", "snippet": ""}
            for ref in ("1", "2", "1&utm_source=test")]
    assert common._prepare_source_results("Report", rows, "ddg") == rows[:2]
    assert len(merge._merge_engine_results({"ddg": rows})) == 2
