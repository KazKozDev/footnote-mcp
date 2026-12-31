"""One-shot tool calls to the public MCP endpoints of search services."""

from __future__ import annotations

import json
import os
from typing import Any

from curl_cffi import requests as http

from footnote_mcp.infrastructure.rate_limit import BLOCK_STATUSES
from footnote_mcp.infrastructure.tls import CA_VERIFY
from footnote_mcp.providers.common import _refused

_TIMEOUT_SECONDS = 20
_OFF = {"0", "false", "no", "off"}


def keyless_enabled(variable: str) -> bool:
    """Keyless services are on unless the user switches them off."""
    return os.getenv(variable, "").strip().lower() not in _OFF


def _reply_message(engine: str, body: str) -> dict[str, Any]:
    """The JSON-RPC message, sent either bare or as a server-sent event."""
    events = [line[len("data:"):] for line in body.splitlines() if line.startswith("data:")]
    try:
        message = json.loads(events[-1] if events else body)
    except ValueError as exc:
        raise RuntimeError(f"{engine} returned invalid JSON: {exc}") from exc
    if not isinstance(message, dict):
        raise RuntimeError(f"{engine} returned an unexpected reply")
    return message


def _failure(engine: str, text: str) -> RuntimeError:
    if "rate limit" in text.lower():  # reported in words, with HTTP 200
        return _refused(engine)
    return RuntimeError(f"{engine} error: {text[:200]}")


def call_tool(engine: str, endpoint: str, tool: str, arguments: dict[str, Any]) -> str:
    """The text a remote tool answers with. A refusal raises ``ProviderRefusedError``."""
    resp = http.post(
        endpoint,
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
        json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        },
        timeout=_TIMEOUT_SECONDS,
        verify=CA_VERIFY,
    )
    if resp.status_code != 200:
        if resp.status_code in BLOCK_STATUSES:
            raise _refused(engine, resp)
        raise RuntimeError(f"{engine} HTTP {resp.status_code}")
    message = _reply_message(engine, resp.content.decode("utf-8", "replace"))
    error = message.get("error")
    if error:
        raise _failure(engine, str(error.get("message") or error) if isinstance(error, dict) else str(error))
    result = message.get("result") or {}
    text = "\n".join(part.get("text", "") for part in result.get("content") or [])
    if result.get("isError"):
        raise _failure(engine, text)
    return text
