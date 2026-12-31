import os

from starlette.testclient import TestClient

os.environ.setdefault("FOOTNOTE_MCP_API_KEY", "test-key")
os.environ.setdefault("FOOTNOTE_MCP_PUBLIC_URL", "https://footnote.test")

from footnote_mcp.transport.http import APIKey, HostedSettings, create_app


def _app():
    return create_app(
        HostedSettings(
            api_keys={"alice": APIKey("test-key", 2), "bob": APIKey("bob-key", 1)},
            public_url="https://footnote.test",
            allowed_host="footnote.test",
            allowed_origin="https://footnote.test",
        )
    )


def test_health_endpoint_is_public():
    with TestClient(_app(), base_url="https://footnote.test") as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_mcp_endpoint_requires_bearer_key():
    with TestClient(_app(), base_url="https://footnote.test") as client:
        response = client.post("/mcp", json={})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def _request(client, key, method="tools/list", arguments=None):
    params = {
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"},
            "io.modelcontextprotocol/clientCapabilities": {},
        }
    }
    if arguments:
        params.update(arguments)
    return client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers={
            "Authorization": f"Bearer {key}",
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": method,
            **({"Mcp-Name": arguments["name"]} if arguments else {}),
            "Accept": "application/json, text/event-stream",
        },
    )


def test_each_key_has_its_own_rate_limit():
    with TestClient(_app(), base_url="https://footnote.test") as client:
        for _ in range(2):
            response = _request(client, "test-key")
            assert response.status_code == 200, response.text
            assert len(response.json()["result"]["tools"]) == 14
        assert _request(client, "test-key").status_code == 429
        assert _request(client, "bob-key").status_code == 200


def test_mcp_endpoint_completes_initialize_handshake():
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    }
    with TestClient(_app(), base_url="https://footnote.test") as client:
        response = client.post(
            "/mcp",
            json=payload,
            headers={
                "Authorization": "Bearer test-key",
                "Accept": "application/json, text/event-stream",
            },
        )
    assert response.status_code == 200
    assert response.headers["mcp-session-id"]
    assert response.json()["result"]["serverInfo"]["name"] == "footnote"


def test_http_structured_result_and_failure():
    with TestClient(_app(), base_url="https://footnote.test") as client:
        arguments = {
            "name": "verify_claim",
            "arguments": {"claim": "Paris is in France", "source_excerpt": "Paris is in France"},
        }
        response = _request(client, "test-key", "tools/call", arguments)
        assert response.status_code == 200, response.text
        result = response.json()["result"]
        assert result["structuredContent"]["status"] == "supported"
        assert not result.get("isError", False)
        arguments["arguments"].pop("source_excerpt")
        error = _request(client, "test-key", "tools/call", arguments)
        assert error.json()["result"]["isError"] is True
