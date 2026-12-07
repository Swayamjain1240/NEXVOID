"""Maintenance of a tenant view: invalidate, extend, revise, prune, re-ingest, compact.

Split out of `hybrid.py` so each file keeps one responsibility inside the 200-line
ceiling: `hybrid.py` builds a view and searches it, and this module changes one. The
class that owns the views and their versions mixes these methods in; none of them is on
the request path except `refresh()`, which the reload thread calls, not a query.
"""

from __future__ import annotations

from ..interfaces import InputError
from .grow import grown_view
from .view import TenantView


class Maintenance:
    """Mixed into `HybridIndex`: every write applied to an already-built view."""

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

        "extend" appends chunks that were not there before. "revise" applies a closed
        revision window (the chunk keeps its text and id, only `valid_to` moves) and any
        new revision beside it. "prune" applies a deletion: the chunks keep their slots
        and postings and the index stops ranking them. "reingest" applies a chunk whose
        text changed under the same id (a re-ingest at an unchanged effective date): its
        old row is tombstoned and the new text is appended beside it (M43). "none" means
        the tenant's corpus version has not moved, and "missing" means no view was built.

        The check is one row read (M30). The view is looked up first, so a tenant nobody
        has asked about costs nothing at all. `shared` (M40, L23) grows the vector rows as
        blocks kept by reference instead of copying the matrix; the default is the copy, so
        a caller opts in by name.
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
