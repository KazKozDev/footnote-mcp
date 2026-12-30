"""Local stdio transport."""

from footnote_mcp.server import create_server


def run() -> None:
    create_server().run(transport="stdio")
