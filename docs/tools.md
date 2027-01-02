# Footnote tool reference

The stdio and HTTP servers expose the same 14 tools. Set `FOOTNOTE_TOOLS` to a
comma-separated subset to restrict both listing and calls. Restart the server after changes.

## Results

Each tool advertises an `outputSchema` and returns `structuredContent` plus a JSON
text representation. Additional fields vary by source and file format. The SDK
sets `isError` for invalid arguments and failed calls. An empty search, a contradiction,
or an inconclusive verdict can still be a successful call. Inspect `needs_review`
when using verification tools. `FOOTNOTE_TOOLS` is evaluated at server creation.

## Find sources

- **web_search** requires `query`. It accepts `freshness` (`day`, `week`, `month` or `year`),
  `provider` and `semantic`. Use `num` to limit results and `lang` to select a language. When the
  web has little, it also looks in news, Wikipedia and papers. Results include source
  classifications. A time filter excludes results without a usable publication date. Search snippets are for discovery. Read the source before verifying a claim.
- **news_search**, **web_search_recent**, **encyclopedia_search**, **papers_search** and
  **github_search** each search one kind of source; see the table below. When Wikipedia, the paper
  indexes or GitHub have little on the query, web results are added, and `provider_status` shows it.
  If that is still not enough, `next_step` suggests what to try.
- **web_deep_search** requires `query`. Use `sources` to choose among `web`, `news`, `papers`,
  `encyclopedia`, `github` and `archive`, or omit it for automatic routing.
  Pass up to six `queries`, one for each part of the question, to control what is searched.
  `passages` holds the best source text for each query, not verified yet: read it, check the
  facts you use with **verify_claim**, and call the tool again for what is missing. `context`
  holds only facts that were proven automatically. `max_fetch` limits the pages read;
  `max_iterations` limits the rounds: later ones
  run only while the answer is thin and look in more sources.
- **web_archive** takes a `url` or host pattern. Choose `source="wayback"` or
  `"common_crawl"`, or omit it for both. Use `timestamp` (YYYYMMDD or YYYYMMDDhhmmss)
  to target a Wayback capture. Set `fetch_text=true` to retrieve archived text.

- **web_crawl** takes a `url`, follows the links found and returns the first 2,000 characters of
  every page. `max_pages` is 10 by default and 50 at most. Set `same_domain=false` to leave the site.
  It stops at the first refusal, such as HTTP 429.

| Tool | Options |
|---|---|
| `news_search` | `freshness`, a week by default. |
| `web_search_recent` | `freshness`, a month by default. |
| `encyclopedia_search` | `source`: `wikipedia`, `wikidata` or both. Accepts a read-only `sparql` query for Wikidata. |
| `papers_search` | `source`: `crossref`, `arxiv` or both. Exact title matches come first among the returned candidates. |
| `github_search` | `kind`: `repositories` (default), `issues`, `code` or `commits`. |

## Read and extract

**web_read** takes a `url` and returns extracted text, title, publication date when
available, source classification and fetch diagnostics. Chromium fallback is automatic
when installed and enabled. Use `use_cache=false` to request fresh content. Each response contains
up to 12,000 characters. Pass `next_offset` as `offset` to continue. `text_length` gives the full size.

For example, if the response contains `"next_offset": 12000`, call `web_read` again
with the same URL and `"offset": 12000`. Continue until `next_offset` is absent.
Offsets count characters in the extracted text, not PDF pages. If the source changes,
start again at offset zero. When all attempts end in a CAPTCHA, the tool reports an error
and does not save the challenge as page content.

**web_extract** takes a `url`. By default it detects the response format using headers,
content and the URL. To override detection set `format` to `html`, `csv`, `tsv`, `xls`,
`xlsx`, `pdf` or `json`. HTML returns both `tables` and `downloads`. Pass a download URL
back to the same tool to parse it. Use `max_rows` (200 by default), `max_tables` (8 HTML
tables), `max_links` (50 HTML links), `lang` for PDF OCR and `use_cache` for cache reads.

## Check evidence

- **verify_claim** compares `claim` with `source_excerpt`. The default `auto` backend
  works offline and can return `needs_review`. Other options are `heuristic`, `ollama`,
  `local_nli` and `openai`. `FOOTNOTE_ENTAILMENT_MODEL` picks the model for `ollama`
  (`qwen2.5:7b` by default) and `openai`; the latter calls the OpenAI-compatible server at
  `FOOTNOTE_OPENAI_BASE_URL` with an optional `FOOTNOTE_OPENAI_API_KEY`.
  `local_nli` needs `pip install 'footnote-mcp[nli]'`. It uses
  `MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli` unless `FOOTNOTE_NLI_MODEL` names another model.
- **corroborate_claim** takes a `claim` and an array of `excerpts` with `source_url`
  and `text`. It reports each verdict and counts distinct supporting hosts.
- **locate_claim_span** takes `claim` and `source_text`. It returns ranked passages
  with character offsets. Set `max_spans` to limit results.

## Prompts

Prompts are ready-made requests. Clients that support them usually show them as slash commands.

| Prompt | Argument | What it asks for |
|---|---|---|
| `check_article` | `url` | Checks the facts in an article against independent sources |
| `check_text` | `text` | The same for a pasted text |
| `research` | `question` | An answer with a quote and a link for every fact |

They need `web_search`, `web_read` and `verify_claim`, and are hidden if `FOOTNOTE_TOOLS` leaves
one of these out.

## Resources

The 20 pages that `web_read` stored most recently are listed as resources
(`footnote://pages/{page_id}`), so you can attach one to a conversation without fetching it again.
The text is the local copy, with its source link and the time it was read. The hosted server does
not offer resources, because all its users share one cache.

## Migration

Update saved prompts and `FOOTNOTE_TOOLS` lists. The previous names are no longer
registered. Remove `FOOTNOTE_PROFILE` and the `--headed` argument.

| Previous call | Current call |
|---|---|
| `web_search` with `source` (0.3 and 0.4) | `news_search`, `papers_search`, `encyclopedia_search` or `github_search` |
| `web_extract_tables`, `web_detect_downloads`, `web_parse_file`, `web_fetch_json` | `web_extract(url=...)`. The HTML link count is now `download_count`. |
| `archive_search`, `web_archive_fetch` | `web_archive`. For a Wayback snapshot use `source="wayback"` and `fetch_text=true`. |
| `evidence_entailment` | `verify_claim` |

The old browser-session tool named `web_extract` accepted element references.
The new tool requires a URL. Manual browser controls, recipe execution, custom
authenticated requests, cache editing, time-series utilities and exports
are no longer MCP operations.

Set `FOOTNOTE_LOG_LEVEL` (`WARNING` by default) for more output on stderr, and
`FOOTNOTE_EXTRACTION_DUMP` to a file path to record deep-search extraction for debugging.
The dump contains whole source documents.

For local diagnostics use `footnote-mcp health` or `footnote-mcp debug-report run.json`.
The report accepts an object containing `task` and optional `requirements`, `search_memory`,
`sources` and `verification`. Use `-` for stdin.
