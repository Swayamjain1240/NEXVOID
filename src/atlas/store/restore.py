"""Restoring a copy, and proving it by reopening (M36, L9).

Split out of `store.py` so each file keeps one responsibility inside the 200-line
ceiling: `backup.py` takes the copy, and this module puts one back. Three refusals,
each a way a restore goes wrong: a file that is not a database this project wrote,
one that fails SQLite's own integrity check, and a destination that already exists.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .core import Store


def restore(source: str | Path, destination: str | Path, *, force: bool = False) -> dict[str, int]:
    """Put a copy back in place, and prove it by reopening (M36, L9).

    Three refusals, each a way a restore goes wrong: a file that is not a database this project
    wrote (no `documents` table), one that fails SQLite's own integrity check, and a destination
    that already exists unless `force` - replacing the live database is a deliberate act, not a
    default. `-wal` and `-shm` beside the destination are removed with it: a WAL from the
    database being replaced must not replay over the restored pages.

    The copy goes through the same `Connection.backup` the writer uses in the other direction, so
    a restore cannot copy a page an ingest is half way through writing.
    """
    origin_path = Path(source)
    target_path = Path(destination)
    if not origin_path.is_file():
        raise ValueError(f"no backup at {origin_path}")
    try:
        check = sqlite3.connect(f"file:{origin_path.as_posix()}?mode=ro", uri=True)
    except sqlite3.Error as error:
        raise ValueError(f"{origin_path} is not a SQLite database") from error
    try:
        try:
            integrity = check.execute("PRAGMA integrity_check").fetchone()
            tables = {row[0] for row in check.execute("SELECT name FROM sqlite_master")}
        except sqlite3.DatabaseError as error:
            raise ValueError(f"{origin_path} is not a SQLite database") from error
        if not integrity or integrity[0] != "ok":
            raise ValueError(f"{origin_path} fails SQLite's integrity check")
        if "documents" not in tables or "chunks" not in tables:
            raise ValueError(f"{origin_path} is not an Atlas database")
        if target_path.exists() and not force:
            raise ValueError(f"{target_path} exists; pass --force to replace it")
        for suffix in ("-wal", "-shm"):
            stale = target_path.with_name(target_path.name + suffix)
            if stale.exists():
                stale.unlink()
        if target_path.exists():
            target_path.unlink()
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target = sqlite3.connect(str(target_path))
        try:
            check.backup(target)
        finally:
            target.close()
    finally:
        check.close()
    restored = Store(str(target_path))
    try:
        return restored.totals()
    finally:
        restored.close()
