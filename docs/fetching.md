# Fetching, anti-bot ladder, and politeness

`web_read` fetches through an escalation ladder
([`infrastructure/browser.py`](../src/footnote_mcp/infrastructure/browser.py)): the cheapest method runs first and escalates
only when a result looks blocked or empty. A block/quality detector decides when to escalate;
a per-domain rate limiter, circuit breaker, and negative cache keep it polite. The tier used
and the full attempt trace come back in `fetch_tier` / `scrape_tiers`.

| Tier | Method | Enabled by |
|------|--------|-----------|
| 1 | HTTP (curl_cffi TLS impersonation) | always |
| 2 | HTTP through a rotating proxy | `FOOTNOTE_PROXIES` set |
| 3 | Headless Chromium (runs JavaScript) | `FOOTNOTE_BROWSER_FALLBACK=1` (default on) |
| 4 | Chromium through a proxy | proxies + browser |
| 5 | Hosted scrape API (Firecrawl / ScrapingBee) | `FOOTNOTE_SCRAPE_API` set |

With nothing configured it is the plain HTTP path plus an automatic browser fallback for
JavaScript-rendered pages.

| Env var | Default | Purpose |
|---------|---------|---------|
| `FOOTNOTE_BROWSER_FALLBACK` | `1` | Escalate blocked/JS pages to headless Chromium. |
| `FOOTNOTE_BROWSER_TIMEOUT` | `25` | Seconds to wait for a page in Chromium. |
| `FOOTNOTE_BLOCK_PRIVATE_NETWORK` | `0`; `1` on the hosted server | Refuse URLs, redirects and page requests that lead to non-public addresses. |
| `FOOTNOTE_PROXIES` | _(none)_ | Comma-separated proxy URLs; sticky per domain with health tracking. |
| `FOOTNOTE_PROXY_COOLDOWN` | `300` | Seconds to rest a proxy after it fails. |
| `FOOTNOTE_SCRAPE_API` | _(none)_ | `firecrawl` or `scrapingbee` (needs the matching API key). |
| `FOOTNOTE_DOMAIN_RPS` / `_BURST` | `3` / `5` | Per-domain rate limit (token bucket). |
| `FOOTNOTE_BREAKER_THRESHOLD` / `_COOLDOWN` | `5` / `120` | Per-domain circuit breaker. |
| `FOOTNOTE_NEGCACHE_TTL` | `300` | Seconds to remember a blocked URL. |
| `FOOTNOTE_RETRY_AFTER_MAX_SECONDS` | `30` | Longest a request blocks waiting out a 429/503 before handing the refusal back. |
| `FOOTNOTE_HTTP_CACHE` | `1` | Store `ETag`/`Last-Modified` and revalidate with conditional requests. |
| `FOOTNOTE_HTTP_CACHE_MAX_BYTES` | `1000000` | Largest body kept for revalidation. |
| `FOOTNOTE_THIN_CONTENT_CHARS` | `200` | Below this extracted length, a script-heavy page counts as a JS shell. |

Only `http` and `https` URLs are fetched; `file://` and other schemes are always refused.

Search requests use the same ladder in a reduced form: a refused search page is
retried through a proxy, and for Brave rendered in Chromium. See
[search-backends.md](search-backends.md#surviving-a-rate-limit).

The HTTP fetcher uses [per-domain rate limits](../src/footnote_mcp/infrastructure/rate_limit.py)
and honors `Retry-After` on 429 and 503 responses. The browser fallback ladder checks the circuit
breaker and remembers blocked URLs for the configured timeout.

## Runtime data

```text
~/.footnote-mcp/source_cache/        # persistent page cache (with provenance)
~/.footnote-mcp/source_cache/http/   # ETag/Last-Modified bodies for conditional requests
~/.footnote-mcp/search_cache/        # search engine results
```

The server deletes entries older than `FOOTNOTE_CACHE_MAX_AGE_DAYS` (default `30`, `0` keeps
them) when it starts and once a day after that.

Page reads, file parses and table extractions are reused independently for
`FOOTNOTE_SOURCE_CACHE_TTL` seconds (default `86400`, or 24 hours). Set it to `0` to
disable reuse. Saved pages remain available as dated MCP resources until cleanup.

Override the cache location with `FOOTNOTE_SOURCE_CACHE=/path/to/cache footnote-mcp`.
