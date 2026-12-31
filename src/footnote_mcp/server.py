"""Assemble one MCP catalog for both transports."""

import os
from importlib.metadata import version

from mcp.server import MCPServer
from mcp.server.caching import CacheHint
from mcp.server.mcpserver.prompts import Prompt
from mcp.types import ToolAnnotations

from .prompts import PROMPTS
from .resources import PAGE_URI, PageServer, read_page
from .tools import api, source_api

INSTRUCTIONS = """\
Use Footnote to answer questions from sources and to check claims against them.
1. Find pages. web_search covers everything; news_search, web_search_recent, encyclopedia_search,
   papers_search and github_search each go straight to one kind of source. If one finds nothing
   useful, try another or reword the query before giving up. Snippets only help choose pages;
   do not cite them.
2. Read a page with web_read, or get tables and files with web_extract.
   web_crawl follows the links of a site and reads several of its pages.
   web_deep_search does steps 1 and 2 for several queries at once and returns passages to read.
3. Before citing a fact, pass the claim and the exact source text to verify_claim.
   locate_claim_span finds the passage to quote; corroborate_claim compares several sources.
If a verdict has needs_review, read the source text and decide yourself. The default check
compares words and numbers and does not understand negation, so read the quote even when the
verdict is supported."""

TOOLS = (
    (api.web_search, "Search the web"),
    (source_api.news_search, "Search the news"),
    (source_api.web_search_recent, "Search recent pages"),
    (source_api.encyclopedia_search, "Look up in Wikipedia"),
    (source_api.papers_search, "Search scientific papers"),
    (source_api.github_search, "Search GitHub"),
    (api.web_read, "Read a page"),
    (api.web_deep_search, "Research a question"),
    (api.web_extract, "Extract tables and files"),
    (api.web_archive, "Find archived pages"),
    (api.web_crawl, "Read a whole site"),
    (api.verify_claim, "Verify a claim"),
    (api.corroborate_claim, "Compare sources"),
    (api.locate_claim_span, "Locate a quote"),
)

# The catalog is the same for every caller and changes only when the server restarts.
_CATALOG_CACHE = CacheHint(ttl_ms=60 * 60 * 1000, scope="public")


def create_server(share_pages: bool = True) -> MCPServer:
    """Build the server. ``share_pages`` lets the client open pages from the local copy."""
    server_class = PageServer if share_pages else MCPServer
    server = server_class(
        "footnote",
        title="Footnote",
        description="Web research with verifiable citations",
        instructions=INSTRUCTIONS,
        website_url="https://github.com/KazKozDev/footnote-mcp",
        version=version("footnote-mcp"),
        cache_hints={"server/discover": _CATALOG_CACHE, "tools/list": _CATALOG_CACHE, "prompts/list": _CATALOG_CACHE},
        subscriptions=False,  # tools and prompts do not change while the server runs
    )
    enabled = {name.strip() for name in os.getenv("FOOTNOTE_TOOLS", "").split(",") if name.strip()}
    for tool, title in TOOLS:
        if enabled and tool.__name__ not in enabled:
            continue
        # The SDK executes synchronous tools in worker threads.
        server.add_tool(
            tool,
            title=title,
            annotations=ToolAnnotations(
                read_only_hint=True,
                destructive_hint=False,
                open_world_hint=tool is not api.locate_claim_span,
            ),
        )
    for prompt, title, needed_tools in PROMPTS:
        if not enabled or needed_tools <= enabled:
            server.add_prompt(Prompt.from_function(prompt, title=title))
    if share_pages:
        server.resource(PAGE_URI, name="page", title="Page read earlier", mime_type="text/markdown")(read_page)
    return server
