from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_PATH = PROJECT_ROOT / "src"


async def _with_session(callback):
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(
        [str(SRC_PATH), os.environ.get("PYTHONPATH", "")]
    ).rstrip(os.pathsep)}
    env.pop("FOOTNOTE_TOOLS", None)
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "footnote_mcp"], env=env
    )
    async with Client(params) as session:
        return await callback(session)


async def _call_tool(session: Client, name: str, args: dict | None = None) -> dict:
    result = await session.call_tool(name, args or {})
    assert not result.is_error, result.content
    assert isinstance(result.structured_content, dict)
    return result.structured_content


class _SmokeHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - stdlib callback name
        if self.path == "/data.csv":
            body = b"date,rate\n2026-05-01,90.1\n2026-05-02,91.2\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/data.json":
            body = b'{"rows":[{"date":"2026-05-01","rate":90.1},{"date":"2026-05-02","rate":91.2}]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        body = b"""<!doctype html>
<html>
  <head>
    <title>Smoke MCP page</title>
    <meta property="article:published_time" content="2026-06-26T09:00:00">
  </head>
  <body>
    <main>
      <h1>Smoke MCP page</h1>
      <article>
        <p>This local smoke page verifies that web_read can fetch and extract article content.</p>
        <p>The content is deliberately plain so the extractor has a stable target in tests.</p>
      </article>
      <table>
        <caption>Daily rates</caption>
        <tr><th>date</th><th>rate</th></tr>
        <tr><td>2026-05-01</td><td>90.1</td></tr>
        <tr><td>2026-05-02</td><td>91.2</td></tr>
      </table>
      <a href="/data.csv">Download CSV</a>
    </main>
  </body>
</html>"""
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):  # noqa: A002 - stdlib callback signature
        return


@contextmanager
def _local_http_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _SmokeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_mcp_lists_expected_tools():
    async def run(session: Client):
        result = await session.list_tools()
        assert len(result.tools) == 14
        assert {tool.name for tool in result.tools} == {
            "web_search", "news_search", "web_search_recent", "encyclopedia_search", "papers_search",
            "github_search", "web_read", "web_deep_search", "web_extract", "web_archive", "web_crawl",
            "verify_claim", "corroborate_claim", "locate_claim_span",
        }

    asyncio.run(_with_session(run))


def test_web_read_extracts_local_page():
    async def run(session: Client):
        with _local_http_server() as url:
            result = await _call_tool(session, "web_read", {"url": url, "use_cache": False})
            cached = await _call_tool(session, "web_read", {"url": url})
        assert result["url"].startswith("http://127.0.0.1:")
        assert result["title"] == "Smoke MCP page"
        assert "web_read can fetch and extract article content" in result["text"]
        assert result["text_length"] > 50
        assert result["cached"] is False
        assert cached["cached"] is True
        assert cached["source_type"] == result["source_type"]
        assert result["source_type"]["host"] == "127.0.0.1"

    asyncio.run(_with_session(run))


def test_structured_data_tools_on_local_page():
    async def run(session: Client):
        with _local_http_server() as url:
            tables = await _call_tool(session, "web_extract", {"url": url, "use_cache": False})
            csv_url = tables["downloads"][0]["url"]
            parsed = await _call_tool(session, "web_extract", {"url": csv_url, "use_cache": False})
            fetched_json = await _call_tool(session, "web_extract", {"url": url + "data.json", "use_cache": False})

        assert tables["table_count"] == 1
        assert tables["tables"][0]["columns"] == ["date", "rate"]
        assert tables["tables"][0]["rows"][0]["date"] == "2026-05-01"
        assert tables["download_count"] == 1
        assert csv_url.endswith("/data.csv")
        assert parsed["file_type"] == "csv"
        assert parsed["tables"][0]["rows"][1]["rate"] == "91.2"
        assert fetched_json["json"]["rows"][1]["rate"] == 91.2

    asyncio.run(_with_session(run))


def test_validator_tools():
    async def run(session: Client):
        entailment = await _call_tool(
            session,
            "verify_claim",
            {
                "claim": "The rate was 90.1 on 2026-05-01",
                "source_excerpt": "2026-05-01 rate 90.1",
                "backend": "heuristic",
            },
        )
        contradiction = await _call_tool(
            session,
            "verify_claim",
            {
                "claim": "The rate was 90.1 on 2026-05-01",
                "source_excerpt": "2026-05-01 rate 91.2",
                "backend": "heuristic",
            },
        )
        assert entailment["backend"] == "heuristic"
        assert entailment["status"] in {"supported", "partially_supported"}
        assert contradiction["status"] == "contradicted"

    asyncio.run(_with_session(run))


@pytest.mark.live
def test_web_search_live_smoke():
    if os.environ.get("RUN_LIVE_WEB_TESTS") != "1":
        pytest.skip("set RUN_LIVE_WEB_TESTS=1 to hit external search engines")

    async def run(session: Client):
        result = await _call_tool(session, "web_search", {"query": "OpenAI", "num": 2})
        assert result["count"] > 0
        assert any(item["url"].startswith("http") for item in result["results"])

    asyncio.run(_with_session(run))


def test_diagnostics_cli():
    command = [sys.executable, "-m", "footnote_mcp"]
    env = {**os.environ, "PYTHONPATH": str(SRC_PATH)}
    health = subprocess.check_output([*command, "health"], env=env)
    assert "checks" in json.loads(health)
    payload = {"task": "rates", "search_memory": {"attempted_queries": ["q"]}}
    report = subprocess.check_output(
        [*command, "debug-report", "-"], input=json.dumps(payload), text=True, env=env,
    )
    assert json.loads(report)["attempted_queries"] == ["q"]
