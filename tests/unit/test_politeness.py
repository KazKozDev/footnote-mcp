"""Politeness applied at the request funnel: pacing, rate-limit backoff,
and conditional requests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import pytest

from footnote_mcp.infrastructure import browser as scraper
from footnote_mcp.infrastructure import fetch, http_cache
from footnote_mcp.infrastructure import rate_limit as politeness


class FakeResp:
    def __init__(self, status_code=200, text="<html><body>ok</body></html>", headers=None):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}


@pytest.fixture(autouse=True)
def _clean_politeness():
    politeness.reset_state()
    yield
    politeness.reset_state()


# ── Retry-After parsing ──

def test_retry_after_reads_delta_seconds_and_respects_default():
    resp = FakeResp(429, "", {"Retry-After": "7"})
    assert politeness.retry_after_seconds(resp, default=2.0) == 7.0
    # The caller's own backoff wins when the server asks for less.
    assert politeness.retry_after_seconds(FakeResp(429), default=2.0) == 2.0


def test_retry_after_reads_http_date_form():
    when = datetime.now(timezone.utc) + timedelta(seconds=30)
    resp = FakeResp(503, "", {"Retry-After": format_datetime(when)})

    seconds = politeness.retry_after_seconds(resp)

    assert 20 <= seconds <= 35


def test_retry_after_is_capped():
    resp = FakeResp(429, "", {"Retry-After": "99999"})
    assert politeness.retry_after_seconds(resp, cap=60.0) == 60.0


# ── item 1: the limiter sits in _get, so nothing can route around it ──

def test_every_get_takes_a_token_for_its_domain(monkeypatch):
    taken = []
    monkeypatch.setattr(fetch.RATE_LIMITER, "acquire", lambda domain: taken.append(domain) or 0.0)
    monkeypatch.setattr(fetch.http, "get", lambda *a, **k: FakeResp())

    fetch._get("https://data.gov.example/tables/1")
    fetch._get("https://other.example/x")

    assert taken == ["data.gov.example", "other.example"]


def test_scraper_and_fetch_share_one_limiter():
    # Two buckets would mean neither enforces the configured rate.
    assert scraper._RATE_LIMITER is fetch.RATE_LIMITER
    assert scraper._BREAKER is fetch.BREAKER
    assert scraper._NEG_CACHE is politeness.NEG_CACHE


# ── item 2: status-aware retry ──

def test_get_waits_out_a_429_then_retries(monkeypatch):
    slept = []
    responses = [FakeResp(429, "", {"Retry-After": "2"}), FakeResp(200, "<html>ok</html>")]
    monkeypatch.setattr(fetch.http, "get", lambda *a, **k: responses.pop(0))
    monkeypatch.setattr(fetch.time, "sleep", lambda s: slept.append(s))

    resp = fetch._get("https://slow.example/a", max_retries=2)

    assert resp.status_code == 200
    assert slept == [2.0]


def test_get_hands_back_the_refusal_when_the_wait_exceeds_the_cap(monkeypatch):
    monkeypatch.setenv("FOOTNOTE_RETRY_AFTER_MAX_SECONDS", "5")
    slept = []
    monkeypatch.setattr(fetch.http, "get", lambda *a, **k: FakeResp(429, "", {"Retry-After": "600"}))
    monkeypatch.setattr(fetch.time, "sleep", lambda s: slept.append(s))

    resp = fetch._get("https://slow.example/a", max_retries=2)

    # Blocking a tool call for ten minutes helps nobody; the breaker keeps the
    # next callers away instead.
    assert resp.status_code == 429
    assert slept == []


def test_repeated_refusals_open_the_breaker_for_that_domain(monkeypatch):
    monkeypatch.setenv("FOOTNOTE_BREAKER_THRESHOLD", "2")
    monkeypatch.setattr(fetch.http, "get", lambda *a, **k: FakeResp(429, ""))
    monkeypatch.setattr(fetch.time, "sleep", lambda s: None)

    for _ in range(2):
        fetch._get("https://blocked.example/a", max_retries=0)

    assert politeness.BREAKER.is_open("blocked.example") is True
    assert politeness.BREAKER.is_open("fine.example") is False


def test_a_successful_response_clears_earlier_failures(monkeypatch):
    monkeypatch.setenv("FOOTNOTE_BREAKER_THRESHOLD", "3")
    monkeypatch.setattr(fetch.time, "sleep", lambda s: None)
    monkeypatch.setattr(fetch.http, "get", lambda *a, **k: FakeResp(503, ""))
    fetch._get("https://flaky.example/a", max_retries=0)
    fetch._get("https://flaky.example/a", max_retries=0)

    monkeypatch.setattr(fetch.http, "get", lambda *a, **k: FakeResp(200, "<html>ok</html>"))
    fetch._get("https://flaky.example/a", max_retries=0)

    monkeypatch.setattr(fetch.http, "get", lambda *a, **k: FakeResp(503, ""))
    fetch._get("https://flaky.example/a", max_retries=0)

    assert politeness.BREAKER.is_open("flaky.example") is False


def test_get_remembers_a_blocked_url_in_the_negative_cache(monkeypatch):
    monkeypatch.setenv("FOOTNOTE_NEGCACHE_TTL", "60")
    calls = []
    monkeypatch.setattr(
        fetch.http, "get", lambda *a, **k: (calls.append(a[0]), FakeResp(403, ""))[1]
    )

    assert fetch._get("https://blocked.example/page").status_code == 403
    with pytest.raises(RuntimeError, match="recently blocked"):
        fetch._get("https://blocked.example/page")
    assert len(calls) == 1, "a negative-cached URL must not hit the network again"


def test_a_rate_limited_url_may_be_asked_again(monkeypatch):
    monkeypatch.setenv("FOOTNOTE_NEGCACHE_TTL", "60")
    monkeypatch.setattr(fetch.http, "get", lambda *a, **k: FakeResp(429, ""))

    assert fetch._get("https://busy.example/search", max_retries=0).status_code == 429
    assert fetch._get("https://busy.example/search", max_retries=0).status_code == 429


def test_a_404_is_returned_untouched(monkeypatch):
    slept = []
    monkeypatch.setattr(fetch.http, "get", lambda *a, **k: FakeResp(404, ""))
    monkeypatch.setattr(fetch.time, "sleep", lambda s: slept.append(s))

    assert fetch._get("https://x.example/missing", max_retries=2).status_code == 404
    assert slept == []  # a missing page is not a rate limit


def test_stored_validators_are_sent_and_a_304_is_served_from_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("FOOTNOTE_HTTP_CACHE", "1")
    monkeypatch.setenv("FOOTNOTE_SOURCE_CACHE", str(tmp_path))
    url = "https://gov.example/report"
    body = "<html><body>Annual report 2026</body></html>"

    assert http_cache.store(url, FakeResp(200, body, {"ETag": '"v1"'})) is True

    sent = {}

    def fake_get(u, lang="en", cookies=None, max_retries=2, timeout=15, extra_headers=None, proxies=None):
        sent.update(extra_headers or {})
        return FakeResp(304, "", {})

    monkeypatch.setattr(fetch, "_get", fake_get)

    fetched_url, html, _pub, err = fetch.fetch_page(url)

    assert sent == {"If-None-Match": '"v1"'}
    assert err is None
    assert html == body  # served locally; no body crossed the wire


def test_a_response_without_a_validator_is_not_stored(monkeypatch, tmp_path):
    monkeypatch.setenv("FOOTNOTE_HTTP_CACHE", "1")
    monkeypatch.setenv("FOOTNOTE_SOURCE_CACHE", str(tmp_path))
    url = "https://nocache.example/page"

    assert http_cache.store(url, FakeResp(200, "<html>x</html>", {})) is False
    assert http_cache.conditional_headers(url) == {}
    assert http_cache.load(url) is None


def test_a_304_without_a_local_copy_falls_back_to_a_full_fetch(monkeypatch, tmp_path):
    monkeypatch.setenv("FOOTNOTE_HTTP_CACHE", "1")
    monkeypatch.setenv("FOOTNOTE_SOURCE_CACHE", str(tmp_path))
    responses = [FakeResp(304, "", {}), FakeResp(200, "<html>fresh</html>", {})]
    monkeypatch.setattr(fetch, "_get", lambda *a, **k: responses.pop(0))

    _url, html, _pub, err = fetch.fetch_page("https://gov.example/gone-from-cache")

    assert err is None
    assert html == "<html>fresh</html>"


def test_http_cache_is_off_when_disabled(monkeypatch, tmp_path):
    monkeypatch.setenv("FOOTNOTE_HTTP_CACHE", "0")
    monkeypatch.setenv("FOOTNOTE_SOURCE_CACHE", str(tmp_path))
    url = "https://gov.example/report"

    assert http_cache.store(url, FakeResp(200, "<html>x</html>", {"ETag": '"v1"'})) is False
    assert list(tmp_path.glob("**/*.json")) == []
