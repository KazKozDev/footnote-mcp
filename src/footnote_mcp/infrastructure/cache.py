"""Cache extracted source data by URL."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

_write_lock = threading.Lock()
_configured_cache = os.getenv("FOOTNOTE_SOURCE_CACHE", "").strip()
CACHE_DIR = Path(_configured_cache or "~/.footnote-mcp/source_cache").expanduser()
CACHE_DIR.mkdir(parents=True, exist_ok=True)


def _cache_key(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def _cache_path(url: str) -> Path:
    return CACHE_DIR / f"{_cache_key(url)}.json"


def _read_cache(url: str) -> dict | None:
    path = _cache_path(url)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write_cache(url: str, data: dict) -> None:
    # Concurrent read and extract calls can update different fields of one URL.
    with _write_lock:
        payload = _read_cache(url) or {}
        payload.update(data)
        payload["cached_at"] = datetime.now().isoformat(timespec="seconds")
        payload["url"] = url
        target = _cache_path(url)
        with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
            pending = Path(tmp.name)
        try:
            pending.write_text(json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8")
            pending.replace(target)
        finally:
            pending.unlink(missing_ok=True)
