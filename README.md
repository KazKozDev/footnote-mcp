# Footnote — web research with verifiable citations

Search the web. Extract evidence. Verify every claim.

Footnote gives an MCP client eight tools for finding sources, extracting text and data,
and checking claims against the original wording. Citations include character offsets
so readers can inspect the exact passage.

[Add to Cursor](https://cursor.com/install-mcp?name=footnote&config=eyJjb21tYW5kIjoiZm9vdG5vdGUtbWNwIn0%3D) · [Claude Desktop setup](#quick-start)

<video src="https://github.com/user-attachments/assets/47f66267-0210-47a7-8c21-12a889aeebb0" controls muted playsinline width="820">
  <img src="https://raw.githubusercontent.com/KazKozDev/footnote-mcp/main/assets/demo.gif" alt="footnote-mcp searching the web, extracting data, and verifying each claim against its source" width="820">
</video>

Runs without API keys · 8 tools · MIT licensed



<!-- mcp-name: io.github.KazKozDev/footnote-mcp -->

## Quick start

```bash
pip install footnote-mcp
python -m playwright install chromium   # browser tier for JS-heavy and blocked pages
```

`footnote-mcp` speaks MCP over stdio. Point a client at it — Claude Desktop's
`claude_desktop_config.json`, or Cursor's `~/.cursor/mcp.json`:

```json
{"mcpServers": {"footnote": {"command": "footnote-mcp"}}}
```

Restart the client and ask it to search for a claim, read the source and verify the claim.
No API keys are needed.

## Upgrading to 0.3.0

Use Python 3.11 or later. This release uses the official MCP Python SDK 2.x.
The eight tools provide typed results in `structuredContent` and JSON text for older
clients. Check `isError` before consuming results. An unsupported claim is a valid
verdict. A failed tool call is an error.

## Eight tools

| Tool | When to use it |
|---|---|
| `web_search` | Find recent web results, papers, Wikipedia articles, Wikidata entities or GitHub projects. |
| `web_read` | Read a page with automatic browser fallback. |
| `web_deep_search` | Research a question across multiple sources and review evidence gaps. |
| `web_extract` | Extract tables, download links, JSON, spreadsheets or PDF text from a URL. |
| `web_archive` | Recover historical captures through Wayback or Common Crawl. |
| `verify_claim` | Check a claim against one source excerpt. |
| `corroborate_claim` | Compare supporting and conflicting excerpts across sources. |
| `locate_claim_span` | Find the matching passage and its character offsets. |

[Tool parameters and migration guide](docs/tools.md)

## Search the web without configuring an API key

Ask the assistant to look something up and `web_search` queries the zero-key providers — Bing,
DuckDuckGo, Brave, Wiby — alongside any keyed provider you configured, then deduplicates and
merges them into one ranking.

Every result carries the engines that returned it, so a page two independent indexes agree on
is distinguishable from one only a single engine found, and a relevance score. Snippets count
as discovery only: nothing at this stage is evidence yet, which is what the next two sections
are for.

Provider routing, keys, and semantic reranking: [docs/search-backends.md](docs/search-backends.md).

## Extract tables and files from a page into structured rows

`web_extract` turns a page's HTML tables into named columns and rows, each set tagged
with the URL it came from and with the true total, so a truncated answer says so instead of
looking complete. Point it at a Wikipedia revenue table and you get `Rank`, `Name`,
`Industry`, `Revenue`, `Employees` as fields you can sort and compare, not a wall of text to
re-read.

The same response includes download links. Pass one of those URLs to `web_extract`
to parse CSV, TSV, XLS, XLSX, PDF or JSON. For a JSON API, pass its endpoint directly.

## Verify that a source actually supports a claim

The part a plain search tool does not do. `verify_claim` compares a claim to the source
text and returns a verdict; `corroborate_claim` triangulates across excerpts, and
`locate_claim_span` returns the supporting sentence with character offsets.

Given the claim *"Norway's battery-electric share of new passenger cars was 82.4% in 2023"*
and a source reading *"In 2023, battery-electric vehicles accounted for 82.4% of all new
passenger cars registered in Norway"*, the verdict comes back as a value your agent can act
on rather than a paragraph it has to interpret:

```json
{"status": "supported", "score": 0.778, "reason": "token overlap heuristic", "backend": "heuristic"}
```

The default backend is deterministic and offline, and it never quietly hands the decision to
another model: where it is not confident it returns `needs_review` with the spans it matched,
for you — or the assistant that called it, which already has both texts — to read. A local
LLM judge (`backend="ollama"`) and a local NLI model (`backend="local_nli"`) are there when you
want them. Measured accuracy of the deterministic path, which is the default:
[benchmarks/REPORT.md](benchmarks/REPORT.md).

## How it works

Search snippets are discovery, never evidence. Discovery merges several independent indexes;
fetching escalates through a ladder — plain HTTP, optional proxy, headless Chromium, optional
hosted scrape API — and stops at the cheapest tier returning real content. Extraction pulls
text, tables, and linked files, each cached with its source URL. Only then does verification
run, checking the claim against the fetched text before it counts. `web_deep_search` wraps the
whole loop: it decomposes requirements, re-searches unresolved gaps, and returns an evidence
ledger with a funnel showing where candidates were lost.

```
query → merged discovery → fetch ladder → extract (text · tables · files) → verify vs source → evidence
```

## Requirements

- Python 3.11 or newer, on macOS, Linux or Windows — CI runs all six combinations
- Chromium via `python -m playwright install chromium`, for automatic browser fallback
- Any MCP client speaking stdio; config is documented for Claude Desktop and Cursor
- Optional, for `semantic: true`: an Ollama daemon, or `pip install 'footnote-mcp[embed]'` to run the same bge-m3 weights in-process — the only option where no daemon exists, such as Docker
- Optional: the system `tesseract` binary for OCR in scanned PDFs
- No API keys, no account, no hosted service

## Limitations

- The offline entailment heuristic scores 100% on numeric and factual claims but 83% overall on the labelled set; purely semantic negation and paraphrase need `backend="ollama"`.
- The benchmark runner has no hard per-task timeout on Windows: it is built on `signal.setitimer`, which Windows lacks, so a hung task there runs unguarded. The server itself is unaffected.
- Zero-key providers are scraped, so results vary by IP. A refused search retries through a proxy and, for Bing and Brave, headless Chromium; DuckDuckGo answers Chromium with an error stub, so there it is cooldown or nothing.
- Semantic reranking is best-effort: with no embedding runtime reachable, the original ranking is returned unchanged.
- The hosted HTTP server holds per-user rate limits in memory; they reset on restart.

## Configuration

Run `footnote-mcp health` to check parser, OCR and cache availability.
Use `footnote-mcp debug-report run.json` to summarize a saved research run.

### Environment variables

Every variable is optional. The free tier (Bing, DuckDuckGo, Brave, Wiby) answers first; metered providers are called only when free results fall below `FOOTNOTE_MIN_FREE_RESULTS`. Paid search is the fallback, not the default: without keys, most queries are unaffected, and only narrow or obscure searches stay thin rather than being topped up.

| Variable | Effect when set | Effect when unset |
|---|---|---|
| `FOOTNOTE_SEARXNG_URL` | Self-hosted SearXNG joins the free tier, unmetered | Free tier is Bing, DuckDuckGo, Brave, Wiby |
| `TAVILY_API_KEY` | Tavily joins the metered rotation | Skipped; never called |
| `BRAVE_API_KEY` | Brave Search API joins the rotation, alongside scraped Brave | Only the scraped, keyless Brave is used |
| `GOOGLE_API_KEY` **and** `GOOGLE_CSE_ID` | Google Programmable Search joins the rotation | Skipped; never called |
| `FOOTNOTE_MIN_FREE_RESULTS` | Free results threshold to trigger metered fallback | `3` |
| `FOOTNOTE_PROVIDER_STRATEGY` | `merge` calls all providers; `cost_aware` calls metered only if needed | `cost_aware` |
| `GITHUB_TOKEN` | `web_search` with `source="github"` runs at authenticated rate limits | Unauthenticated rate limits |
| `FOOTNOTE_RESEARCH_MODEL` | Ollama model for query planning and fact extraction in `web_deep_search` | Runs without planner |
| `FOOTNOTE_EMBED_MODEL` | Embedding model for `semantic: true` reranking | `bge-m3` |
| `FOOTNOTE_EMBED_BACKEND` | `ollama` needs the daemon; `local` loads the same weights in-process (`pip install 'footnote-mcp[embed]'`) | `auto`: daemon if running, else in-process, else ranking is unchanged |
| `FOOTNOTE_BROWSER_FALLBACK` | `0` disables Chromium browser fallback | Enabled |
| `FOOTNOTE_TOOLS` | Comma-separated tools to expose (e.g. `web_search,web_read`) | All eight tools |
| `FOOTNOTE_SEARCH_CACHE_TTL` | Search cache TTL in seconds (`0` disables) | `86400` |
| `FOOTNOTE_PROXIES` | Comma-separated proxy URLs for requests | Direct connections |
| `FOOTNOTE_SCRAPE_API` | Hosted scraper fallback (`firecrawl` or `scrapingbee`) with key | Browser tier is last fallback |
| `FOOTNOTE_SOURCE_CACHE` | Directory for raw cached pages | `~/.footnote-mcp/source_cache/` |

Full list and defaults: [.env.example](.env.example), [docs/fetching.md](docs/fetching.md), [docs/search-backends.md](docs/search-backends.md).

<details>
<summary>Docker, uvx, from source, OCR, tests</summary>

### Docker

```bash
docker run -i --rm ghcr.io/kazkozdev/footnote-mcp:latest   # bundles Chromium and Tesseract
```

```json
{"mcpServers": {"footnote": {"command": "docker",
  "args": ["run", "-i", "--rm", "ghcr.io/kazkozdev/footnote-mcp:latest"]}}}
```

### uvx / pipx / from source

```bash
uvx footnote-mcp
pipx install footnote-mcp
python3 -m venv .venv && source .venv/bin/activate && pip install -e .
```

None of these fetch the browser. Run `python -m playwright install chromium` once as well, or
automatic browser fallback is unavailable.

### OCR and local NLI

`pytesseract` needs the system binary (`brew install tesseract`). `verify_claim` with
`backend="local_nli"` needs `pip install 'footnote-mcp[nli]'` and `FOOTNOTE_NLI_MODEL`.

### Tests

```bash
python -m pytest -q                              # offline; no network or keys
RUN_LIVE_WEB_TESTS=1 python -m pytest -m live    # opt-in live search
```

</details>

<br><br>

<div align="center">

![Claude Desktop](https://img.shields.io/badge/Claude_Desktop-333?style=flat-square&logo=anthropic&logoColor=fff) ![Cursor](https://img.shields.io/badge/Cursor-333?style=flat-square&logo=cursor&logoColor=fff)

[![tests](https://img.shields.io/github/actions/workflow/status/KazKozDev/footnote-mcp/tests.yml?style=flat-square&label=tests)](https://github.com/KazKozDev/footnote-mcp/actions/workflows/tests.yml) [![PyPI](https://img.shields.io/pypi/v/footnote-mcp?style=flat-square)](https://pypi.org/project/footnote-mcp/) [![Python](https://img.shields.io/badge/python-3.11%2B-333?style=flat-square)](pyproject.toml) [![License](https://img.shields.io/badge/license-MIT-333?style=flat-square)](LICENSE)

[Issues](https://github.com/KazKozDev/footnote-mcp/issues) · [LICENSE](LICENSE) · [Tools](docs/tools.md) · [Hosting](docs/hosting.md) · [Benchmarks](benchmarks/REPORT.md) · [LinkedIn](https://www.linkedin.com/in/kazkozdev)

</div>

