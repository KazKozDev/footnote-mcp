import asyncio
import json
import threading

import pytest
from mcp import Client
from mcp.types import CallToolResult, TextContent

from footnote_mcp.server import create_server
from footnote_mcp.tools import read


@pytest.fixture(autouse=True)
def clean_config(monkeypatch):
    monkeypatch.delenv("FOOTNOTE_TOOLS", raising=False)


def test_catalog_matches_protocol():
    tools = asyncio.run(create_server().list_tools())
    assert len(tools) == 8
    assert len({tool.name for tool in tools}) == 8
    for tool in tools:
        assert tool.annotations and tool.annotations.read_only_hint
        assert tool.input_schema["required"]
        assert tool.output_schema and tool.output_schema["required"]
        assert tool.title and tool.description
        assert all(p.get("description") for p in tool.input_schema["properties"].values()), tool.name


def test_allowlist_filters_calls_and_listing(monkeypatch):
    monkeypatch.setenv("FOOTNOTE_TOOLS", "web_read, web_search, tool_code_run_sandboxed")

    async def run():
        async with Client(create_server()) as client:
            assert {t.name for t in (await client.list_tools()).tools} == {"web_search", "web_read"}
            result = await client.call_tool("web_archive", {"url": "https://example.com"})
            assert result.is_error

    asyncio.run(run())


@pytest.mark.parametrize(
    "name",
    [
        "web_navigate",
        "tool_code_run_sandboxed",
        "recipe_registry",
        "export_dataset",
        "check_date_completeness",
        "web_search_recent",
        "evidence_entailment",
        "archive_search",
    ],
)
def test_removed_tools_cannot_be_called(monkeypatch, name):
    monkeypatch.setenv("FOOTNOTE_TOOLS", name)

    async def run():
        async with Client(create_server()) as client:
            assert (await client.list_tools()).tools == []
            assert (await client.call_tool(name, {})).is_error

    asyncio.run(run())


def test_protocol_errors(monkeypatch):
    monkeypatch.setattr(read, "web_read", lambda *args: {"error": "HTTP 404"})

    async def run():
        async with Client(create_server()) as client:
            for name, args in [
                ("web_read", {"url": "https://example.org"}),
                ("web_search", {"query": "test", "source": "github", "freshness": "week"}),
                ("web_extract", {"url": "https://example.org", "max_rows": 0}),
                ("verify_claim", {"claim": "missing excerpt"}),
            ]:
                result = await client.call_tool(name, args)
                assert result.is_error and result.structured_content is None
                assert isinstance(result.content[0], TextContent)
                if name == "web_read":
                    assert "HTTP 404" in result.content[0].text

    asyncio.run(run())


def test_slow_fetch_does_not_block_verification(monkeypatch):
    started = threading.Event()
    release = threading.Event()

    def slow_read(url, *_):
        started.set()
        assert release.wait(5)
        return {"url": url, "text": "Paris", "text_length": 5, "cached": False}

    monkeypatch.setattr(read, "web_read", slow_read)

    async def run():
        server = create_server()
        slow = asyncio.create_task(server.call_tool("web_read", {"url": "https://example.org"}))
        try:
            assert await asyncio.to_thread(started.wait, 2)
            result = await asyncio.wait_for(
                server.call_tool(
                    "verify_claim",
                    {
                        "claim": "Paris",
                        "source_excerpt": "Paris",
                        "backend": "heuristic",
                    },
                ),
                timeout=2,
            )
            assert not slow.done()
            assert isinstance(result, CallToolResult) and isinstance(result.structured_content, dict)
            assert result.structured_content["status"] == "supported"
        finally:
            release.set()
        page = await slow
        assert isinstance(page, CallToolResult) and isinstance(page.structured_content, dict)
        assert isinstance(page.content[0], TextContent)
        assert json.loads(page.content[0].text) == page.structured_content
        assert page.structured_content["cached"] is False

    asyncio.run(run())


def test_structured_results_for_discovery_research_and_citations(monkeypatch):
    from footnote_mcp.tools import api

    def discovery(query, *_args):
        return {"query": query, "results": [], "count": 0}

    monkeypatch.setattr(api.archive, "archive_search", discovery)
    monkeypatch.setattr(api.search, "web_search", discovery)
    monkeypatch.setattr(
        api.research,
        "web_deep_search",
        lambda *_: {
            "context": "",
            "sources": [],
            "source_count": 0,
            "answer_ready": False,
            "state": {"gaps": ["missing source"]},
        },
    )

    async def run():
        claim = "Paris is the capital of France."
        async with Client(create_server()) as client:
            for name, args, key, expected in [
                ("web_archive", {"url": "https://example.com"}, "count", 0),
                ("web_search", {"query": "France"}, "count", 0),
                ("web_deep_search", {"query": "France"}, "answer_ready", False),
                (
                    "corroborate_claim",
                    {
                        "claim": claim,
                        "excerpts": [
                            {"source_url": "https://one.example", "text": claim},
                            {"source_url": "https://two.example", "text": claim},
                        ],
                    },
                    "verdict",
                    "corroborated",
                ),
                ("locate_claim_span", {"claim": claim, "source_text": claim}, "best_score", 1.0),
            ]:
                result = await client.call_tool(name, args)
                assert not result.is_error, result.content
                assert isinstance(result.structured_content, dict)
                assert result.structured_content[key] == expected
                assert isinstance(result.content[0], TextContent)
                assert json.loads(result.content[0].text) == result.structured_content

    asyncio.run(run())
