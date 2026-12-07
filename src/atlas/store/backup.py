"""A consistent copy of the database, taken through SQLite (M36, L9).

Split out of `store.py` so each file keeps one responsibility inside the 200-line
ceiling. A `cp` of a live SQLite file can copy a page an ingest is half way through
writing; `Connection.backup` copies page by page on the connection's own lock, so a
serving process can take the copy while another process appends. Restoring is the
other direction, in `restore.py`.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path


class Backup:
    """Mixed into `Store`: the one direction of a copy, ready to be restored."""

    def backup_to(self, path: str | Path) -> Path:
        """A consistent copy of the database, taken through SQLite (M36, L9).

        A `cp` of a live SQLite file can copy a page an ingest is half way through writing.
        `Connection.backup` copies page by page on the connection's own lock, so a serving
        process can take the copy while another process appends - the copy is the database as
        of one point in its WAL. What this does not do is restore: that is a manual copy back.
        """
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        target = sqlite3.connect(str(destination))
        try:
            self._conn.backup(target)
        finally:
            target.close()
        return destination
