# Search backends

`web_search` routes through a provider layer. A configured zero-key SearXNG instance is tried
first, followed by keyed providers and finally the zero-key engines: DuckDuckGo, Exa, Parallel, Wiby and Brave.
Marginalia remains available as an explicit provider. Results are normalized to one shape
regardless of backend. Every provider is relevance-filtered and deduplicated before
cross-provider merging; repeated URLs from the same provider do not receive an agreement bonus.
With `freshness` set, only DuckDuckGo and the news feed are asked among the free engines, because
the others do not date their results. `provider_status` in the answer says what each engine returned
or why it did not, for example `rate limited, retry in 80s`.

| Provider | Env vars | Notes |
|----------|----------|-------|
| SearXNG | `FOOTNOTE_SEARXNG_URL` (or `SEARXNG_URL`) | Zero-key JSON API; instance must enable JSON output. |
| Tavily | `TAVILY_API_KEY` | LLM-oriented search API. |
| Brave | `BRAVE_API_KEY` | Independent web index. |
| Ollama | `OLLAMA_API_KEY` | Hosted search on ollama.com, separate from a local Ollama. At most 10 results; no date filter, so it is skipped when `freshness` is set. |
| Exa | none; `FOOTNOTE_EXA_SEARCH=0` switches it off | Keyless search through Exa's public MCP endpoint, with an unpublished rate limit. At most 10 results are requested; skipped when `freshness` is set. Queries go to Exa under [its terms](https://exa.ai/terms), which let it store them and use them to improve its products. |
| Parallel | none; `FOOTNOTE_PARALLEL_SEARCH=0` switches it off | Keyless search through Parallel's public MCP endpoint. Results are not cached; skipped when `freshness` is set. |
| News | none | Bing's news feed. Every article has a publication date in `published`. Used by `news_search`, with `freshness`, and when the web finds little. |
| DuckDuckGo | none | Scraped, no key. |
| Brave | none | Scraped, no key. Asked only when the other free engines find little, because it takes about ten extra requests to read result addresses. If refused, it is tried once more and then in Chromium. |
| Wiby | none | Public JSON endpoint; result metadata includes required Wiby attribution. |
| Marginalia | none | Shared public API; result metadata preserves its `CC-BY-NC-SA 4.0` license. |

## Free first, metered only if needed

Under the default strategy, `auto` does **not** call every configured provider on every query.
The free tier runs first — DuckDuckGo, Exa, Parallel and Wiby, plus a self-hosted SearXNG, then,
if they find little, Brave, the news feed, Wikipedia with Wikidata, and Crossref with arXiv at the same
time. From these sources only results that mention at least half of the query's distinctive words are kept.
With `freshness` set this second step is skipped, because most of them cannot filter by date. Only if that returns fewer than `FOOTNOTE_MIN_FREE_RESULTS` strong
matches (default `3`) is a metered provider called, and then just one: Tavily, the Brave API
and Ollama take turns, so one quota is not drained while the others sit unused. If the chosen
one answers empty, exactly one alternate is tried.

| Variable | Default | Effect |
|---|---|---|
| `FOOTNOTE_MIN_FREE_RESULTS` | `3` | Strong free results below which a metered call is worth spending |
| `FOOTNOTE_PROVIDER_STRATEGY` | `cost_aware` | Set to `merge` to call every configured provider on every query, as older versions did |

A keyed provider with no key set is skipped entirely rather than failing. So the server searches perfectly well with no keys at all — it simply never has a
metered tier to fall back on when the free one comes up thin.

Marginalia is excluded from `auto` because its shared public endpoint can be slow; use
`provider="auto+marginalia"` to include it, or `provider="marginalia"` to isolate it. Force one
isolated backend with the `provider` argument
(`searxng`/`tavily`/`brave`/`ollama`/`exa`/`parallel`/`news`/`wiby`/`marginalia`/`scrape`); forcing one whose key is
missing returns nothing rather than falling back. An engine that refuses a request is
asked again on the next one, unless it sent `Retry-After`. To add a pause of your own, set
`FOOTNOTE_BRAVE_COOLDOWN_SECONDS`, `FOOTNOTE_DDG_COOLDOWN_SECONDS` and so on.

## Specialized zero-key discovery

The public MCP surface is organized by user intent rather than by HTTP API:

| Intent tool | Backends | Routing notes |
|-------------|----------|---------------|
| `news_search` | Bing news feed | Dated articles from the last week, or from `freshness`. Falls back to pages DuckDuckGo dates within the period. |
| `papers_search` | Crossref + arXiv | Set `source` to `crossref` or `arxiv` for a single index. |
| `encyclopedia_search` | Wikipedia + Wikidata | Entity search by default; optional read-only SPARQL for structured facts. |
| `github_search` | GitHub REST search | Public zero-key requests work at GitHub's unauthenticated rate limit; `GITHUB_TOKEN` is optional. |
| `web_archive` | Wayback + Common Crawl | Accepts a URL/host pattern. `fetch_text=true` attempts archived-content extraction. |

`encyclopedia_search`, `papers_search` and `github_search` add web results when fewer than
`FOOTNOTE_MIN_FREE_RESULTS` of their own mention the words of the query or the source fails; a `sparql`
query never does. If little is found anywhere, `next_step` suggests what to try.
The search tools return `title`, `url`, `snippet`, `published`, `authors`, `source`, and
`source_type` where those fields apply.

## Deep search

`web_deep_search` is a separate, slower research loop. It accepts an optional `sources`
array (`web`, `news`, `papers`, `encyclopedia`, `github`, `archive`); with an empty array it always
uses general web discovery and adds specialized sources when the query signals their intent.

By default the calling model does the thinking. It passes its own `queries`, the server searches
and reads pages for all of them, and returns up to 12 exact `passages`. If fewer than two pages
say something about a part of the question, the server makes another round: first in news, Wikipedia, papers
and GitHub, then through the pages it has not read yet. It stops after `max_iterations` rounds or about a
minute, and the calling model decides whether to ask again.

For a single definition question in English or Russian, the server can extract a direct
statement such as “Paris is the capital of France” without a model. This also applies when
the model returns no candidates. The evidence records `extraction_method: direct_match` in
its provenance. These matches are literal and cannot establish a complete list.

To run the whole loop on the server instead, set `model` (or `FOOTNOTE_RESEARCH_MODEL`). This enables requirement decomposition, gap-specific
query planning, and strict fact extraction. It maintains a serializable research state and
evidence ledger, expands fetch/chunk budgets across iterations, parses HTML tables and linked
CSV/XLS/XLSX/PDF/JSON files, and verifies `subject`, `metric`, `period`, `value`, and `unit`
against an exact source quote before admitting an item. The result includes `answer_ready`,
unresolved requirements, per-iteration diagnostics, and the cumulative funnel
`candidates → deduplicated_documents → relevant_documents → successful_fetches → extracted_facts → verified_evidence`.

## Semantic reranking

Pass `semantic: true` to `web_search` to reorder by meaning rather than keyword overlap: it
over-fetches, embeds query and results with bge-m3, and sorts by cosine similarity (each
result gains `semantic_score`). Best-effort — with no embedding runtime available the original
order is returned.

The weights are the same either way; only the runtime differs. `FOOTNOTE_EMBED_BACKEND=ollama`
talks to a running daemon, which costs nothing extra where one is already installed.
`local` loads `BAAI/bge-m3` through transformers inside the server process — install
`pip install 'footnote-mcp[embed]'` first. That path needs no daemon, which makes it the only one that
works on a hosted instance. `auto` (the default) tries the daemon and
falls back to in-process. Model name: `FOOTNOTE_EMBED_MODEL` (default `bge-m3`, mapped to
`BAAI/bge-m3` for the in-process backend).

## Surviving a rate limit

The scraped engines are free, which means their budget is a rate limit rather
than a bill. Three things defend it.

**Requests look like a search, not a typed URL.** Queries carry `Referer`,
`Origin` and `Sec-Fetch-Site` for the engine's own domain. Measured against
live DuckDuckGo from a cool IP at one request per second: 2 accepted without
those headers, 7 with them.

**Repeat queries are answered from disk.** Results from DuckDuckGo, Exa and
Brave are cached for `FOOTNOTE_SEARCH_CACHE_TTL` seconds (default 86400) under
`FOOTNOTE_SEARCH_CACHE` (default `~/.footnote-mcp/search_cache/`). A refusal is
never cached, so a block does not turn into a day of empty answers.

**A refusal escalates before it gives up.** A `202`/`429` is retried through a
rotating proxy when `FOOTNOTE_PROXIES` is set, and then, for Brave,
rendered in headless Chromium. When every tier is refused, the status note of that engine says
so, the other engines answer, and the next query asks it again.

DuckDuckGo deliberately skips the browser tier: `html.duckduckgo.com` and
`lite.duckduckgo.com` answer Chromium with a 273-byte error stub, and the main
site returns a shell with no result nodes, so rendering would trade a clean
refusal for an empty page. Its two hosts also share one rate-limit budget — a
lite request sent right after html refuses is refused too — so `lite` is only
tried when html fails some other way.

**An engine rests only when it says for how long.** A `Retry-After` term is written to
`provider_cooldowns.json` in the source cache, so a restarted server keeps to it too. If every
free engine is resting at once, they are asked anyway.
