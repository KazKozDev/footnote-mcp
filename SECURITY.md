# Security policy

## Reporting a vulnerability

Report privately through GitHub, not in a public issue:
**[Report a vulnerability](https://github.com/KazKozDev/footnote-mcp/security/advisories/new)**.

Please include what an attacker gains, the steps to reproduce it, and the version
(`uvx footnote-mcp --version`, or `footnote-mcp --version` if you installed it with pip) plus how the server is run — stdio through an MCP client or
the hosted HTTP endpoint. Expect a first reply within a week. Please give a fix a reasonable
window before disclosing publicly.

Only the latest release is supported. Fixes land in a new version rather than as patches to
older ones.

## Where the risk actually is

The server fetches arbitrary URLs, drives a browser and can be exposed over HTTP.

- **The hosted HTTP server.** Authentication, the per-user API keys in `FOOTNOTE_MCP_API_KEYS`,
  the rate limiter, and the public-host and `Origin` checks that guard against DNS rebinding.
- **Fetching and the browser tier.** Anything that turns a fetched page into code execution,
  a local file read, or a request to an address the caller did not ask for — SSRF into a
  private network included.
- **Cached data.** The source cache under `~/.footnote-mcp/` holds fetched pages and extracted data.

## Known boundaries, not vulnerabilities

These are documented design limits. Reports that restate them will be closed as such, though
a concrete bypass of one is a real finding:

- The hosted server keeps rate limits in memory; they reset when the instance restarts.
- Search results and page content come from the open web. Nothing verifies that a site is
  honest — that is what `verify_claim` and `corroborate_claim` are for, and they judge
  whether a source supports a claim, not whether the source is telling the truth.
