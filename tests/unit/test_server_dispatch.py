import asyncio
import json
import threading

import pytest
from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent

from footnote_mcp.server import create_server
from footnote_mcp.tools import read, search, source_api


@pytest.fixture(autouse=True)
def clean_config(monkeypatch):
    monkeypatch.delenv("FOOTNOTE_TOOLS", raising=False)


def test_catalog_matches_protocol():
    tools = asyncio.run(create_server().list_tools())
    assert len(tools) == len({tool.name for tool in tools}) == 14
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


def test_arguments_a_small_model_fills_in_blindly_are_accepted(monkeypatch):
    asked = []
    found = {"query": "q", "source": "github", "count": 0, "results": [], "provider_status": {}}
    monkeypatch.setattr(search, "web_search", lambda *a, **k: asked.append((a, k)) or found)
    monkeypatch.setattr(source_api, "find_on_github", lambda *a: asked.append((a, {})) or found)

    async def run():
        async with Client(create_server()) as client:
            for name, args in [
                ("web_search", {"query": "q", "freshness": "day", "kind": "news", "sparql": ""}),
                ("web_search", {"query": "q", "freshness": "", "provider": ""}),
                ("github_search", {"query": "q", "kind": ""}),
            ]:
                result = await client.call_tool(name, args)
                assert not result.is_error, result.content

    asyncio.run(run())
    assert asked[0][0][-1] == "day"
    assert asked[1][0] == ("q", "en", 10, "auto", False, "")
    assert asked[2][0] == ("q", "repositories", 10)


def _found(*titles, query="quantum error correction", **extra):
    rows = [{"title": title, "url": f"https://a.org/{title}"} for title in titles]
    return {"query": query, "source": "crossref", "count": len(rows), "results": rows, **extra}


ON_TOPIC = ("Quantum error correction", "Quantum error correction 2", "Quantum error correction 3")


def test_the_web_completes_a_source_that_has_little(monkeypatch):
    monkeypatch.setattr(source_api, "find_papers", lambda *a: _found("Botany"))
    monkeypatch.setattr(search, "web_search", lambda *a: _found(*ON_TOPIC, provider_status={"ddg": "3 results"}))

    result = source_api.papers_search("quantum error correction").model_dump()

    assert [row["title"] for row in result["results"]] == [*ON_TOPIC, "Botany"]
    assert result["provider_status"] == {"crossref": "1 results, few on the query", "ddg": "3 results"}
    assert result["next_step"] == ""


def test_a_failed_source_is_replaced_by_the_web(monkeypatch):
    monkeypatch.setattr(source_api, "find_on_github", lambda *a: _found(error="GitHub HTTP 403"))
    monkeypatch.setattr(search, "web_search", lambda *a: _found("Something", provider_status={}))
    result = source_api.github_search("quantum error correction")
    assert result.count == 1 and "other words" in result.next_step

    monkeypatch.setattr(search, "web_search", lambda *a: _found(provider_status={}))
    with pytest.raises(ToolError, match="GitHub HTTP 403"):
        source_api.github_search("quantum error correction")


def test_a_good_source_or_a_sparql_query_does_not_ask_the_web(monkeypatch):
    monkeypatch.setattr(search, "web_search", lambda *a: pytest.fail("the web is not needed"))
    monkeypatch.setattr(source_api, "find_papers", lambda *a: _found(*ON_TOPIC))
    monkeypatch.setattr(source_api, "find_entries", lambda *a: _found())
    assert source_api.papers_search("quantum error correction").count == 3
    assert source_api.encyclopedia_search("quantum error correction", sparql="SELECT ?x {}").count == 0


def test_news_in_other_word_forms_is_not_called_little(monkeypatch):
    monkeypatch.setattr(search, "news_search", lambda *a: _found("В Пензе открыли парк", query="новости Пенза"))
    assert source_api.news_search("новости Пенза").next_step.startswith("If these articles")
    monkeypatch.setattr(search, "news_search", lambda *a: _found())
    assert source_api.news_search("новости Пенза").next_step.startswith("Little was found")


def test_protocol_errors(monkeypatch):
    monkeypatch.setattr(read, "web_read", lambda *args: {"error": "HTTP 404"})

    async def run():
        async with Client(create_server()) as client:
            for name, args in [
                ("web_read", {"url": "https://example.org"}),
                ("web_search", {"query": "test", "freshness": "last_24h"}),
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
