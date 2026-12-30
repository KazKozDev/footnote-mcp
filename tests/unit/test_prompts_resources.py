import asyncio

import pytest
from mcp import Client

from footnote_mcp.infrastructure import cache
from footnote_mcp.server import create_server


@pytest.fixture(autouse=True)
def page_cache(monkeypatch, tmp_path):
    monkeypatch.delenv("FOOTNOTE_TOOLS", raising=False)
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)


def _with_client(callback, **options):
    async def run():
        async with Client(create_server(**options)) as client:
            return await callback(client)

    return asyncio.run(run())


def test_prompts_describe_their_argument_and_use_it():
    async def run(client):
        prompts = (await client.list_prompts()).prompts
        assert {p.name for p in prompts} == {"check_article", "check_text", "research"}
        assert all(p.title and p.description and p.arguments[0].description for p in prompts)
        result = await client.get_prompt("check_article", {"url": "https://example.com/a"})
        assert "https://example.com/a" in result.messages[0].content.text

    _with_client(run)


def test_prompts_are_hidden_without_the_tools_they_need(monkeypatch):
    monkeypatch.setenv("FOOTNOTE_TOOLS", "web_search,web_read")

    async def run(client):
        assert (await client.list_prompts()).prompts == []

    _with_client(run)


def test_read_pages_can_be_listed_and_opened():
    url = "https://example.com/a"
    cache._write_cache(url, {"web_read": {"url": url, "title": "Example", "text": "Page text"}})
    cache._write_cache("https://example.com/table", {"web_extract": {"result": {}}})

    async def run(client):
        (page,) = (await client.list_resources()).resources
        assert page.title == "Example"
        text = (await client.read_resource(page.uri)).contents[0].text
        assert url in text and "Page text" in text
        with pytest.raises(Exception, match="not in the local copy"):
            await client.read_resource("footnote://pages/" + "0" * 64)

    _with_client(run)


def test_hosted_server_does_not_share_pages():
    url = "https://example.com/a"
    cache._write_cache(url, {"web_read": {"url": url, "title": "Example", "text": "Page text"}})

    async def run(client):
        assert (await client.list_resources()).resources == []
        assert (await client.list_resource_templates()).resource_templates == []

    _with_client(run, share_pages=False)
