"""Assemble one MCP catalog for both transports."""

import os
from importlib.metadata import version

from mcp.server import MCPServer
from mcp.server.caching import CacheHint
from mcp.types import ToolAnnotations

from .tools import api

INSTRUCTIONS = """\
Use Footnote to answer questions from sources and to check claims against them.
1. Find pages with web_search. Its snippets only help choose pages; do not cite them.
2. Read a page with web_read, or get tables and files with web_extract.
3. Before citing a fact, pass the claim and the exact source text to verify_claim.
   locate_claim_span finds the passage to quote; corroborate_claim compares several sources.
If a verdict has needs_review, read the source text and decide yourself. The default check
compares words and numbers and does not understand negation, so read the quote even when the
verdict is supported."""

TOOLS = (
    (api.web_search, "Search the web"),
    (api.web_read, "Read a page"),
    (api.web_deep_search, "Research a question"),
    (api.web_extract, "Extract tables and files"),
    (api.web_archive, "Find archived pages"),
    (api.verify_claim, "Verify a claim"),
    (api.corroborate_claim, "Compare sources"),
    (api.locate_claim_span, "Locate a quote"),
)

# The catalog is the same for every caller and changes only when the server restarts.
_CATALOG_CACHE = CacheHint(ttl_ms=60 * 60 * 1000, scope="public")


def create_server() -> MCPServer:
    server = MCPServer(
        "footnote",
        title="Footnote",
        description="Web research with verifiable citations",
        instructions=INSTRUCTIONS,
        website_url="https://github.com/KazKozDev/footnote-mcp",
        version=version("footnote-mcp"),
        cache_hints={"server/discover": _CATALOG_CACHE, "tools/list": _CATALOG_CACHE},
        subscriptions=False,  # nothing here changes while the server runs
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
    return server
