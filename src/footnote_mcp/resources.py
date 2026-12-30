"""Pages already read on this computer, offered to the client as MCP resources."""

from __future__ import annotations

import json
import re

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ResourceNotFoundError
from mcp.types import Resource

from footnote_mcp.infrastructure import cache

PAGE_URI = "footnote://pages/{page_id}"
MAX_LISTED_PAGES = 20
_MIME_TYPE = "text/markdown"
_PAGE_ID_RE = re.compile(r"[0-9a-f]{64}")


def _load_page(page_id: str) -> dict | None:
    """Return the stored ``web_read`` result, or None if this entry has none."""
    try:
        entry = json.loads((cache.CACHE_DIR / f"{page_id}.json").read_text(encoding="utf-8"))
        page = entry["web_read"]
        return {**page, "read_at": entry.get("cached_at", "")} if page.get("text") else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _modified(path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:  # removed since the folder was listed
        return 0.0


def recent_pages() -> list[Resource]:
    """List the pages read most recently, newest first."""
    listed: list[Resource] = []
    for path in sorted(cache.CACHE_DIR.glob("*.json"), key=_modified, reverse=True):
        page = _load_page(path.stem) if _PAGE_ID_RE.fullmatch(path.stem) else None
        if page:
            listed.append(
                Resource(
                    uri=PAGE_URI.format(page_id=path.stem),
                    name=page["url"],
                    title=page.get("title") or page["url"],
                    description=f"{page['url']}, read {page['read_at']}",
                    mime_type=_MIME_TYPE,
                )
            )
        if len(listed) == MAX_LISTED_PAGES:
            break
    return listed


def read_page(page_id: str) -> str:
    """Text of a page that Footnote has already read, with its source link."""
    page = _load_page(page_id) if _PAGE_ID_RE.fullmatch(page_id) else None
    if not page:
        raise ResourceNotFoundError("This page is not in the local copy. Read it with web_read.")
    return f"# {page.get('title') or page['url']}\n\nSource: {page['url']}\nRead: {page['read_at']}\n\n{page['text']}"


class PageServer(MCPServer):
    """MCP server that also lists the pages read so far."""

    async def list_resources(self) -> list[Resource]:
        return [*await super().list_resources(), *recent_pages()]
