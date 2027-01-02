# Footnote — Web Research MCP Server

Free web search for Claude, Cursor and other AI assistants, with no API key. It finds pages, reads them, and checks each claim against the text it quotes. A search tool hands the model snippets. Footnote fetches the page itself, and flags a claim whose numbers are not in the source.

**Focus:** LLM agent tooling (MCP), hybrid retrieval (BM25 + embeddings), LLM output verification and evals<br>
**Stack:** Python, Pydantic, Starlette, Playwright

<img src="https://raw.githubusercontent.com/KazKozDev/footnote-mcp/main/assets/promo.gif" alt="An AI claims the Eiffel Tower was built from 1884 to 1889; Footnote reads the Wikipedia page, finds 1887 and marks the claim unsupported" width="820">

Core features need no API keys · 14 read-only tools · Claude, Cursor and any other MCP client over stdio

<!-- mcp-name: io.github.KazKozDev/footnote-mcp -->

---

## Quick start

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). Install the browser used for pages that need JavaScript:

```bash
uvx --from footnote-mcp playwright install chromium
```

### Set up web search in Claude Code, Cursor or another MCP client

Add the server to your client's MCP config, or use [Add to Cursor](https://cursor.com/install-mcp?name=footnote&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyJmb290bm90ZS1tY3AiXX0%3D):

```json
{"mcpServers": {"footnote": {"command": "uvx", "args": ["footnote-mcp"]}}}
```

In Claude Code, run `claude mcp add footnote -- uvx footnote-mcp`.

### Check your first claim

Restart the client and ask:

> Use footnote to check the claim "The Eiffel Tower was built from 1884 to 1889" against this excerpt: "It is named after the engineer Gustave Eiffel, whose company designed and built the tower from 1887 to 1889."

The assistant calls `verify_claim`, which catches the wrong number (trimmed):

```json
{"status": "unsupported", "reason": "numbers missing from source: ['1884']", "needs_review": true}
```

If the client cannot find `uvx`, use the full path printed by `which uvx` (`where uvx` on Windows). Without uv, run `pip install footnote-mcp` on Python 3.11 or newer, then `python -m playwright install chromium`, and set `"command": "footnote-mcp"` with no `args`.

## Tools for web search, page reading and fact-checking

| Tool | What it does |
|---|---|
| `web_search` | Finds pages, and looks in news, Wikipedia and papers when the web has little |
| `news_search` | Finds press reports with their dates |
| `web_search_recent` | Finds pages from the last day, week, month or year |
| `encyclopedia_search` | Looks up people, places and concepts in Wikipedia and Wikidata |
| `papers_search` | Finds scientific papers in Crossref and arXiv |
| `github_search` | Finds repositories, issues, code and commits |
| `web_read` | Reads a page or PDF in 12,000-character blocks. Pass `next_offset` as `offset` to continue |
| `web_extract` | Returns tables, download links and file contents (CSV, Excel, PDF, JSON) as structured data |
| `web_crawl` | Follows the links of a site and reads up to 50 pages |
| `web_archive` | Finds old versions of a page in the Wayback Machine and Common Crawl |
| `web_deep_search` | Searches and reads several pages at once, and returns the passages that answer a question |
| `verify_claim` | Checks a claim against one excerpt |
| `corroborate_claim` | Checks a claim against excerpts from several sources |
| `locate_claim_span` | Finds the matching passage and its character offsets |

Your client also gets three ready-made prompts, usually shown as slash commands: `check_article` takes a link, `check_text` a pasted text, and `research` a question. In Claude Code:

```text
/mcp__footnote__check_article https://example.com/article
```

Parameters are described in [Tools](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/tools.md).

## Configuration

Everything works without configuration. You can add [search providers](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/search-backends.md), [proxies and a hosted scraper](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/fetching.md), or a [model that judges claims](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/tools.md#check-evidence). All variables are listed in [.env.example](https://github.com/KazKozDev/footnote-mcp/blob/main/.env.example).

Footnote can also run as a [hosted HTTP server](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/hosting.md) with an API key and a rate limit per user.

## FAQ

<details>
<summary><b>Is this a free web search MCP server?</b></summary>

Yes. `web_search` asks DuckDuckGo, Exa, Parallel and Wiby at once and merges the answers, with no key or account. When they find little, it also tries Brave, news, Wikipedia and scientific papers. GitHub has its own tool.

</details>

<details>
<summary><b>How does it relate to Brave Search, Tavily and Exa?</b></summary>

They are search services that Footnote uses as [backends](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/search-backends.md). Exa works without a key. Tavily and the Brave API need one and are called only when the free results are thin. Footnote then reads the pages and checks claims against them.

</details>

<details>
<summary><b>Can it scrape pages and extract content?</b></summary>

Yes. `web_read` returns page text (with Chromium fallback), and `web_extract` returns tables and files as structured data. Pages that need JavaScript open in headless Chromium.

</details>

<details>
<summary><b>Where does my data go?</b></summary>

- Search queries go to the search engines. Exa may store them and use them to improve its products; switch it off with `FOOTNOTE_EXA_SEARCH=0`, and Parallel with `FOOTNOTE_PARALLEL_SEARCH=0`.
- Pages are fetched from your IP address. Footnote sends no telemetry of its own.
- Claims and excerpts are checked on your machine unless you choose a model on another server.
- Pages and search results are cached in `~/.footnote-mcp/` and deleted after 30 days.
- Local files are never read. Pages on `localhost` and your private network can be, unless you set `FOOTNOTE_BLOCK_PRIVATE_NETWORK=1`.

</details>

## Limitations

- **The default check does not understand negation or paraphrase.** It marks "Inflation is rising" as supported by "inflation is no longer rising", with no warning. On the [18-case benchmark](https://github.com/KazKozDev/footnote-mcp/blob/main/benchmarks/REPORT.md) it gets all 15 numeric and factual cases right and all 3 wording cases wrong.
- **A supported claim is not a true claim.** Footnote checks that the source says it, not that the source is right.
- **Free search is scraped.** Results vary by IP address, and engines can refuse you for a few minutes.
- **`web_deep_search` leaves the conclusions to your model.** The passages it returns are not verified yet.

Upgrading from 0.2.x? Version 0.3.0 [renamed the tools](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/tools.md#migration) and needs Python 3.11.

## Contributing

New to the project? Start with a [good first issue](https://github.com/KazKozDev/footnote-mcp/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22). Larger tasks that need an owner are marked [help wanted](https://github.com/KazKozDev/footnote-mcp/issues?q=is%3Aissue+is%3Aopen+label%3A%22help+wanted%22). Setup and tests are described in [CONTRIBUTING](https://github.com/KazKozDev/footnote-mcp/blob/main/CONTRIBUTING.md); the test suite needs no network or API keys.

---

<div align="center">
<img src="docs/assets/wordmark.svg" width="438" alt="FOOTNOTE-MCP">
</div>
<br>
<div align="center">

![macOS](https://img.shields.io/badge/macOS-333?style=flat-square&logo=apple&logoColor=fff) ![Linux](https://img.shields.io/badge/Linux-333?style=flat-square&logo=linux&logoColor=fff) ![Windows](https://img.shields.io/badge/Windows-333?style=flat-square&logo=windows&logoColor=fff) [![tests](https://img.shields.io/github/actions/workflow/status/KazKozDev/footnote-mcp/tests.yml?style=flat-square&label=tests)](https://github.com/KazKozDev/footnote-mcp/actions/workflows/tests.yml) [![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-333?style=flat-square)](https://github.com/KazKozDev/footnote-mcp/blob/main/pyproject.toml) [![PyPI](https://img.shields.io/pypi/v/footnote-mcp?style=flat-square&color=333)](https://pypi.org/project/footnote-mcp/) [![MIT license](https://img.shields.io/badge/license-MIT-333?style=flat-square)](https://github.com/KazKozDev/footnote-mcp/blob/main/LICENSE)

[Issues](https://github.com/KazKozDev/footnote-mcp/issues) · [CONTRIBUTING](https://github.com/KazKozDev/footnote-mcp/blob/main/CONTRIBUTING.md) · [SECURITY](https://github.com/KazKozDev/footnote-mcp/blob/main/SECURITY.md) · [LICENSE](https://github.com/KazKozDev/footnote-mcp/blob/main/LICENSE) · [Tools](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/tools.md) · [Benchmarks](https://github.com/KazKozDev/footnote-mcp/blob/main/benchmarks/REPORT.md) · [LinkedIn](https://www.linkedin.com/in/kazkozdev/)

</div>
