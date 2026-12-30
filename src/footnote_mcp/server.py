"""Assemble one MCP catalog for both transports."""

import os
from importlib.metadata import version

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from .tools import api


def create_server() -> MCPServer:
    server = MCPServer("footnote", version=version("footnote-mcp"))
    enabled = {name.strip() for name in os.getenv("FOOTNOTE_TOOLS", "").split(",") if name.strip()}
    for tool in (
        api.web_search,
        api.web_read,
        api.web_deep_search,
        api.web_extract,
        api.web_archive,
        api.verify_claim,
        api.corroborate_claim,
        api.locate_claim_span,
    ):
        if enabled and tool.__name__ not in enabled:
            continue
        # The SDK executes synchronous tools in worker threads.
        server.add_tool(
            tool,
            annotations=ToolAnnotations(
                read_only_hint=True,
                destructive_hint=False,
                open_world_hint=tool is not api.locate_claim_span,
            ),
        )
    return server
