"""File/table extraction: HTML tables, downloads, CSV/XLSX/XLS/PDF, JSON fetch."""

from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

from footnote_mcp.extraction.formats import _BINARY_FORMATS, _detect_format
from footnote_mcp.extraction.pdf import _parse_pdf_bytes, _remaining_timeout
from footnote_mcp.extraction.tables import (
    _download_links,
    _html_tables,
    _parse_csv_bytes,
    _parse_xls_bytes,
    _parse_xlsx_bytes,
)
from footnote_mcp.infrastructure.cache import _read_cache, _write_cache
from footnote_mcp.infrastructure.fetch import _get

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[^\W\d_])")


def _fetch_bytes(
    url: str, lang: str = "en", timeout: float = 20, deadline: float | None = None,
    extra_headers: dict | None = None,
) -> tuple[bytes | None, str, str | None]:
    try:
        resp = _get(url, lang=lang, timeout=_remaining_timeout(timeout, deadline), max_retries=1,
                    extra_headers=extra_headers)
        content_type = resp.headers.get("content-type", "")
        if resp.status_code != 200:
            return None, content_type, f"HTTP {resp.status_code}"
        return bytes(resp.content), content_type, None
    except Exception as exc:
        return None, "", str(exc)


def web_parse_file(
    url: str, lang: str = "en", max_rows: int = 200, use_cache: bool = True,
    deadline: float | None = None, timeout: float = 35.0,
) -> dict:
    options = [2, lang, max_rows]
    cached = _read_cache(url) if use_cache else None
    if cached and cached.get("parsed_file") and cached.get("parse_options") == options:
        return {"url": url, "cached": True, **cached["parsed_file"]}

    if deadline is None:
        data, content_type, error = _fetch_bytes(url, lang=lang, timeout=timeout)
    else:
        data, content_type, error = _fetch_bytes(url, lang=lang, timeout=timeout, deadline=deadline)
    if error or data is None:
        return {"url": url, "error": error or "Download failed", "content_type": content_type}

    result = _parse_document(url, data, content_type, lang, max_rows, deadline)
    if "error" not in result:
        _write_cache(url, {"parsed_file": result, "parse_options": options})
    return result


def _parse_document(
    url: str, data: bytes, content_type: str, lang: str, max_rows: int,
    deadline: float | None = None, file_type: str = "auto",
) -> dict:
    if file_type == "auto":
        file_type = _detect_format(url, data, content_type)
    if file_type in {"csv", "tsv"}:
        parsed = _parse_csv_bytes(data, max_rows=max_rows, content_type=content_type)
    elif file_type == "xlsx":
        parsed = _parse_xlsx_bytes(data, max_rows=max_rows)
    elif file_type == "xls":
        parsed = _parse_xls_bytes(data, max_rows=max_rows)
    elif file_type == "pdf":
        parsed = _parse_pdf_bytes(data, max_rows=max_rows, lang=lang, deadline=deadline)
    elif file_type == "json":
        try:
            parsed = {"json": json.loads(data.decode("utf-8-sig", errors="replace"))}
        except json.JSONDecodeError as exc:
            parsed = {"error": f"Invalid JSON: {exc}"}
    else:
        parsed = {"error": f"Unsupported or unknown file type: {content_type or url}"}
    return {"url": url, "file_type": file_type, "content_type": content_type, **parsed}


def is_binary_file(url: str, body: str) -> bool:
    """Whether a downloaded body, already decoded as text, is a file and not a page."""
    head = body[:512]
    # The address alone proves nothing: a page may be served at "report.xls".
    if not head.startswith("%PDF-") and "\x00" not in head and "\ufffd" not in head:
        return False
    return _detect_format(url, head.encode("utf-8", errors="replace"), "") in _BINARY_FORMATS


def file_text(parsed: dict) -> str:
    """The text of a parsed file, one sentence or one table row on a line.

    The lines of a PDF break wherever its layout did, in the middle of sentences too.
    """
    lines = []
    for page in parsed.get("pages") or []:
        text = " ".join(str(page.get("text") or "").split())
        lines.extend(_SENTENCE_END.split(text))
    if not lines:
        for table in parsed.get("tables") or []:
            lines.append(" | ".join(str(column) for column in table.get("columns") or []))
            lines.extend(" | ".join(str(value) for value in row.values()) for row in table.get("rows") or [])
    return "\n".join(line for line in lines if line.strip())


def web_extract(
    url: str, format: str = "auto", lang: str = "en", max_rows: int = 200,
    max_tables: int = 8, max_links: int = 50, use_cache: bool = True,
) -> dict:
    """Fetch once and parse the response, including extensionless URLs."""
    options = [2, format, lang, max_rows, max_tables, max_links]
    if use_cache:
        cached = (_read_cache(url) or {}).get("web_extract")
        if cached and cached.get("options") == options:
            return {**cached["result"], "cached": True}

    try:
        response = _get(url, lang=lang, timeout=35, max_retries=1)
    except Exception as exc:
        return {"url": url, "error": str(exc)}
    if response.status_code != 200:
        return {"url": url, "error": f"HTTP {response.status_code}"}
    final_url = str(response.url or url)
    data = bytes(response.content)
    content_type = response.headers.get("content-type", "")
    file_type = _detect_format(final_url, data, content_type) if format == "auto" else format
    if file_type == "html":
        soup = BeautifulSoup(data, "html.parser")
        tables = _html_tables(soup, max_tables, max_rows)
        downloads = _download_links(soup, final_url, max_links)
        result = {"url": final_url, "file_type": "html", "content_type": content_type,
                  "tables": tables, "table_count": len(tables),
                  "downloads": downloads, "download_count": len(downloads)}
    else:
        result = _parse_document(final_url, data, content_type, lang, max_rows, file_type=file_type)
    if "error" not in result:
        _write_cache(url, {"web_extract": {"options": options, "result": result}})
    return {**result, "cached": False}
