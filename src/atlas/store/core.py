"""`Store`: the only module that touches SQLite; every method is tenant-scoped by hand.

The writes, reads and backup live beside it in their own files, and this class mixes
them in - one responsibility per file, and one connection per process (ATL-SwDD-001
s.2). M26 turns on WAL so an ingest in another process can run while this one serves.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from ..config import SETTINGS, Settings
from ..schema import SCHEMA, migrate
from .backup import Backup
from .reads import Reads
from .writes import Writes


class Store(Writes, Reads, Backup):
    """The store's reads, writes and copy, behind one connection and one lock."""

    def __init__(self, path: str | Path, *, settings: Settings = SETTINGS) -> None:
        self._settings = settings
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._path), check_same_thread=False)
        self._conn.executescript(SCHEMA)
        migrate(self._conn)
        # M26: WAL lets an ingest (a writer, usually another process) run while this process
        # serves reads. Without it a write takes the whole database lock and a query waits.
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()
