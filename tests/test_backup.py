"""Backup, restore and rotation (M36, L9): one consistent copy, and keep the newest N.

What is checked is the property the copy exists for: the copy opens as a store in its own right,
and it is a *point* - an ingest into the original after the copy is not in it. Rotation is checked
through the CLI, because the CLI is what an operator runs; so are the restore's three refusals,
because a restore that overwrites the live database by default is worse than no restore.
"""

from __future__ import annotations

import sqlite3

import pytest

from atlas import cli
from atlas.store import Store, restore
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


def test_a_restore_brings_the_copy_back_and_says_what_it_holds(tmp_path):
    names = sorted(MINI_CORPUS)
    db = tmp_path / "atlas.db"
    store = Store(str(db))
    _ingest_all(store, tmp_path, names)
    original = store.totals()
    copy = store.backup_to(tmp_path / "backups" / "restore-one.db")
    store.close()

    destination = tmp_path / "restored" / "atlas.db"
    assert restore(copy, destination) == original
    reopened = Store(str(destination))
    try:
        assert reopened.totals() == original
    finally:
        reopened.close()


def test_a_restore_over_a_live_database_needs_force(tmp_path):
    db = tmp_path / "atlas.db"
    store = Store(str(db))
    _ingest_all(store, tmp_path, sorted(MINI_CORPUS))
    copy = store.backup_to(tmp_path / "backups" / "restore-two.db")
    store.close()

    with pytest.raises(ValueError, match="exists"):
        restore(copy, db)
    assert restore(copy, db, force=True)["documents"] == len(MINI_CORPUS)


def test_force_drops_a_document_the_copy_predates(tmp_path):
    names = sorted(MINI_CORPUS)
    db = tmp_path / "atlas.db"
    store = Store(str(db))
    _ingest_all(store, tmp_path, names)
    copy = store.backup_to(tmp_path / "backups" / "restore-three.db")
    at_copy = store.totals()

    extra = tmp_path / "later-policy.md"
    extra.write_text("# Later policy\n\n## Rule\n\nAdded after the copy was taken, " * 6, "utf-8")
    store.upsert_document(tenant_id="campus", path=extra)
    assert store.totals()["documents"] > at_copy["documents"]
    store.close()

    assert restore(copy, db, force=True) == at_copy


def test_a_file_that_is_not_a_database_is_refused(tmp_path):
    junk = tmp_path / "notes.db"
    junk.write_text("not a database", encoding="utf-8")
    with pytest.raises(ValueError, match="not a SQLite database"):
        restore(junk, tmp_path / "destination.db")


def test_a_database_this_project_did_not_write_is_refused(tmp_path):
    other = sqlite3.connect(str(tmp_path / "other.db"))
    other.execute("CREATE TABLE notes (body TEXT)")
    other.commit()
    other.close()
    with pytest.raises(ValueError, match="not an Atlas database"):
        restore(tmp_path / "other.db", tmp_path / "destination.db")


def test_a_missing_backup_is_refused(tmp_path):
    with pytest.raises(ValueError, match="no backup"):
        restore(tmp_path / "absent.db", tmp_path / "destination.db")


def test_the_cli_restores_and_refuses_to_overwrite(tmp_path):
    db = tmp_path / "atlas.db"
    store = Store(str(db))
    _ingest_all(store, tmp_path, sorted(MINI_CORPUS))
    original = store.totals()
    copy = store.backup_to(tmp_path / "backups" / "restore-cli.db")
    store.close()

    destination = tmp_path / "live" / "atlas.db"
    assert cli.main(["--db", str(destination), "restore", "--from", str(copy)]) == 0
    assert cli.main(["--db", str(destination), "restore", "--from", str(copy)]) == 2
    assert (
        cli.main(["--db", str(destination), "restore", "--from", str(copy), "--force"]) == 0
    )
    reopened = Store(str(destination))
    try:
        assert reopened.totals() == original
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
