# Footnote — MCP server for web research with verifiable citations

Search the web, read the pages, extract tables and files, and check every claim against the quoted source from any MCP client.

It runs without API keys, and search snippets are treated as discovery only: a verdict has to be checked against fetched source text.

```bash
pip install "footnote-mcp @ git+https://github.com/KazKozDev/footnote-mcp.git"
```

<video src="https://github.com/user-attachments/assets/47f66267-0210-47a7-8c21-12a889aeebb0" controls muted playsinline width="820">
  <img src="https://raw.githubusercontent.com/KazKozDev/footnote-mcp/main/assets/demo.gif" alt="footnote-mcp searching the web, extracting data, and verifying each claim against its source" width="820">
</video>

No API keys required · 8 read-only tools · Python 3.11+ · MIT licensed

<!-- mcp-name: io.github.KazKozDev/footnote-mcp -->

---

## Quick start

Requires Python 3.11 or newer. No API keys or account are needed.

```bash
pip install "footnote-mcp @ git+https://github.com/KazKozDev/footnote-mcp.git"
python -m playwright install chromium
```

`footnote-mcp` speaks MCP over stdio. Point a client at it — or use [Add to Cursor](https://cursor.com/install-mcp?name=footnote&config=eyJjb21tYW5kIjoiZm9vdG5vdGUtbWNwIn0%3D):

```json
{"mcpServers": {"footnote": {"command": "footnote-mcp"}}}
```

Restart the client and ask:

> Use footnote to check whether this excerpt supports the claim: "Norway's battery-electric share of new passenger cars was 82.4% in 2023". Excerpt: "In 2023, battery-electric vehicles accounted for 82.4% of all new passenger cars registered in Norway".

The assistant calls `verify_claim` and gets:

```json
{"status": "supported", "score": 0.778, "reason": "token overlap heuristic", "backend": "heuristic"}
```

## Eight tools

All eight are read-only and return typed `structuredContent` plus JSON text.

| Tool | What it does |
|---|---|
| `web_search` | Find web results, papers (Crossref/arXiv), Wikipedia/Wikidata, or GitHub repositories, issues, code and commits. |
| `web_read` | Read a page's text with automatic browser fallback. |
| `web_deep_search` | Research a question across several sources and return evidence with coverage gaps. |
| `web_extract` | Extract HTML tables, download links, CSV/TSV/XLS/XLSX/PDF and JSON from a URL. |
| `web_archive` | Find archived captures through Wayback Machine and Common Crawl. |
| `verify_claim` | Check whether one source excerpt supports or contradicts a claim. |
| `corroborate_claim` | Compare supporting and conflicting excerpts across sources. |
| `locate_claim_span` | Find the matching passage and its character offsets. |

## Search the web without an API key

`web_search` queries the zero-key providers — Bing, DuckDuckGo, Brave and Wiby — and merges them with any keyed provider you configured. Results carry the engines that returned them and a relevance score, so two independent indexes agreeing on a page is visible.

```json
{"query": "Model Context Protocol specification", "count": 4, "results": [{"title": "Model Context Protocol Specification", "url": "https://modelcontextprotocol.info/specification/", "engines": ["bing"], "score": 1.0}]}
```

Use `freshness` (`day`, `week`, `month`, `year`), `source` (`web`, `papers`, `crossref`, `arxiv`, `encyclopedia`, `wikipedia`, `wikidata`, `github`) and `semantic: true` for embedding reranking. Keyed providers (SearXNG, Tavily, Brave API, Google) are optional and called only when free results come back thin. Routing details: [Search backends](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/search-backends.md).

## Extract a table or file into structured rows

`web_extract` turns HTML tables into named columns and rows, each set tagged with its source URL and the true total, so a truncated result says `truncated: true` instead of looking complete. The same response lists download links; pass one back to `web_extract` to parse it. JSON endpoints can be passed directly.

```json
{"url": "https://en.wikipedia.org/wiki/Bitcoin", "file_type": "html", "table_count": 1, "download_count": 16, "tables": [{"caption": "Bitcoin", "row_count": 5, "total_row_count": 33, "truncated": true}]}
```

`max_rows`, `max_tables` and `max_links` cap the output. PDF OCR uses the optional system `tesseract` binary.

## Verify that a source supports a claim

`verify_claim` compares a claim with a source excerpt and returns a verdict instead of a paragraph. By default it uses a deterministic, offline heuristic and sets `needs_review` when it is not confident. `corroborate_claim` compares several excerpts and counts distinct supporting hosts; `locate_claim_span` returns the matching sentence with character offsets.

On the 18-case benchmark, the default heuristic scores 100% on the 15 numeric and factual cases and 83% overall (it misses meaning-only negation and paraphrase). Local NLI (`backend="local_nli"`), Ollama (`backend="ollama"`) and an OpenAI-compatible endpoint (`backend="openai"`) are available for semantic cases. Setup, cases and results: [Benchmarks](https://github.com/KazKozDev/footnote-mcp/blob/main/benchmarks/REPORT.md) and [Tools](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/tools.md).

## Research a question across several sources

`web_deep_search` decomposes a question into requirements, searches the unresolved gaps, fetches and extracts pages and linked files, and verifies each quoted fact before admitting it to the evidence ledger. It returns `answer_ready`, unresolved requirements, per-iteration diagnostics and a coverage funnel.

Simple definition questions can be answered without a model via `direct_match`; set `model` or `FOOTNOTE_RESEARCH_MODEL` to enable query planning and strict fact extraction.

## How it works

Snippets are discovery, never evidence. Discovery merges independent indexes; fetching escalates through the cheapest working tier; extraction keeps text, tables and files with provenance; only then does verification run against the fetched source.

```text
query → merged discovery → fetch ladder → extract (text · tables · files) → verify against source → evidence
```

The fetch ladder is HTTP with TLS impersonation (`curl_cffi`) → optional rotating proxy → headless Chromium → Chromium through a proxy → optional hosted scrape API (Firecrawl or ScrapingBee). Per-domain rate limiting, a circuit breaker, a negative cache and provider cooldowns keep repeated requests polite. `web_read` reports the tier used in `fetch_tier` and the attempt trace in `scrape_tiers`.

## Configuration

Every environment variable is optional. Run `footnote-mcp health` to check parser, OCR and cache availability, or `footnote-mcp debug-report run.json` to summarize a saved research run (`-` reads stdin).

| Variable | Default | What it does |
|---|---|---|
| `FOOTNOTE_TOOLS` | all 8 | Comma-separated allowlist of tools to expose (e.g. `web_search,web_read`). Restart the server after changing it. |
| `FOOTNOTE_SEARXNG_URL` | unset | Self-hosted SearXNG joins the free search tier. |
| `TAVILY_API_KEY` | unset | Tavily joins the metered fallback rotation. |
| `BRAVE_API_KEY` | unset | Brave Search API joins the metered fallback rotation. |
| `GOOGLE_API_KEY` + `GOOGLE_CSE_ID` | unset | Google Programmable Search joins the rotation (both are required). |
| `FOOTNOTE_MIN_FREE_RESULTS` | `3` | Strong free results below which one metered provider is called. |
| `FOOTNOTE_PROVIDER_STRATEGY` | `cost_aware` | `merge` calls every configured provider on every query. |
| `GITHUB_TOKEN` | unset | Authenticated rate limits for `web_search` with `source="github"`. |
| `FOOTNOTE_RESEARCH_MODEL` | unset | Ollama model for deep-search planning and fact extraction. |
| `FOOTNOTE_EMBED_BACKEND` / `FOOTNOTE_EMBED_MODEL` | `auto` / `bge-m3` | Reranking runtime (`auto`, `ollama`, `local`) and model for `semantic: true`. |
| `FOOTNOTE_BROWSER_FALLBACK` | `1` | Set to `0` to disable headless Chromium fallback. |
| `FOOTNOTE_PROXIES` | unset | Comma-separated proxy URLs for fetch and browser escalation. |
| `FOOTNOTE_SCRAPE_API` | unset | Hosted scraper fallback: `firecrawl` or `scrapingbee`, with its API key. |
| `FOOTNOTE_SEARCH_CACHE_TTL` | `86400` | Search cache TTL in seconds; `0` disables the cache. |
| `FOOTNOTE_SOURCE_CACHE` | `~/.footnote-mcp/source_cache/` | Directory for cached pages and provider cooldowns. |

Full list and defaults: [.env.example](https://github.com/KazKozDev/footnote-mcp/blob/main/.env.example), [Fetching](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/fetching.md), [Search backends](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/search-backends.md).

## Requirements

- Python 3.11 or newer; CI tests Python 3.11 and 3.12 on macOS, Linux and Windows.
- Chromium via `python -m playwright install chromium` for automatic browser fallback.
- Any MCP client speaking stdio; the JSON snippet above works for Claude Desktop and Cursor.
- Optional: the system `tesseract` binary for OCR in scanned PDFs.
- Optional: `pip install 'footnote-mcp[embed]'` or `[nli]` for in-process bge-m3 reranking or a local NLI judge; `[benchmark]` for benchmark runners.
- No API keys, account or hosted service are required.

## Limitations

- The offline verification heuristic cannot reach purely semantic negation or paraphrase: it scores 100% on the numeric and factual benchmark subset and 83% overall; such cases return `needs_review` unless you choose a stronger backend.
- Zero-key search providers are scraped, so results vary by IP and can hit rate limits. Refused searches retry through a proxy and, for Bing and Brave, headless Chromium; DuckDuckGo answers Chromium with an empty error stub, so it stays on cooldown or nothing.
- Semantic reranking is best-effort: with no embedding runtime reachable, the original ranking is returned unchanged.
- The search benchmark runner has no hard per-task timeout on Windows (it uses `signal.setitimer`); the MCP server itself is unaffected.
- The hosted HTTP server holds per-user rate limits in memory and resets them on restart.

<details>
<summary>Docker, hosted HTTP server, from source, development, migration</summary>

### Docker

The image bundles Chromium and Tesseract.

```bash
docker run -i --rm ghcr.io/kazkozdev/footnote-mcp:latest
```

```json
{"mcpServers": {"footnote": {"command": "docker",
  "args": ["run", "-i", "--rm", "ghcr.io/kazkozdev/footnote-mcp:latest"]}}}
```

### Hosted HTTP server

The repository includes an authenticated Streamable HTTP server (`footnote_mcp.transport.http`) and a Render blueprint (`render.yaml`). It requires `FOOTNOTE_MCP_API_KEY` and `FOOTNOTE_MCP_PUBLIC_URL`; client requests send `Authorization: Bearer <key>`. Per-user keys and RPM limits are managed with `FOOTNOTE_MCP_API_KEYS`. Setup and access management: [Hosting](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/hosting.md).

### From source and tests

```bash
git clone https://github.com/KazKozDev/footnote-mcp.git
cd footnote-mcp
python3 -m venv .venv && source .venv/bin/activate
pip install --group dev -e .
python -m playwright install chromium
python -m pytest -q                              # offline; no network or keys
RUN_LIVE_WEB_TESTS=1 python -m pytest -m live    # opt-in live search
python -m ruff check src tests benchmarks
python -m pyright
```

### OCR and local NLI

`pytesseract` needs the system binary (`brew install tesseract` on macOS, or the package from your Linux distribution). `verify_claim` with `backend="local_nli"` needs `pip install 'footnote-mcp[nli]'` and `FOOTNOTE_NLI_MODEL`.

### Upgrading from 0.2.x

Python 3.11+ and MCP Python SDK 2.x are required. Update saved prompts and `FOOTNOTE_TOOLS` lists: the old tool names are no longer registered. The old-to-new mapping is in [Tools](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/tools.md#migration).

</details>

---

<div align="center">

![Claude Desktop](https://img.shields.io/badge/Claude_Desktop-333?style=flat-square&logo=anthropic&logoColor=fff) ![Cursor](https://img.shields.io/badge/Cursor-333?style=flat-square&logo=cursor&logoColor=fff)

[![tests](https://img.shields.io/github/actions/workflow/status/KazKozDev/footnote-mcp/tests.yml?style=flat-square&label=tests)](https://github.com/KazKozDev/footnote-mcp/actions/workflows/tests.yml) [![Python](https://img.shields.io/badge/python-3.11%2B-333?style=flat-square)](https://github.com/KazKozDev/footnote-mcp/blob/main/pyproject.toml) [![License](https://img.shields.io/badge/license-MIT-333?style=flat-square)](https://github.com/KazKozDev/footnote-mcp/blob/main/LICENSE) [![PyPI](https://img.shields.io/pypi/v/footnote-mcp?style=flat-square)](https://pypi.org/project/footnote-mcp/)

[Issues](https://github.com/KazKozDev/footnote-mcp/issues) · [CONTRIBUTING](https://github.com/KazKozDev/footnote-mcp/blob/main/CONTRIBUTING.md) · [SECURITY](https://github.com/KazKozDev/footnote-mcp/blob/main/SECURITY.md) · [LICENSE](https://github.com/KazKozDev/footnote-mcp/blob/main/LICENSE) · [Tools](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/tools.md) · [Search backends](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/search-backends.md) · [Benchmarks](https://github.com/KazKozDev/footnote-mcp/blob/main/benchmarks/REPORT.md) · [LinkedIn](https://www.linkedin.com/in/kazkozdev/)

</div>
