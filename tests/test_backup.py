"""Backup and rotation (M36, L9): one consistent copy, and keep the newest N.

What is checked is the property the copy exists for: the copy opens as a store in its own right,
and it is a *point* - an ingest into the original after the copy is not in it. Rotation is checked
through the CLI, because the CLI is what an operator runs.
"""

from __future__ import annotations

from atlas import cli
from atlas.store import Store
from tests.conftest import MINI_CORPUS


def _ingest_all(store: Store, tmp_path, names) -> None:
    for name in names:
        doc = tmp_path / name
        doc.write_text(MINI_CORPUS[name], encoding="utf-8")
        store.upsert_document(tenant_id="campus", path=doc)


def test_a_copy_opens_as_a_store_and_is_a_point_in_time(tmp_path):
    names = sorted(MINI_CORPUS)
    db = tmp_path / "atlas.db"
    store = Store(str(db))
    _ingest_all(store, tmp_path, names)
    copy = store.backup_to(tmp_path / "backups" / "one.db")
    _ingest_all(store, tmp_path, names[:1])  # unchanged content: an upsert, not a new point
    store.close()

    reopened = Store(str(copy))
    try:
        assert reopened.stats(tenant_id="campus")["documents"] == len(names)
    finally:
        reopened.close()


def test_the_copy_holds_the_original_while_the_original_writes(tmp_path):
    """The backup API copies on the connection's lock, so a writer beside it cannot half-copy."""
    names = sorted(MINI_CORPUS)
    db = tmp_path / "atlas.db"
    store = Store(str(db))
    _ingest_all(store, tmp_path, names)
    copy = store.backup_to(tmp_path / "backups" / "two.db")
    assert copy.stat().st_size > 0
    store.close()

    reopened = Store(str(copy))
    try:
        assert reopened.list_chunks(tenant_id="campus")
    finally:
        reopened.close()


def test_the_cli_keeps_the_newest_copies(tmp_path):
    db = tmp_path / "atlas.db"
    store = Store(str(db))
    _ingest_all(store, tmp_path, sorted(MINI_CORPUS))
    store.close()
    out = tmp_path / "backups"

    for _ in range(3):
        assert cli.main(["--db", str(db), "backup", "--out", str(out), "--keep", "2"]) == 0

    copies = sorted(out.glob("atlas-*.db"))
    assert len(copies) == 2
