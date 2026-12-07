"""The reads: chunks, revisions, the corpus version and the counts (FR-01, M30).

Split out of `store.py` so each file keeps one responsibility inside the 200-line
ceiling: `Store` mixes these in and owns the connection. Every read is scoped by
tenant_id, so another tenant's rows are unreachable from here.
"""

from __future__ import annotations

from ..interfaces import TenantError
from .chunk import StoredChunk


class Reads:
    """Mixed into `Store`: the tenant-scoped read paths and the counters."""

    def list_chunks(self, *, tenant_id: str) -> list[StoredChunk]:
        """Every chunk of one tenant in stable order; other tenants are unreachable here."""
        if not tenant_id:
            raise TenantError("empty tenant_id")
        rows = self._conn.execute(
            "SELECT chunk_id, doc_id, title, section, text, seq, valid_from, valid_to FROM chunks "
            "WHERE tenant_id = ? ORDER BY seq, chunk_id",
            (tenant_id,),
        ).fetchall()
        return [StoredChunk(*row) for row in rows]

    def revisions(self, *, tenant_id: str, doc_id: str) -> list[tuple[str, str, int]]:
        """(valid_from, valid_to, chunks) for one document, oldest first - the history view."""
        rows = self._conn.execute(
            "SELECT valid_from, valid_to, COUNT(*) FROM chunks "
            "WHERE tenant_id = ? AND doc_id = ? GROUP BY valid_from, valid_to "
            "ORDER BY valid_from, valid_to",
            (tenant_id, doc_id),
        ).fetchall()
        return [(row[0], row[1], row[2]) for row in rows]

    def corpus_version(self, tenant_id: str) -> int:
        """The tenant's corpus version: one row, moved by any write (M30).

        M26 asked the same question by re-reading every document id and hashing the set, which
        cost about 3.5 ms at 18 documents and was paid once per reload interval per busy tenant
        (`results/soak-pregrown.md`). This is one indexed row read. The triggers in `schema.py`
        move the counter inside the transaction that changed the corpus, so a reader never sees
        the new documents beside the old version - and a writer that bypasses this class still
        moves it.
        """
        if not tenant_id:
            raise TenantError("empty tenant_id")
        row = self._conn.execute(
            "SELECT version FROM corpus_version WHERE tenant_id = ?", (tenant_id,)
        ).fetchone()
        return 0 if row is None else int(row[0])

    def stats(self, *, tenant_id: str) -> dict[str, int]:
        """{documents: n, chunks: n}; the ingest acceptance check (FR-01) reads this."""
        if not tenant_id:
            raise TenantError("empty tenant_id")
        documents = self._conn.execute(
            "SELECT COUNT(*) FROM documents WHERE tenant_id = ?", (tenant_id,)
        ).fetchone()[0]
        chunks = self._conn.execute(
            "SELECT COUNT(*) FROM chunks WHERE tenant_id = ?", (tenant_id,)
        ).fetchone()[0]
        return {"documents": documents, "chunks": chunks}

    def totals(self) -> dict[str, int]:
        """Documents and chunks across every tenant; a restore's verification read (M36)."""
        documents = self._conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        chunks = self._conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        return {"documents": documents, "chunks": chunks}
