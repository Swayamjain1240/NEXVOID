"""The generator call and its fault injection (FR-13, FR-18, NFR-16).

Split out of `answer.py` so each file keeps one responsibility inside the 200-line
ceiling: the answer path records what happened, and this module holds the one call that
can fail. `select.py` does the selection, so nothing here invents a sentence.
"""

from __future__ import annotations

import os

from .interfaces import DependencyError, Passage
from .select import select


def extract(query: str, passage: Passage, *, max_sentences: int) -> str:
    """The generator, behind the breaker the caller owns (FR-13, FR-18)."""
    if _failing():
        raise DependencyError("simulated generator failure")
    return select(query, passage, max_sentences=max_sentences)


def _failing() -> bool:
    """Fault injection for the degraded-mode evidence (ATLAS_FAULT=generator)."""
    return os.environ.get("ATLAS_FAULT", "") == "generator"
