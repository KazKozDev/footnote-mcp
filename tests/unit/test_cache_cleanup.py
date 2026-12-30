from __future__ import annotations

import os
import time

from footnote_mcp.infrastructure.cache_cleanup import remove_stale_entries

_DAY = 86400


def _file(directory, name, age_days):
    path = directory / name
    path.write_text("{}")
    modified = time.time() - age_days * _DAY
    os.utime(path, (modified, modified))
    return path


def test_removes_only_old_cache_entries(tmp_path):
    old = _file(tmp_path, "a" * 64 + ".json", 31)
    fresh = _file(tmp_path, "b" * 64 + ".json", 29)
    foreign = _file(tmp_path, "package.json", 400)

    assert remove_stale_entries([tmp_path, tmp_path / "missing"], 30) == 1

    assert not old.exists()
    assert fresh.exists() and foreign.exists()


def test_zero_keeps_everything(tmp_path):
    old = _file(tmp_path, "a" * 64 + ".json", 400)
    assert remove_stale_entries([tmp_path], 0) == 0
    assert old.exists()
