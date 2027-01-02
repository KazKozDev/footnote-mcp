"""Wayback Machine and Common Crawl lookup."""

from __future__ import annotations

import gzip
import json
import re
import time
from urllib.parse import urlencode, urlparse

from bs4 import BeautifulSoup

from footnote_mcp import config as core
from footnote_mcp.extraction.files import _fetch_bytes
from footnote_mcp.extraction.html import extract_content
from footnote_mcp.infrastructure.fetch import _get, fetch_page
from footnote_mcp.providers.shared import _dedupe, _empty, _json_get

# The fetch layer may try twice, so this keeps a stalled index within a client's usual limit.
COMMON_CRAWL_TIMEOUT_SECONDS = 20
WAYBACK_RETRY_DELAY_SECONDS = 3
_BLANK_LINE_RE = re.compile(rb"\r?\n\r?\n")


def _warc_body(record: bytes) -> bytes:
    """Return the page from a WARC record: archive headers, HTTP headers, then the body."""
    parts = _BLANK_LINE_RE.split(record, maxsplit=2)
    return parts[2] if len(parts) == 3 else record


def _common_crawl_search(url: str, num: int, fetch_text: bool) -> dict:
    indexes, error = _json_get("https://index.commoncrawl.org/collinfo.json")
    if error or not isinstance(indexes, list) or not indexes:
        return _empty(url, "common_crawl", error or "no Common Crawl indexes")
    index_api = indexes[0].get("cdx-api")
    if not index_api:
        return _empty(url, "common_crawl", "latest Common Crawl index has no API URL")

    query_url = index_api + "?" + urlencode(
        {
            "url": url,
            "output": "json",
            "filter": "status:200",
            "collapse": "digest",
            "limit": max(1, min(num, 50)),
        }
    )
    data, _content_type, fetch_error = _fetch_bytes(query_url, timeout=COMMON_CRAWL_TIMEOUT_SECONDS)
    if fetch_error == "HTTP 404":  # how the index says it holds no captures
        return _empty(url, "common_crawl", "no captures found")
    if fetch_error:
        return _empty(url, "common_crawl", f"Common Crawl did not answer: {fetch_error}")
    if not data:
        return _empty(url, "common_crawl", "empty Common Crawl response")

    captures = []
    for line in data.decode("utf-8", errors="replace").splitlines():
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        capture = {
            "title": item.get("url") or url,
            "url": item.get("url") or url,
            "snippet": f"Common Crawl capture {item.get('timestamp', '')}".strip(),
            "published": item.get("timestamp"),
            "authors": [],
            "source": "common_crawl",
            "source_type": "web_archive",
            "archive": {
                "filename": item.get("filename"),
                "offset": item.get("offset"),
                "length": item.get("length"),
                "digest": item.get("digest"),
            },
        }
        captures.append(capture)

    if fetch_text and captures:
        archive = captures[0]["archive"]
        try:
            offset = int(archive["offset"])
            length = int(archive["length"])
            response = _get(
                "https://data.commoncrawl.org/" + archive["filename"],
                timeout=30,
                max_retries=1,
                extra_headers={"Range": f"bytes={offset}-{offset + length - 1}", "Accept-Encoding": "identity"},
            )
            if response.status_code not in {200, 206}:
                raise RuntimeError(f"Common Crawl data HTTP {response.status_code}")
            raw = bytes(response.content)
            try:
                raw = gzip.decompress(raw)
            except (gzip.BadGzipFile, OSError):
                pass
            decoded = _warc_body(raw).decode("utf-8", errors="replace")
            text = extract_content(decoded, url=captures[0]["url"]) or ""
            captures[0]["text"] = text[: core.MAX_CONTENT_CHARS]
            captures[0]["text_length"] = len(text)
        except Exception as exc:
            captures[0]["fetch_error"] = str(exc)

    return {"query": url, "source": "common_crawl", "count": len(captures), "results": captures}


def _wayback_failure(payload: object) -> str:
    """Return the archive's own error, which it sends with HTTP 200 and an empty snapshot list."""
    if not isinstance(payload, dict) or payload.get("archived_snapshots") or not payload.get("error"):
        return ""
    error = payload["error"]
    return str(error.get("message") or error.get("code") or error) if isinstance(error, dict) else str(error)


def _wayback_lookup(api: str, lang: str) -> tuple[object | None, str | None]:
    """Query the availability API, repeating once if the archive itself failed."""
    payload, error = _json_get(api, lang=lang)
    if error or not _wayback_failure(payload):
        return payload, error
    time.sleep(WAYBACK_RETRY_DELAY_SECONDS)
    payload, error = _json_get(api, lang=lang)
    failure = _wayback_failure(payload)
    return payload, error or (f"Wayback Machine failed, try again later: {failure}" if failure else None)


def _wayback_search(url: str, timestamp: str, lang: str, fetch_text: bool) -> dict:
    api = "https://archive.org/wayback/available?" + urlencode({"url": url, **({"timestamp": timestamp} if timestamp else {})})
    payload, error = _wayback_lookup(api, lang)
    if error or not isinstance(payload, dict):
        return _empty(url, "wayback", error or "invalid Wayback response")
    closest = ((payload.get("archived_snapshots") or {}).get("closest") or {})
    if not closest.get("available") or not closest.get("url"):
        return _empty(url, "wayback", "no snapshot found")

    result = {
        "title": url,
        "url": closest["url"],
        "snippet": f"Wayback snapshot {closest.get('timestamp', '')}".strip(),
        "published": closest.get("timestamp"),
        "authors": [],
        "source": "wayback",
        "source_type": "web_archive",
        "original_url": url,
        "status": closest.get("status"),
    }
    if fetch_text:
        fetched_url, html, published, fetch_error = fetch_page(closest["url"], lang=lang)
        if fetch_error or not html:
            result["fetch_error"] = fetch_error or "empty snapshot body"
        else:
            text = extract_content(html, url=fetched_url) or ""
            title = BeautifulSoup(html, "html.parser").find("title")
            result["title"] = title.get_text(" ", strip=True) if title else url
            result["text"] = text[: core.MAX_CONTENT_CHARS]
            result["text_length"] = len(text)
            result["published"] = str(published) if published else result["published"]
    return {"query": url, "source": "wayback", "count": 1, "results": [result]}


def archive_search(
    url: str,
    source: str = "auto",
    num: int = 10,
    timestamp: str = "",
    lang: str = "en",
    fetch_text: bool = False,
) -> dict:
    """Find archived captures in Common Crawl and the Wayback Machine."""
    parsed = urlparse(url if "://" in url else f"https://{url}")
    if not parsed.hostname:
        return _empty(url, source, "archive_search requires a URL or host pattern")

    source = (source or "auto").lower()
    if source == "common_crawl":
        return _common_crawl_search(url, num, fetch_text)
    if source == "wayback":
        return _wayback_search(url, timestamp, lang, fetch_text)
    if source != "auto":
        return _empty(url, source, f"unsupported source: {source}")

    responses = [
        _wayback_search(url, timestamp, lang, fetch_text),
        _common_crawl_search(url, num, fetch_text),
    ]
    results = _dedupe([item for response in responses for item in response["results"]], num)
    errors = {response["source"]: response["error"] for response in responses if response.get("error")}
    output = {
        "query": url,
        "source": "auto",
        "sources": ["wayback", "common_crawl"],
        "count": len(results),
        "results": results,
    }
    if errors:
        output["errors"] = errors
    return output
