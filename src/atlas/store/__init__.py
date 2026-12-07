"""SQLite persistence, tenancy and revision windows (ATL-SwDD-001 s.2, M21).

The store owns rows, not ranking opinions: it hashes content with BLAKE2b (never
Python's salted hash()) and physically scopes every read by tenant_id (FR-01..FR-03,
FR-06, FR-08). Split into a package in M45's follow-up so each file keeps one
responsibility inside the 200-line ceiling: identity in `chunk.py`, the writes, the
reads, the copy in `backup.py` and `restore.py`, and the connection in `core.py`.

M21 adds revision history without rewriting the past: a chunk carries the window it
was in force (`valid_from`, `valid_to`, ISO dates, `""` = unbounded). Ingesting a
newer revision *closes* the open one instead of deleting it, so a question can still
be answered as of an earlier date (FR-29), and a back-dated ingest is refused rather
than guessed at.
"""

from __future__ import annotations

from .chunk import StoredChunk, blake2b_hex
from .core import Store
from .restore import restore

__all__ = ["Store", "StoredChunk", "blake2b_hex", "restore"]
