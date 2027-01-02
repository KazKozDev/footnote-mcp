# Setting up Footnote

Use Python 3.11 or newer. The [quick start](../README.md#quick-start) uses uvx over stdio.
The server starts when your MCP client launches it. No API key is required for the default tools.

## Claude Code and Cursor

In Claude Code, run `claude mcp add footnote -- uvx footnote-mcp`.

For Cursor, use [Add to Cursor](https://cursor.com/install-mcp?name=footnote&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyJmb290bm90ZS1tY3AiXX0%3D) or paste the configuration from the quick start.
Restart the client after editing its settings. In Claude Code, try the article prompt with a public URL you want to check.

```text
/mcp__footnote__check_article https://example.com/article
```

## Browser support

For pages that need JavaScript,
install Chromium in the same Playwright environment as Footnote.

```bash
uvx --from footnote-mcp playwright install chromium
```

If uv reports that Playwright comes from a dependency, check that the command finishes
successfully. Repeat the installation when an upgrade needs a different browser build.
If a client cannot find uvx, use the full path from `which uvx` on macOS or Linux
or `where uvx` on Windows.

## Install with pip

In an activated virtual environment, run

```bash
python -m pip install footnote-mcp
python -m playwright install chromium
footnote-mcp --version
```

Set the client command to the full path of the installed `footnote-mcp` executable
and omit `args`. If you installed an editable checkout, the command may run local code
with older package metadata. Reinstall the checkout after a version change.

## Development

The project combines BM25 ranking with optional embeddings for retrieval. The default claim check
uses a local heuristic. See the [benchmark](../benchmarks/REPORT.md) for comparisons with model judges.
To contribute, start with a [good first issue](https://github.com/KazKozDev/footnote-mcp/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22)
or browse [help wanted](https://github.com/KazKozDev/footnote-mcp/issues?q=is%3Aissue+is%3Aopen+label%3A%22help+wanted%22).

## Configuration

Set variables in the client's server `env` object or the environment that starts the server.
See the [environment template](../.env.example). Restart the server after a change.
[Hosting over HTTP](hosting.md) requires authentication and supports per-user rate limits.
For older configurations, see [tool migration](tools.md#migration).

## Claim verification demo

To try Footnote offline after installation, ask the client to call `verify_claim` with the supplied excerpt.

> Use footnote to check the claim "The Eiffel Tower was built from 1884 to 1889" against this excerpt: "It is named after the engineer Gustave Eiffel, whose company designed and built the tower from 1887 to 1889."

The default check returns these fields, among others.

```json
{
  "status": "unsupported",
  "reason": "numbers missing from source: ['1884']",
  "needs_review": true
}
```

<img src="../assets/promo.gif" alt="An AI claims the Eiffel Tower was built from 1884 to 1889; Footnote reads the Wikipedia page, finds 1887 and marks the claim unsupported" width="820">

Footnote flags 1884 because the excerpt says construction began in 1887.
