"""HybridIndex: one tenant's in-memory view over the store, exposing the Retriever seam.

(ATL-SwDD-001 s.6-s.7.) The view is built lazily per tenant and invalidated coarsely
(whole tenant) on ingest - fine-grained invalidation is a stage-2 optimisation with a
measurable target, not an M2 habit.

M21 (FR-29): every revision of a tenant's documents stays in the view, and `as_of` selects
the ones in force. The date is a filter *inside both retrievers*, never a post-filter on the
fused list, so a revision that was not in force cannot vote at all.
"""

from __future__ import annotations

import threading

from ..config import SETTINGS, Settings
from ..interfaces import InputError, Passage
from ..store import Store
from ..versions import parse_as_of
from .grow import grown_view
from .view import TenantView

# M22: the stages inside one retrieval, so a latency claim has an address instead of a
# single `retrieve_ms` that covers guard, BM25, vectors, fusion, ranking and the gate.
STAGES = ("embed_ms", "bm25_ms", "dense_ms", "fuse_ms", "rank_ms", "cosine_ms", "coverage_ms")

MODES = ("sparse", "dense", "hybrid")


class HybridIndex:
    """search(query, *, tenant_id, k, mode, as_of) -> ranked passages (FR-07, FR-29)."""

    def __init__(self, store: Store, *, settings: Settings = SETTINGS) -> None:
        self._store = store
        self._settings = settings
        self._views: dict[str, TenantView] = {}
        # M30: the corpus version each view was built from, so an ingest can be noticed with
        # one row read instead of re-hashing every document id (M26's signature)
        self._versions: dict[str, int] = {}
        # M31: the background checker and a request thread can both reach these, so building and
        # extending take a lock. Search itself does not: it reads a view it already holds, which
        # is the same in-place concurrent read M26 shipped.
        self._lock = threading.RLock()

    def invalidate(self, tenant_id: str) -> None:
        """Drop one tenant's view; the next search rebuilds it from the store."""
        with self._lock:
            self._views.pop(tenant_id, None)
            self._versions.pop(tenant_id, None)

    def compact(self, tenant_id: str) -> str:
        """Rebuild one tenant's view from the store, dropping the tombstones (M45).

        A deletion and a re-ingest leave their old slots, postings and vector rows in the
        view until a rebuild (M39, M43): that is the trade the tombstone makes for its
        time. This is the rebuild performed for one tenant, and it is the only thing that
        reclaims those rows. The new view is swapped in like a growth, so a request that
        already holds the old one finishes against it; the cost is the cold start's, and
        it is not a request path - nothing calls it per query.

        Returns "compacted", or "missing" when the tenant has no documents to build.
        """
        if not tenant_id:
            raise InputError("empty tenant_id")
        with self._lock:
            chunks = self._store.list_chunks(tenant_id=tenant_id)
            if not chunks:
                self._views.pop(tenant_id, None)
                self._versions.pop(tenant_id, None)
                return "missing"
            self._views[tenant_id] = TenantView(chunks, settings=self._settings)
            self._versions[tenant_id] = self._store.corpus_version(tenant_id)
            return "compacted"

    def refresh(self, tenant_id: str, *, shared: bool = False) -> str:
        """Pick up a write without dropping the view (M26, M39).

        "extend" appends chunks that were not there before. "revise" applies a closed revision
        window (the chunk keeps its text and id, only `valid_to` moves) and any new revision
        beside it. "prune" applies a deletion: the chunks keep their slots and postings and the
        index stops ranking them. "reingest" applies a chunk whose text changed under the same
        id (a re-ingest at an unchanged effective date): its old row is tombstoned and the new
        text is appended beside it (M43). "none" means the tenant's corpus version has not
        moved, and "missing" means no view was built yet.

        The check is one row read (M30). The view is looked up first, so a tenant nobody has
        asked about costs nothing at all. `shared` (M40, L23) grows the vector rows as blocks
        kept by reference instead of copying the matrix; the default is the copy, so a caller
        opts in by name.
        """
        with self._lock:
            return self._refresh_locked(tenant_id, shared=shared)

    def _refresh_locked(self, tenant_id: str, *, shared: bool = False) -> str:
        view = self._views.get(tenant_id)
        if view is None:
            return "missing"
        version = self._store.corpus_version(tenant_id)
        if self._versions.get(tenant_id) == version:
            return "none"
        chunks = self._store.list_chunks(tenant_id=tenant_id)
        held = view._index_of
        present = {chunk.chunk_id for chunk in chunks}
        new = [chunk for chunk in chunks if chunk.chunk_id not in held]
        rewritten = []
        reingested = []
        for chunk in chunks:
            position = held.get(chunk.chunk_id)
            if position is None:
                continue
            current = view._chunks[position]
            if current.text != chunk.text:
                # M43: same id, changed text. The old row is tombstoned and the new text
                # is appended beside it, so nothing is renumbered and no vector is rewritten
                reingested.append(chunk)
                continue
            if (current.valid_from, current.valid_to) != (
                chunk.valid_from,
                chunk.valid_to,
            ):
                rewritten.append(chunk)
        removed = frozenset(set(held) - present)
        # M32: a swap, not an edit. A request that already holds `view` finishes against a
        # structure nothing writes to, and the next request finds the new one. M39 uses the
        # same swap for a closed window and for a deletion.
        self._views[tenant_id] = grown_view(
            view,
            new,
            rewritten=rewritten,
            removed=removed,
            reingested=reingested,
            shared=shared,
        )
        self._versions[tenant_id] = version
        if reingested:
            return "reingest"
        if rewritten or removed:
            return "revise" if new or rewritten else "prune"
        return "extend"

    def corpus_hash(self, tenant_id: str) -> str:
        """Content fingerprint of this tenant's view, for the M25 cache key.

        Building the view is the 44 ms cost; a hit only happens when it is already warm, so
        this is a dictionary lookup in the case that matters. An empty tenant hashes to
        "empty", which still keys on the tenant itself.
        """
        view = self._view(tenant_id)
        return view.corpus_hash if view is not None else "empty"

    def search(
        self, query: str, *, tenant_id: str, k: int, mode: str = "hybrid", as_of: str = ""
    ) -> list[Passage]:
        """Contract: k >= 1, len(result) <= k, one tenant, score-descending order (FR-08, FR-09).

        A tenant with an empty view returns [] rather than raising: "no documents" is a
        legitimate state the M3 refusal gate decides about. With `as_of`, an empty result can
        also mean "nothing was in force on that date", which the answer path names (FR-30).
        """
        query = self._validate(query, tenant_id=tenant_id, k=k, mode=mode)
        as_of = parse_as_of(as_of)
        view = self._view(tenant_id)
        if view is None:
            return []
        return view.search(query, k=k, mode=mode, allowed=view.allowed(as_of))

    def _validate(self, query: str, *, tenant_id: str, k: int, mode: str) -> str:
        """The input contract, in one place so `diagnostics` can check before doing work."""
        if not tenant_id:
            raise InputError("empty tenant_id")
        if k < 1:
            raise InputError("k must be at least 1")
        if mode not in MODES:
            raise InputError(f"mode must be one of {MODES}, not {mode!r}")
        query = query.strip()
        if not query:
            raise InputError("empty query")
        return query

    def diagnostics(
        self,
        query: str,
        *,
        tenant_id: str,
        mode: str = "hybrid",
        as_of: str = "",
        timings: dict[str, float] | None = None,
    ) -> tuple[Passage, dict] | None:
        """Top passage plus its cosine / coverage / confidence split (ATL-TDD-001 s.7).

        Used by the eval harness for the refusal decision and by the answer path; returns
        None when the tenant view is empty, which the harness counts as a refusal at every
        theta. `timings` (M22) is filled with the sub-stages of this one retrieval; the query
        is embedded once here and the vector is shared with the gate.
        """
        query = self._validate(query, tenant_id=tenant_id, k=1, mode=mode)
        view = self._view(tenant_id)
        if view is None:
            return None
        query_vec = view.embed_query(query, timings=timings)
        passages = view.search(
            query,
            k=1,
            mode=mode,
            allowed=view.allowed(parse_as_of(as_of)),
            query_vec=query_vec,
            timings=timings,
        )
        if not passages:
            return None
        return passages[0], view.diagnose(
            query, passages[0], query_vec=query_vec, timings=timings
        )

    def candidate_set(
        self, query: str, *, tenant_id: str, as_of: str = ""
    ) -> tuple[list[tuple[int, float, str, str, str]], dict[str, dict[int, float]]]:
        """Public access to the reranker's inputs, for training and diagnosis (M8)."""
        view = self._view(tenant_id)
        if view is None:
            return [], {}
        return view.candidate_set(query, allowed=view.allowed(parse_as_of(as_of)))

    def view(self, tenant_id: str) -> TenantView | None:
        """Read-only view access: the trainer needs chunk labels, not SQL."""
        return self._view(tenant_id)

    def _view(self, tenant_id: str) -> TenantView | None:
        view = self._views.get(tenant_id)
        if view is not None:
            return view
        with self._lock:
            view = self._views.get(tenant_id)
            if view is not None:
                return view
            chunks = self._store.list_chunks(tenant_id=tenant_id)
            if not chunks:
                return None
            view = TenantView(chunks, settings=self._settings)
            self._views[tenant_id] = view
            self._versions[tenant_id] = self._store.corpus_version(tenant_id)
        return view
