# Hosted MCP endpoint

Footnote can run as an authenticated Streamable HTTP server
([`transport/http.py`](../src/footnote_mcp/transport/http.py)). The local stdio command remains the
recommended option; the hosted endpoint is for MCP clients that support remote servers.

```bash
pip install footnote-mcp
python -m playwright install --with-deps chromium
export FOOTNOTE_MCP_API_KEY="$(python -m footnote_mcp.keygen)"
export FOOTNOTE_MCP_PUBLIC_URL=https://footnote.example.com
python -m uvicorn footnote_mcp.transport.http:app --host 127.0.0.1 --port 8000
```

`FOOTNOTE_MCP_PUBLIC_URL` is the exact public origin, without `/mcp`. Put a reverse proxy with HTTPS
in front, and have it pass the original `Host` header. The health check is at `/healthz`. The key is
the owner key: print it with `echo "$FOOTNOTE_MCP_API_KEY"`, store it safely and use it only for
administration and testing.

Connect an MCP client to `https://footnote.example.com/mcp` with:

```http
Authorization: Bearer <FOOTNOTE_MCP_API_KEY>
```

The API key is required: a public, unauthenticated research and browser server would let
strangers consume its outbound traffic and call its tools. The service also validates its
configured public host and browser `Origin` to protect the MCP endpoint from DNS rebinding.

The hosted server refuses to fetch private, loopback and link-local addresses, including
through redirects and in the browser tier. When `FOOTNOTE_PROXIES` is set, the proxy resolves
hosts itself, so the address of the final connection cannot be checked: use a proxy that has no
access to your internal network. `FOOTNOTE_BLOCK_PRIVATE_NETWORK=0` turns the protection off.

## Docker and Render

The [Dockerfile](../Dockerfile) includes Chromium and Tesseract for OCR. Its default command starts the stdio server,
so pass the HTTP command yourself. Run this from a checkout, with the two variables above exported:

```bash
docker build -t footnote-mcp .
docker run --rm -p 127.0.0.1:8000:8000 -e FOOTNOTE_MCP_API_KEY -e FOOTNOTE_MCP_PUBLIC_URL \
  footnote-mcp python -m uvicorn footnote_mcp.transport.http:app --host 0.0.0.0 --port 8000
```

[render.yaml](../render.yaml) is a blueprint for Render. It generates the owner key and asks for
`FOOTNOTE_MCP_PUBLIC_URL`, which is the public address of the service.

## Giving access to other people

Never distribute the owner key. Create a separate random key for each person:

```bash
python -m footnote_mcp.keygen
```

Then set `FOOTNOTE_MCP_API_KEYS` and restart the server. Its value is JSON, where each user has a key and a personal requests-per-minute limit:

```json
{
  "alice": {"key": "fn_alice_key_here", "rpm": 20},
  "bob": {"key": "fn_bob_key_here", "rpm": 10}
}
```

Give each person only their own value. To revoke access, remove that user from the JSON and
restart; the other keys keep working. `FOOTNOTE_MCP_DEFAULT_RPM` (default `30`) applies to
the owner key and to user records without an explicit `rpm`. Limits are held in memory, so
run one instance; they reset on restart.
