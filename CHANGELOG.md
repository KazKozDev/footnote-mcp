# Changelog

## 0.6.1 (2027-01-02)

### Fixed

- `web_archive` no longer reports "no snapshot found" when the Wayback Machine itself times out. It tries once more, then says the archive failed.
- `web_archive` waits less for a stalled Common Crawl index and names the service that did not answer.
- The `web_deep_search` description no longer says that several rounds need an Ollama model.

## 0.6.0 (2027-01-02)

### Added

- Continue reading long pages and PDFs by passing the `next_offset` returned by `web_read` as `offset` on the next call. Existing calls still start at the beginning.

### Fixed

- Read PDF text beyond the first ten pages and recognize PDFs served without a file extension. Reuse the downloaded document during parsing.
- Report CAPTCHA challenges as errors instead of caching them as page content. Previously cached failed reads are ignored.
- Require a publication date in range for time-filtered searches. Fewer results may be returned. Keep distinct document IDs while merging links that differ only by tracking or highlighting.
- Prefer exact paper titles among search candidates and identify Python documentation and arXiv papers in search results.

## 0.5.1 (2027-01-01)

- Added `footnote-mcp --version`, improved CSV decoding and HTML table alignment, and recognized more government domains.

## 0.5.0 (2026-12-31)

- Restored separate search tools and kept search engines available across queries.

## 0.4.0 (2026-12-31)

- Added news search and Parallel, enabled Exa by default and removed Bing web search.

## Earlier releases

See the [GitHub release archive](https://github.com/KazKozDev/footnote-mcp/releases) for earlier versions.
