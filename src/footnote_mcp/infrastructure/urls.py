"""Document identity shared by discovery and research."""

from urllib.parse import parse_qsl, urlencode, urlsplit

_TRACKING_KEYS = {"fbclid", "gclid", "msclkid", "yclid", "highlight"}


def document_key(url: str) -> str:
    """Build a comparison key only. Keep the original URL for fetching and citations."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    host = parts.netloc.lower().removeprefix("www.")
    params = [
        (key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True, errors="surrogateescape")
        if not key.lower().startswith("utm_") and key.lower() not in _TRACKING_KEYS
    ]
    # Stable sorting preserves the order of repeated keys.
    params.sort(key=lambda pair: pair[0])
    query = urlencode(params, errors="surrogateescape")
    return host + parts.path.rstrip("/") + ("?" + query if query else "")
