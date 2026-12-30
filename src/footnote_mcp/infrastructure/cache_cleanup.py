"""Remove cached pages and search results that have not been refreshed for a while."""

from __future__ import annotations

import math
import os
import re
import threading
import time
from collections.abc import Iterable
from pathlib import Path

from footnote_mcp.infrastructure import cache, http_cache
from footnote_mcp.infrastructure.logging import log
from footnote_mcp.providers.common import _search_cache_dir

_DEFAULT_MAX_AGE_DAYS = 30.0
_DAY_SECONDS = 86400.0
# The cache folder is configurable, so touch only names that Footnote itself writes.
_ENTRY_NAME = re.compile(r"[0-9a-f]{64}\.json")


def _max_age_days() -> float:
    try:
        days = float(os.getenv("FOOTNOTE_CACHE_MAX_AGE_DAYS", "").strip() or _DEFAULT_MAX_AGE_DAYS)
    except ValueError:
        return _DEFAULT_MAX_AGE_DAYS
    return days if math.isfinite(days) and days >= 0 else _DEFAULT_MAX_AGE_DAYS


def _remove_if_stale(path: Path, cutoff: float) -> bool:
    try:
        if path.stat().st_mtime >= cutoff:
            return False
        path.unlink()
    except OSError as exc:
        # Another server may share the folder and have removed the file first.
        log.debug("[cache] could not remove %s: %s", path.name, exc)
        return False
    return True


def remove_stale_entries(directories: Iterable[Path], max_age_days: float) -> int:
    """Delete entries older than ``max_age_days``; 0 keeps everything."""
    if max_age_days <= 0:
        return 0
    cutoff = time.time() - max_age_days * _DAY_SECONDS
    return sum(
        _remove_if_stale(path, cutoff)
        for directory in directories
        for path in directory.glob("*.json")
        if _ENTRY_NAME.fullmatch(path.name)
    )


def _clean_daily() -> None:
    while True:
        try:
            directories = (cache.CACHE_DIR, http_cache._cache_dir(), _search_cache_dir())
            removed = remove_stale_entries(directories, _max_age_days())
            log.info("[cache] removed %s stale entries", removed)
        except OSError as exc:
            log.warning("[cache] cleanup failed: %s", exc)
        time.sleep(_DAY_SECONDS)


def start_cache_cleanup() -> None:
    """Clean now and once a day, without delaying the server."""
    threading.Thread(target=_clean_daily, name="footnote-cache-cleanup", daemon=True).start()
