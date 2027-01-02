# Footnote MCP

**Free web search and deep research for AI agents. No API key required.**

> **How many attention heads did the original Transformer use?**<br>
> **Eight.** “In this work we employ h = 8 parallel attention layers, or heads.”<br>
> [Attention Is All You Need · PDF](https://arxiv.org/pdf/1706.03762)

<!-- mcp-name: io.github.KazKozDev/footnote-mcp -->

## Quick start

Use [uv](https://docs.astral.sh/uv/getting-started/installation/) and Python 3.11+. No cloning needed. `uvx` downloads Footnote from PyPI on first use.

**Claude Code** (from your project directory)
```bash
claude mcp add footnote -- uvx footnote-mcp
```

**Codex**
```bash
codex mcp add footnote -- uvx footnote-mcp
```

**[Add to Cursor](https://cursor.com/install-mcp?name=footnote&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyJmb290bm90ZS1tY3AiXX0%3D)** and confirm the installation.

<details><summary>JSON for other MCP clients and manual Cursor setup</summary>

Add this entry to your client's MCP configuration (`.cursor/mcp.json` for Cursor).

```json
{"mcpServers":{"footnote":{"command":"uvx","args":["footnote-mcp"]}}}
```
</details>

Restart your client and ask your agent to use Footnote for the question above. You should get the answer and a link to the paper.

## How it works

Search multiple engines → read web pages and PDFs → compare passages → check claims against sources.

<details><summary>All 14 read-only tools</summary>

| Tool | What it does |
|---|---|
| `web_search` | Searches the web and adds news, Wikipedia and papers when results are sparse |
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
</details>

<details><summary>Configuration and privacy</summary>

Search providers receive your queries. Claim checks run locally by default. See [setup and privacy](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/setup.md) for provider controls, private network access, caching and Chromium.
</details>

## Limitations

- Search engines can rate-limit requests. Wait before retrying.
- Deep search returns source passages. Check the original before citing a claim.
- The default check passed 15 of [18 cases](https://github.com/KazKozDev/footnote-mcp/blob/main/benchmarks/REPORT.md), missing both negations and a paraphrase.

<details><summary>Development and tests</summary>

Follow [Contributing](https://github.com/KazKozDev/footnote-mcp/blob/main/CONTRIBUTING.md) to install development dependencies and Chromium. Run `python -m pytest -q` for offline tests. Report vulnerabilities [privately](https://github.com/KazKozDev/footnote-mcp/blob/main/SECURITY.md).
</details>

---

<div align="center">
<img src="https://raw.githubusercontent.com/KazKozDev/footnote-mcp/main/docs/assets/wordmark.svg" width="438" alt="FOOTNOTE-MCP">
</div>
<br>
<div align="center">

![macOS](https://img.shields.io/badge/macOS-333?style=flat-square&logo=apple&logoColor=fff) ![Linux](https://img.shields.io/badge/Linux-333?style=flat-square&logo=linux&logoColor=fff) ![Windows](https://img.shields.io/badge/Windows-333?style=flat-square&logo=windows&logoColor=fff) [![tests](https://img.shields.io/github/actions/workflow/status/KazKozDev/footnote-mcp/tests.yml?style=flat-square&label=tests&color=333)](https://github.com/KazKozDev/footnote-mcp/actions/workflows/tests.yml) [![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-333?style=flat-square)](https://github.com/KazKozDev/footnote-mcp/blob/main/pyproject.toml) [![MIT license](https://img.shields.io/badge/license-MIT-333?style=flat-square)](https://github.com/KazKozDev/footnote-mcp/blob/main/LICENSE) [![PyPI](https://img.shields.io/pypi/v/footnote-mcp?style=flat-square&color=333)](https://pypi.org/project/footnote-mcp/)

[Tools](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/tools.md) · [Search backends](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/search-backends.md) · [Fetching](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/fetching.md) · [Hosting](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/hosting.md) · [Benchmarks](https://github.com/KazKozDev/footnote-mcp/blob/main/benchmarks/REPORT.md) · [LinkedIn](https://www.linkedin.com/in/kazkozdev/)

</div>
