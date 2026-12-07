"""Read-only accessors and confidence diagnostics of one tenant view (ATL-SwDD-001 s.6-s.7).

Split out of `view.py` so each file keeps one responsibility inside the 200-line
ceiling: `view.py` builds and searches a view, and this module answers questions about
one it already built. It owns no state; every method reads the view's own caches.
"""

from __future__ import annotations

import numpy as np

from ..interfaces import Passage


class ViewQuery:
    """Mixed into `TenantView`: idf, document ids and the confidence split (M8, M22)."""

    @property
    def idf(self) -> dict[str, float]:
        """Corpus idf of this view; the trainer needs it to build the same features."""
        return self._sparse.idf

    def doc_of(self, idx: int) -> str:
        """Document id of a candidate index, for labelling training pairs (M8)."""
        return self._chunks[idx].doc_id

    def diagnose(
        self,
        query: str,
        passage: Passage,
        *,
        query_vec: np.ndarray | None = None,
        timings: dict[str, float] | None = None,
    ) -> dict[str, float]:
        """Confidence components of one retrieved passage, formulas from ATL-TDD-001 s.7."""
        return self.confidence.score(query, passage, query_vec=query_vec, timings=timings)
