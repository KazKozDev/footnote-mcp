"""Local stdio transport."""

from footnote_mcp.infrastructure.cache_cleanup import start_cache_cleanup
from footnote_mcp.server import create_server


def run() -> None:
    start_cache_cleanup()
    create_server().run(transport="stdio")
