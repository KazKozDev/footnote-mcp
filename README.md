# Footnote MCP

**Free web search and deep research for AI agents. No API key required.**

Claude Code, Cursor, Codex and other MCP clients can use Footnote to search multiple engines, read web pages and PDFs, and compare sources. Footnote returns relevant passages with links to the originals.

<!-- mcp-name: io.github.KazKozDev/footnote-mcp -->

## Quick start

**No need to clone this repository.** Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and choose your client below. On first launch, `uvx` downloads Footnote and its dependencies from PyPI and caches them for later use. Footnote requires Python 3.11 or newer.

### Claude Code

Run this in the project where you want to use Footnote.

```bash
claude mcp add footnote -- uvx footnote-mcp
```

### Cursor

**[Add Footnote to Cursor](https://cursor.com/install-mcp?name=footnote&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyJmb290bm90ZS1tY3AiXX0%3D)** and confirm the installation. For manual setup, use the JSON below in `.cursor/mcp.json`.

### Codex

```bash
codex mcp add footnote -- uvx footnote-mcp
```

### Other MCP clients

If your client uses `mcpServers`, add this entry to its configuration.

```json
{
  "mcpServers": {
    "footnote": {
      "command": "uvx",
      "args": ["footnote-mcp"]
    }
  }
}
```

### Try a search

Restart the client and try a research question.

> Use Footnote to find the original “Attention Is All You Need” paper on arXiv. Read the abstract, explain what the Transformer replaces and quote the sentence that supports your answer. Link to the paper.

You should get a short explanation, a passage from the abstract and a link to the original paper.

See [setup and demo](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/setup.md) for pip installation and Chromium support for JavaScript pages.

## How it works

Footnote combines results from multiple search engines and removes duplicate links. For a broader question, `web_deep_search` reads several sources and returns passages for your agent to compare.

Before citing a claim, your agent can use `verify_claim` to check it against an excerpt. The default check runs locally without a model download. See [model options](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/tools.md#check-evidence) for a second opinion.

## Tools for web search and fact-checking

Footnote exposes 14 read-only tools over stdio or authenticated HTTP.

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

Three prompts guide the assistant through a longer task. Use `check_article` for a URL, `check_text` for pasted text or `research` for a question.

## Configuration

Set these variables in the server's environment and restart the client.

| Variable | Default | Effect |
|---|---|---|
| `FOOTNOTE_EXA_SEARCH` | `1` | Set to `0` to stop sending queries to Exa |
| `FOOTNOTE_PARALLEL_SEARCH` | `1` | Set to `0` to disable Parallel |
| `FOOTNOTE_BROWSER_FALLBACK` | `1` | Try Chromium when HTTP cannot read a page |
| `FOOTNOTE_BLOCK_PRIVATE_NETWORK` | `0` locally, `1` hosted | Block requests to private and loopback addresses |
| `FOOTNOTE_CACHE_MAX_AGE_DAYS` | `30` | Remove older cache entries on startup and daily. Set to `0` to keep them |

See the [environment template](https://github.com/KazKozDev/footnote-mcp/blob/main/.env.example) for optional providers, proxies and model settings.

## FAQ

<details>
<summary><b>How does free web search work?</b></summary>

By default, Footnote asks DuckDuckGo, Exa, Parallel and Wiby. If few results match, it can also try Brave, news, Wikipedia and papers. Searches with a time limit require a publication date in range. The Brave and Tavily APIs need keys and can incur charges if configured.

</details>

<details>
<summary><b>Where does my data go?</b></summary>

- Search providers receive your queries. Exa may store them and use them to improve its products.
- Sites see your IP address when you fetch pages directly. Footnote sends no telemetry of its own.
- Claims and excerpts stay on your machine unless you select a remote judge.
- The server caches pages and search results under `~/.footnote-mcp/` by default.
- Page tools accept HTTP and HTTPS URLs. A local server can reach private sites unless you block them.

</details>

## Limitations

On the [18-case benchmark](https://github.com/KazKozDev/footnote-mcp/blob/main/benchmarks/REPORT.md), the default claim check got all 15 numeric and factual cases right. It missed both negations and one paraphrase.

- **Negation can reverse the answer.** The default check accepts “Inflation is rising” against “inflation is no longer rising”. Read the passage even when the tool reports support.
- **Sources can be wrong.** A supported verdict describes agreement with an excerpt. Check independent sources before relying on it.
- **Search engines can refuse requests.** Results vary by IP address. If rate limited, wait before retrying.
- **Deep search returns passages for review.** Check individual claims before citing them.

## Development

From a checkout with an activated virtual environment and a recent pip, run

```bash
python -m pip install --group dev -e .
python -m playwright install chromium
python -m pytest -q
```

The default tests use local fixtures. See [Contributing](https://github.com/KazKozDev/footnote-mcp/blob/main/CONTRIBUTING.md) for setup and [Security](https://github.com/KazKozDev/footnote-mcp/blob/main/SECURITY.md) for private reporting.

---

<div align="center">
<img src="https://raw.githubusercontent.com/KazKozDev/footnote-mcp/main/docs/assets/wordmark.svg" width="438" alt="FOOTNOTE-MCP">
</div>
<br>
<div align="center">

![macOS](https://img.shields.io/badge/macOS-333?style=flat-square&logo=apple&logoColor=fff) ![Linux](https://img.shields.io/badge/Linux-333?style=flat-square&logo=linux&logoColor=fff) ![Windows](https://img.shields.io/badge/Windows-333?style=flat-square&logo=windows&logoColor=fff) [![tests](https://img.shields.io/github/actions/workflow/status/KazKozDev/footnote-mcp/tests.yml?style=flat-square&label=tests&color=333)](https://github.com/KazKozDev/footnote-mcp/actions/workflows/tests.yml) [![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-333?style=flat-square)](https://github.com/KazKozDev/footnote-mcp/blob/main/pyproject.toml) [![MIT license](https://img.shields.io/badge/license-MIT-333?style=flat-square)](https://github.com/KazKozDev/footnote-mcp/blob/main/LICENSE) [![PyPI](https://img.shields.io/pypi/v/footnote-mcp?style=flat-square&color=333)](https://pypi.org/project/footnote-mcp/)

[Tools](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/tools.md) · [Search backends](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/search-backends.md) · [Fetching](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/fetching.md) · [Hosting](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/hosting.md) · [Benchmarks](https://github.com/KazKozDev/footnote-mcp/blob/main/benchmarks/REPORT.md) · [LinkedIn](https://www.linkedin.com/in/kazkozdev/)

</div>
