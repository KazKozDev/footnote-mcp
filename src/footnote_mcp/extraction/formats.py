"""Identify downloaded documents before decoding their bytes."""

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

_BINARY_FORMATS = {"pdf", "xls", "xlsx"}


@dataclass(frozen=True)
class BinaryDocument:
    data: bytes
    content_type: str


def _detect_format(url: str, data: bytes, content_type: str) -> str:
    mime = content_type.lower().split(";")[0].strip()
    prefix = data[:512].removeprefix(b"\xef\xbb\xbf").lstrip().lower()
    if prefix.startswith(b"%pdf-"):
        return "pdf"
    if mime in {"text/html", "application/xhtml+xml"} or prefix.startswith((b"<!doctype html", b"<html", b"<table")):
        return "html"
    if "json" in mime or prefix.startswith((b"{", b"[")):
        return "json"
    if "csv" in mime or "tab-separated-values" in mime:
        return "csv"
    if "spreadsheet" in mime:
        return "xlsx"
    if "pdf" in mime:
        return "pdf"
    suffix = Path(urlparse(url).path).suffix.lower().lstrip(".")
    if suffix in {"xls", "xlsx", "pdf", "csv", "tsv", "json", "html", "htm"}:
        return {"tsv": "csv", "htm": "html"}.get(suffix, suffix)
    if "excel" in mime or data.startswith(b"\xd0\xcf\x11\xe0"):
        return "xls"
    if data.startswith(b"PK") and b"xl/" in data:
        return "xlsx"
    return "unknown"


def binary_document(url: str, response) -> BinaryDocument | None:
    data = getattr(response, "content", None)
    if not data:
        return None
    mime = response.headers.get("content-type", "")
    if _detect_format(url, data, mime) in _BINARY_FORMATS:
        return BinaryDocument(data, mime)
    return None
