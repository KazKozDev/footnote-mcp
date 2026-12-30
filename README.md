# Footnote — MCP server for web research with verifiable citations

Let your AI assistant search the web, read the sources, and check each claim against the text it quotes.

A search tool hands the model snippets. Footnote fetches the page itself, and flags a claim whose numbers are not in the source.

```json
{"mcpServers": {"footnote": {"command": "uvx", "args": ["footnote-mcp"]}}}
```

<video src="https://github.com/user-attachments/assets/47f66267-0210-47a7-8c21-12a889aeebb0" controls muted playsinline width="820">
  <img src="https://raw.githubusercontent.com/KazKozDev/footnote-mcp/main/assets/demo.gif" alt="Footnote searching the web, extracting data and checking each claim against its source" width="820">
</video>

Core features need no API keys · 8 read-only tools · Works with any MCP client over stdio

<!-- mcp-name: io.github.KazKozDev/footnote-mcp -->

---

## Quick start

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). No account or API key.

Install the browser used for pages that need JavaScript:

```bash
uvx --from footnote-mcp playwright install chromium
```

Add the server to your client's MCP config, or use [Add to Cursor](https://cursor.com/install-mcp?name=footnote&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyJmb290bm90ZS1tY3AiXX0%3D):

```json
{"mcpServers": {"footnote": {"command": "uvx", "args": ["footnote-mcp"]}}}
```

In Claude Code, run `claude mcp add footnote -- uvx footnote-mcp`.

Restart the client and ask:

> Use footnote to check the claim "Norway's battery-electric share of new passenger cars was 82.4% in 2023" against this excerpt: "In 2023, battery-electric vehicles accounted for 79.3% of all new passenger cars registered in Norway".

The assistant calls `verify_claim`, which catches the wrong number (trimmed):

```json
{"status": "unsupported", "reason": "numbers missing from source: ['82.4']", "needs_review": true}
```

If the client cannot find `uvx`, use the full path printed by `which uvx` (`where uvx` on Windows).

Without uv, use Python 3.11 or newer and pip, then set `"command": "footnote-mcp"` with no `args`:

```bash
pip install footnote-mcp
python -m playwright install chromium
```

## Check a claim against its source

`verify_claim` compares one claim with one excerpt. `corroborate_claim` does it for several sources and counts the independent sites that agree. `locate_claim_span` finds the sentence to quote and its position in the text:

```json
{"start": 45, "end": 121, "text": "Bitcoin was invented in 2008 when an unknown person published a white paper.", "score": 1.0}
```

The default check runs offline and compares words and numbers, not meaning. For claims that turn on wording, pass `backend` as `ollama`, `local_nli` or `openai` to use a model as the judge. See [Limitations](#limitations) for what the default check misses.

## Search the web without an API key

`web_search` asks Bing, DuckDuckGo, Brave and Wiby at once and merges the answers. Each result names the engines that found it:

```json
{"title": "Model Context Protocol Specification", "url": "https://modelcontextprotocol.info/specification/", "engines": ["bing"], "score": 1.0}
```

Set `source` to search elsewhere: `papers` (Crossref and arXiv), `encyclopedia` (Wikipedia and Wikidata) or `github`. Set `freshness` to `day`, `week`, `month` or `year` for recent pages. With Ollama running, `semantic: true` reorders results by meaning. Paid search APIs are optional and are called only when the free results are thin.

## Extract tables from a web page, PDF or spreadsheet

`web_extract` takes a URL and returns named columns and rows. It reads HTML, CSV, TSV, XLS, XLSX, PDF and JSON. From a Wikipedia population table with `max_rows` set to 3 (trimmed):

```json
{"columns": ["Country or territory", "Population ( 1 July 2022 )", "Population ( 1 July 2023 )", "Change (%)"],
 "row_count": 3, "total_row_count": 238, "truncated": true}
```

A shortened table says so and gives the full row count, so the model does not take three rows for the whole list.

## Fact-check an article with one command

Footnote adds ready-made requests to your client, usually shown as slash commands:

| Prompt | You give it | You get |
|---|---|---|
| `check_article` | A link | Each claim with a verdict, a quote and a source |
| `check_text` | A pasted text | The same for the text |
| `research` | A question | An answer with a quote and a link for every fact |

In Claude Code, type `/mcp__footnote__check_article https://example.com/article`. Put a question or text of several words in quotes: `/mcp__footnote__research "When was the Python Software Foundation founded?"`.

Pages you have already read are offered as resources, so you can attach one to a conversation without fetching it again.

## All eight tools

None of them changes anything on the sites it visits.

| Tool | What it does |
|---|---|
| `web_search` | Finds pages, papers, encyclopedia entries and GitHub content |
| `web_read` | Returns the text of a page, using Chromium when plain HTTP is not enough |
| `web_extract` | Returns tables, download links and file contents as structured data |
| `web_archive` | Finds old versions of a page in the Wayback Machine and Common Crawl |
| `web_deep_search` | Searches and reads several pages at once, and returns the passages that answer a question |
| `verify_claim` | Checks a claim against one excerpt |
| `corroborate_claim` | Checks a claim against excerpts from several sources |
| `locate_claim_span` | Finds the matching passage and its character offsets |

Parameters are described in [Tools](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/tools.md).

## How it works

```text
question → search several engines → fetch the page → extract text, tables, files → check the claim → quote
```

Search snippets are only used to find pages. If a site refuses plain HTTP or needs JavaScript, Footnote retries in headless Chromium, and through a proxy or a hosted scraper if you configured one. Requests are rate-limited per domain, and a site that refuses is left alone for a while. More in [Fetching](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/fetching.md) and [Search backends](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/search-backends.md).

## Where your data goes

- Search queries go to the search engines, and pages are fetched from your IP address. Tool results go to your MCP client and its model.
- Footnote sends no telemetry of its own. Pages and search results are cached in `~/.footnote-mcp/`; delete the folder to clear them.
- Claims and excerpts stay on your machine with the default check. With `ollama` or `openai` they go to the server you configured.
- Only `http` and `https` addresses are fetched, never local files. Pages on `localhost` and your private network can be read unless you set `FOOTNOTE_BLOCK_PRIVATE_NETWORK=1`.

## Configuration

Every variable is optional. These are the common ones; the rest are in [.env.example](https://github.com/KazKozDev/footnote-mcp/blob/main/.env.example).

| Variable | Default | Required | What it does |
|---|---|---|---|
| `FOOTNOTE_TOOLS` | all 8 | no | Comma-separated list of tools to expose |
| `FOOTNOTE_SEARXNG_URL` | unset | no | Adds your SearXNG instance to the free search |
| `FOOTNOTE_EXA_SEARCH` | `0` | no | `1` asks Exa when free results are thin. No key or account; queries go to Exa under [its terms](https://exa.ai/terms) |
| `TAVILY_API_KEY`, `BRAVE_API_KEY` | unset | no | Paid search, used when free results are thin |
| `GOOGLE_API_KEY` + `GOOGLE_CSE_ID` | unset | no | The same for Google; both are needed |
| `OLLAMA_API_KEY` | unset | no | The same through Ollama's hosted search; needs an ollama.com account, not a local Ollama |
| `GITHUB_TOKEN` | unset | no | Higher GitHub search limits |
| `FOOTNOTE_RESEARCH_MODEL` | unset | no | Ollama model that lets `web_deep_search` plan further rounds and extract facts itself |
| `FOOTNOTE_ENTAILMENT_MODEL` | `qwen2.5:7b` for Ollama | no | Model that judges claims |
| `FOOTNOTE_BROWSER_FALLBACK` | `1` | no | `0` turns Chromium off |
| `FOOTNOTE_PROXIES` | unset | no | Comma-separated proxies for sites that refuse you |
| `FOOTNOTE_BLOCK_PRIVATE_NETWORK` | `0` | no | `1` refuses private and local addresses |

`footnote-mcp health` reports missing parsers, OCR and cache problems.

## Requirements

- Python 3.11 or newer. CI runs 3.11 and 3.12 on macOS, Linux and Windows.
- Chromium, installed through Playwright, for pages that need a browser.
- Optional: `tesseract` for scanned PDFs, and Ollama for a local judge, research planning or semantic reranking.

## Limitations

- **The default check does not understand negation or paraphrase.** It marks "Inflation is rising" as supported by "inflation is no longer rising", with no warning. On the [18-case benchmark](https://github.com/KazKozDev/footnote-mcp/blob/main/benchmarks/REPORT.md) it gets all 15 numeric and factual cases right and all 3 wording cases wrong.
- **A supported claim is not a true claim.** Footnote checks that the source says it, not that the source is right.
- **Free search is scraped.** Results vary by IP address, and engines can refuse you for a few minutes. With `freshness` set, only DuckDuckGo is asked among the free engines.
- **`web_deep_search` leaves the conclusions to your model.** It returns source passages that are not verified yet, with `answer_ready: false`. Without an Ollama model, only simple definition questions in English or Russian are proven automatically.
- **`web_read` returns at most 12,000 characters.** `text_length` gives the full size.

<details>
<summary>Hosted server, development, model extras, upgrading</summary>

### Hosted server

Footnote can also run over HTTP with an API key and a rate limit per user. It refuses private network addresses by default. Setup is in [Hosting](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/hosting.md).

### Development

```bash
git clone https://github.com/KazKozDev/footnote-mcp.git
cd footnote-mcp
python3 -m venv .venv && source .venv/bin/activate
pip install --upgrade pip
pip install --group dev -e .
python -m playwright install chromium
python -m pytest -q
```

The tests need no network or keys.

### Model extras

`pip install 'footnote-mcp[embed]'` runs the semantic reranking model in-process, without Ollama. `pip install 'footnote-mcp[nli]'` adds the `local_nli` judge, which also needs `FOOTNOTE_NLI_MODEL`.

### Upgrading from 0.2.x

Version 0.3.0 has new tool names and needs Python 3.11. The old-to-new table is in [Tools](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/tools.md#migration).

</details>

---

<div align="center">

![macOS](https://img.shields.io/badge/macOS-333?style=flat-square&logo=apple&logoColor=fff) ![Linux](https://img.shields.io/badge/Linux-333?style=flat-square&logo=linux&logoColor=fff) ![Windows](https://img.shields.io/badge/Windows-333?style=flat-square&logo=windows&logoColor=fff) [![tests](https://img.shields.io/github/actions/workflow/status/KazKozDev/footnote-mcp/tests.yml?style=flat-square&label=tests)](https://github.com/KazKozDev/footnote-mcp/actions/workflows/tests.yml) [![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-333?style=flat-square)](https://github.com/KazKozDev/footnote-mcp/blob/main/pyproject.toml) [![PyPI](https://img.shields.io/pypi/v/footnote-mcp?style=flat-square&color=333)](https://pypi.org/project/footnote-mcp/) [![MIT license](https://img.shields.io/badge/license-MIT-333?style=flat-square)](https://github.com/KazKozDev/footnote-mcp/blob/main/LICENSE)

[Issues](https://github.com/KazKozDev/footnote-mcp/issues) · [CONTRIBUTING](https://github.com/KazKozDev/footnote-mcp/blob/main/CONTRIBUTING.md) · [SECURITY](https://github.com/KazKozDev/footnote-mcp/blob/main/SECURITY.md) · [LICENSE](https://github.com/KazKozDev/footnote-mcp/blob/main/LICENSE) · [Tools](https://github.com/KazKozDev/footnote-mcp/blob/main/docs/tools.md) · [Benchmarks](https://github.com/KazKozDev/footnote-mcp/blob/main/benchmarks/REPORT.md) · [LinkedIn](https://www.linkedin.com/in/kazkozdev/)

</div>
