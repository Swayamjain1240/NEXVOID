"""The three writes: ingest a revision, close the open one, delete a document (M21, M39).

Split out of `store.py` so each file keeps one responsibility inside the 200-line
ceiling: `Store` mixes these in and owns the connection. Ingesting a newer revision
*closes* the open one instead of deleting it, so an earlier date stays answerable, and
a back-dated ingest is refused rather than guessed at.
"""

from __future__ import annotations

from pathlib import Path

from ..interfaces import InputError, TenantError
from ..text.chunk import chunk_document
from ..versions import UNBOUNDED, parse_date, previous_day
from .chunk import blake2b_hex, chunk_id, title_of


class Writes:
    """Mixed into `Store`: `upsert_document` and `delete_document`."""

    def upsert_document(
        self, *, tenant_id: str, path: Path, effective: str | None = None, doc_id: str | None = None
    ) -> int:
        """Ingest one markdown file at an effective date; unchanged content no-ops (FR-02, FR-03).

        `effective` empty means "no recorded effective date": the chunk is in force at every
        date. A dated ingest closes the version that was open the day before it, so history is
        appended rather than overwritten; ingesting a date older than an existing open version
        is an InputError, because a silent back-date would rewrite an answer already given.
        """
        if not tenant_id:
            raise TenantError("empty tenant_id")
        raw = path.read_text(encoding="utf-8")
        content_hash = blake2b_hex(raw, length=32)
        title, _ = title_of(raw, path.stem)
        prior = self._conn.execute(
            "SELECT doc_id, content_hash FROM documents WHERE tenant_id = ? AND title = ?",
            (tenant_id, title),
        ).fetchone()
        if prior is not None and prior[1] == content_hash:
            return 0
        # the document id is the readable file stem: stable, and exactly what the frozen
        # golden set labels reference; chunk ids below stay BLAKE2b-derived
        doc_id = doc_id or (prior[0] if prior is not None else path.stem)
        start = parse_date(effective or "", field="effective")
        self._close_open(tenant_id=tenant_id, doc_id=doc_id, start=start)
        chunks = chunk_document(raw, settings=self._settings)
        for seq, chunk in enumerate(chunks):
            self._conn.execute(
                "INSERT OR REPLACE INTO chunks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    tenant_id,
                    chunk_id(tenant_id, doc_id, seq, start),
                    doc_id,
                    seq,
                    title,
                    chunk.section,
                    chunk.text,
                    start,
                    UNBOUNDED,
                ),
            )
        self._conn.execute(
            "INSERT OR REPLACE INTO documents VALUES (?, ?, ?, ?)",
            (tenant_id, doc_id, title, content_hash),
        )
        self._conn.commit()
        return len(chunks)

    def delete_document(self, *, tenant_id: str, doc_id: str) -> int:
        """Remove one document and every revision of it; returns the chunks deleted (M39).

        The chunks go first and the `documents` row last, because the corpus-version trigger
        lives on that row: the counter then moves inside the same transaction that removed the
        chunks a reader could still see, rather than one statement before or after it. A
        document that is not there deletes nothing and returns 0, which is what makes a
        repeated delete idempotent instead of an error.

        This is a physical delete: the view that serves it is the part that tombstones, so an
        old process holding the document keeps answering from it until its next check.
        """
        if not tenant_id:
            raise TenantError("empty tenant_id")
        removed = self._conn.execute(
            "DELETE FROM chunks WHERE tenant_id = ? AND doc_id = ?", (tenant_id, doc_id)
        ).rowcount
        self._conn.execute(
            "DELETE FROM documents WHERE tenant_id = ? AND doc_id = ?",
            (tenant_id, doc_id),
        )
        self._conn.commit()
        return removed

    def _close_open(self, *, tenant_id: str, doc_id: str, start: str) -> None:
        """End the version that was open before `start`; refuse a back-dated ingest."""
        rows = self._conn.execute(
            "SELECT valid_from FROM chunks WHERE tenant_id = ? AND doc_id = ? AND valid_to = ''",
            (tenant_id, doc_id),
        ).fetchall()
        later = sorted(row[0] for row in rows if row[0] > start)
        if later:
            raise InputError(
                f"cannot back-date {doc_id!r} to {start or 'no date'}: "
                f"a version effective {later[0]} is already open"
            )
        if not rows or not start:
            return
        self._conn.execute(
            "UPDATE chunks SET valid_to = ? WHERE tenant_id = ? AND doc_id = ? AND valid_to = ''",
            (previous_day(start), tenant_id, doc_id),
        )
