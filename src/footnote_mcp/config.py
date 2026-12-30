"""
Internal runtime settings and shared optional dependency state.

Implementation code lives in focused modules: search, fetch, extract,
rerank, and pipeline.
"""

from __future__ import annotations

from importlib.util import find_spec

# Optional dependencies
try:
    import trafilatura  # noqa: F401

    HAS_TRAFILATURA = True
except ImportError:
    HAS_TRAFILATURA = False

# Avoid loading model runtimes during startup and simple web reads.
HAS_EMBEDDINGS = find_spec("sentence_transformers") is not None


# Configurable runtime knobs
NUM_PER_ENGINE = 15
MAX_CONTENT_CHARS = 12000
CHUNK_SIZE = 600
CHUNK_OVERLAP = 100
# Tables are split on row boundaries with the header repeated, so they need a
# wider budget than prose to arrive as one answerable unit.
TABLE_CHUNK_SIZE = 2400
TOP_CHUNKS_PER_PAGE = 3
TOTAL_CONTEXT_CHUNKS = 15
FETCH_WORKERS = 10
FETCH_TIMEOUT = 12

IMPERSONATE = [
    "chrome110",
    "chrome116",
    "chrome120",
    "chrome123",
    "chrome124",
    "safari15_5",
    "safari17_0",
]

__all__ = [
    "HAS_TRAFILATURA",
    "HAS_EMBEDDINGS",
    "NUM_PER_ENGINE",
    "MAX_CONTENT_CHARS",
    "CHUNK_SIZE",
    "CHUNK_OVERLAP",
    "TABLE_CHUNK_SIZE",
    "TOP_CHUNKS_PER_PAGE",
    "TOTAL_CONTEXT_CHUNKS",
    "FETCH_WORKERS",
    "FETCH_TIMEOUT",
    "IMPERSONATE",
]
