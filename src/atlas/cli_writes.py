"""The CLI's writes: ingest, delete, backup and restore (M21, M36, M39).

Split out of `cli.py` so each file keeps one responsibility inside the 200-line
ceiling: `cli.py` parses and dispatches, and this module owns what writes.
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from .store import Store, restore


def backup(args) -> int:
    """One consistent copy, then keep the newest `--keep` copies (M36, L9).

    The copy goes through SQLite's backup API, so it is consistent while a serving
    process reads and another ingests (a `cp` is not). What it does not do is restore, and
    no schedule takes the copy: both are manual, and `docs/17-limitations.md` says so.
    """
    store = Store(args.db)
    try:
        args.out.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        destination = store.backup_to(args.out / f"atlas-{stamp}.db")
    finally:
        store.close()
    keep = max(args.keep, 1)
    copies = sorted(args.out.glob("atlas-*.db"), key=lambda path: path.name, reverse=True)
    for stale in copies[keep:]:
        stale.unlink()
    kept = min(len(copies), keep)
    print(
        f"[atlas] backup {destination} ({destination.stat().st_size} bytes); "
        f"kept {kept} of {len(copies)} in {args.out}"
    )
    return 0


def restore_command(args) -> int:
    """Put a copy back, or say exactly why not (M36, L9).

    The destination is the global `--db`, so a restore is `atlas --db data/atlas.db restore
    --from data/backups/atlas-<stamp>.db`. Replacing an existing database needs `--force`,
    and the counts printed are read back out of the restored file rather than assumed.
    """
    try:
        counts = restore(args.source, args.db, force=args.force)
    except ValueError as error:
        print(f"[atlas] restore refused: {error}", file=sys.stderr)
        return 2
    print(
        f"[atlas] restored {args.db} from {args.source}: "
        f"{counts['documents']} documents, {counts['chunks']} chunks"
    )
    return 0


def delete(args) -> int:
    """Reach M39's tombstone from the shell: `atlas delete --tenant T --doc D`.

    This is the same `Store.delete_document` the bench prices at 215 ms against a
    12,452 ms rebuild, so a document can be withdrawn without Python and without
    rebuilding the view. A document that is not there deletes nothing and says so on
    stdout; that is why repeating the command is not an error (M39, L21).
    """
    store = Store(args.db)
    try:
        removed = store.delete_document(tenant_id=args.tenant, doc_id=args.doc_id)
    finally:
        store.close()
    if not removed:
        print(f"no document {args.doc_id!r} in tenant {args.tenant!r}; nothing deleted")
        return 0
    print(
        f"deleted {args.doc_id!r} from tenant {args.tenant!r}: {removed} chunks "
        "across every revision"
    )
    return 0


def ingest(args) -> int:
    sources = markdown_files(args.path)
    if not sources:
        print(f"no markdown files found under {args.path}", file=sys.stderr)
        return 1
    store = Store(args.db)
    try:
        written = 0
        for path in sources:
            # `attendance-policy@2025-01-01.md` is a revision of an existing document, not a
            # new one: the filename carries the date so a corpus directory can hold its own
            # history (M21). Anything without an `@` ingests the way it always did.
            doc_id, effective = revision_of(path)
            written += store.upsert_document(
                tenant_id=args.tenant,
                path=path,
                effective=effective or args.effective,
                doc_id=doc_id,
            )
    finally:
        store.close()
    print(f"ingested {written} new chunks from {len(sources)} files "
          f"into tenant {args.tenant!r}")
    return 0


def markdown_files(path: Path) -> list[Path]:
    files = sorted(path.iterdir()) if path.is_dir() else [path]
    return [item for item in files if item.is_file() and item.suffix in (".md", ".markdown")]


def revision_of(path: Path) -> tuple[str | None, str | None]:
    """(doc_id, effective) from `name@YYYY-MM-DD.md`; (None, None) for an ordinary file."""
    stem, _, stamp = path.stem.partition("@")
    return (stem, stamp) if stamp else (None, None)
