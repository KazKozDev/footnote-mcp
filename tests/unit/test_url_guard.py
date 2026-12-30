"""Local files and, when hosted, the server's own network must stay unreachable."""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from footnote_mcp.infrastructure import browser, fetch, url_guard
from footnote_mcp.tools.read import web_read


@pytest.fixture
def redirecting_server():
    """``/redirect`` leads to ``/secret`` on the same loopback server."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            redirect = self.path == "/redirect"
            body = b"" if redirect else b"<html><body>internal secret</body></html>"
            self.send_response(302 if redirect else 200)
            if redirect:
                self.send_header("Location", "/secret")
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_local_files_are_never_read(tmp_path, monkeypatch):
    monkeypatch.setenv("FOOTNOTE_BROWSER_FALLBACK", "1")
    secret = tmp_path / "secret.html"
    secret.write_text("<html><body>local secret</body></html>")

    result = web_read(secret.as_uri(), use_cache=False)

    assert "http and https" in result["error"]
    assert "text" not in result


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "localhost", "127.1", "10.0.0.1", "169.254.169.254", "100.64.0.1", "[::1]", "[::ffff:127.0.0.1]"],
)
def test_private_hosts_are_refused_only_when_hosted(host, monkeypatch):
    url_guard.check_url(f"http://{host}/")

    monkeypatch.setenv(url_guard.BLOCK_PRIVATE_ENV, "1")
    with pytest.raises(url_guard.BlockedURLError):
        url_guard.check_url(f"http://{host}/")


def test_redirects_into_the_private_network_are_refused(redirecting_server, monkeypatch):
    """The first URL is let through, as if it were public, so only the redirect is judged."""
    url = f"{redirecting_server}/redirect"
    assert "internal secret" in fetch._get(url, max_retries=0).text

    monkeypatch.setenv(url_guard.BLOCK_PRIVATE_ENV, "1")
    monkeypatch.setattr(fetch, "check_url", lambda url: None)
    monkeypatch.setattr(browser, "check_url", lambda url: None)

    with pytest.raises(Exception, match="internal IP"):
        fetch._get(url, max_retries=0)
    html, _, error = browser.BrowserRenderer().render(url)
    assert html is None
    assert "non-public address" in error
