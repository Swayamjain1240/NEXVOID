"""Chunk identity: the content hash, the chunk id and the title (ATL-TDD-001 s.11).

Split out of `store.py` so each file keeps one responsibility inside the 200-line
ceiling: this module derives identity, and the store moves rows. Hashing uses BLAKE2b,
never Python's salted `hash()`, so identical runs produce identical ids.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from ..versions import UNBOUNDED


def blake2b_hex(value: str, *, length: int = 12) -> str:
    """Stable content hash: identical runs produce identical ids (ATL-TDD-001 s.11)."""
    digest = hashlib.blake2b(value.encode("utf-8"), digest_size=16).hexdigest()
    return digest[:length]


@dataclass(frozen=True)
class StoredChunk:
    """A chunk as persisted: identity, provenance, the window it applies to, and its text."""

    chunk_id: str
    doc_id: str
    title: str
    section: str
    text: str
    seq: int
    valid_from: str = UNBOUNDED
    valid_to: str = UNBOUNDED


def chunk_id(tenant_id: str, doc_id: str, seq: int, valid_from: str = UNBOUNDED) -> str:
    """Id is derived from immutable identity, so a rebuild cannot renumber a citation.

    The effective date is part of that identity from M21: two revisions of one document
    must not share a chunk id, or a citation to the 2025 rule would resolve to the 2026
    text.
    """
    return blake2b_hex(f"{tenant_id}\0{doc_id}\0{seq}\0{valid_from}", length=16)


def title_of(raw: str, fallback: str) -> tuple[str, str]:
    """Title = first H1 heading, else the file stem with dashes for spaces."""
    for line in raw.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip(), fallback
        if stripped.startswith("#"):
            return stripped.lstrip("#").strip(), fallback
    return fallback.replace("-", " ").replace("_", " ").strip(), fallback
