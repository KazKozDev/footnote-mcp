# Contributing

## Getting a working checkout

```bash
python3 -m venv .venv && source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install --group dev -e .
python -m playwright install chromium
python -m pytest -q
```

The suite is offline by design: no network, no API keys, no local models. If a test of yours
needs the open web it belongs behind the `live` marker, which nothing runs by default:

```bash
RUN_LIVE_WEB_TESTS=1 python -m pytest -m live
```

`tests/conftest.py` enforces the offline default — it disables the browser tier, proxies, the
external scrape API, rate-limit pacing and the search cache, and redirects the source cache
into `tmp_path`. If a change of yours starts touching `~/.footnote-mcp` during tests, that
fixture is where to fix it, not the test.

## What CI will check

`.github/workflows/tests.yml` runs the suite on `{ubuntu, macos, windows} x {3.11, 3.12}` with
`fail-fast: false`. Two things this catches that local runs do not:

- **Python 3.11.** The official MCP SDK v2 requires Python 3.11 or later.
- **Windows.** No `signal.SIGALRM`, no `setitimer`, and paths are not POSIX. Where a feature
  genuinely cannot exist there, degrade explicitly and mark the test
  `@pytest.mark.skipif` with a reason — see `test_hard_task_timeout_interrupts_wall_clock_work`.

## Layout

The package lives under `src/footnote_mcp/`.

| Directory | Responsibility |
|---|---|
| `tools/` | Typed public functions in `api.py` and the search, read and research entry points |
| `transport/` | stdio and authenticated Streamable HTTP |
| `providers/` | Web engines, archives, specialized indexes, routing and ranking of search hits |
| `research/` | Planning, document retrieval, evidence validation, coverage and orchestration |
| `extraction/` | HTML, PDF, spreadsheet and delimited text parsing |
| `verification/` | Entailment, independent sources and citation spans |
| `infrastructure/` | Network access, browser fallback, rate limits, logging and caches |

## Changing a tool

Declare the typed function and its output model in `tools/api.py`. Register it in
`server.create_server()`. The SDK derives the input and output schemas from Python
types and runs synchronous calls in worker threads. Describe the result and use case
in the function docstring. Preserve extra provider fields and distinguish failures
from valid negative verdicts.

Test the contract in `tests/unit/test_server_dispatch.py` and verify both transports
in `tests/integration/`. The stdio and HTTP servers must expose the same catalog.

## Benchmarks

Run `python benchmarks/run_benchmark.py` for the offline evidence benchmark.
The live search runner requires the benchmark extra (`pip install -e '.[benchmark]'`).
Use `benchmarks/run.sh --help` to list saved presets and
`benchmarks/run.sh balanced-gate --dry-run` to inspect a command without loading
credentials or making requests. Running a preset without that flag loads the local
`.env` and may use metered providers and hosted models. Existing result directories
are reused. Extraction diagnostics stay in the corresponding results directory.

## House rules

**Claims in the README must be traceable to the repository.** No feature, flag, environment
variable, provider or number that is not in the code. Console output must come from a real
run, trimmed if long — never written by hand. A README that advertises something the code does
not do costs more trust than a missing section.

**Politeness is not optional.** Every outbound request goes through `fetch._get`, which applies
the per-domain rate limiter, circuit breaker and negative cache in `infrastructure/rate_limit.py`. A new code
path that calls an HTTP library directly bypasses all of it. If you need something `_get` does
not do, extend `_get`.

**Say what does not work.** Limitations in the README come from the code, the issue tracker or
a measurement. An honest edge stated up front deflects the issue that would otherwise be filed.

## Style

The dev group in `pyproject.toml` includes Pyright and Ruff. Run
`pyright --pythonpath .venv/bin/python` and `ruff check src tests benchmarks`.
For a locked development environment use `uv sync --locked`.
