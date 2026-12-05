"""Operator interface (ATL-SwDD-001 s.2): ingest corpus, ask, report stats.

The only module allowed to print - stdout here is the product, not a debug
channel (ATL-SwDD-001 s.8 forbids prints elsewhere).
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from .answer import answer_query
from .config import SETTINGS
from .retrieval import HybridIndex
from .server import serve
from .store import Store, restore
from .workers import serve_workers


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "ingest":
        return _ingest(args)
    if args.command == "ask":
        return _ask(args)
    if args.command == "serve":
        if args.workers > 1:
            return serve_workers(
                db=args.db,
                host=args.host or SETTINGS.serve_host,
                port=args.port or SETTINGS.serve_port,
                workers=args.workers,
            )
        return serve(db=args.db, host=args.host, port=args.port)
    if args.command == "backup":
        return _backup(args)
    if args.command == "restore":
        return _restore(args)
    if args.command == "delete":
        return _delete(args)
    return _stats(args)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="atlas", description=__doc__)
    parser.add_argument("--db", default=SETTINGS.default_db_path, help="SQLite database path")
    sub = parser.add_subparsers(dest="command", required=True)
    ingest = sub.add_parser("ingest", help="ingest markdown files")
    ingest.add_argument("path", type=Path, help="a markdown file or a directory of them")
    ingest.add_argument("--tenant", default=SETTINGS.default_tenant)
    ingest.add_argument(
        "--effective",
        default=None,
        help="date this revision takes effect (YYYY-MM-DD); a file named doc@YYYY-MM-DD.md "
        "overrides it for that file (M21)",
    )
    ask = sub.add_parser("ask", help="one cited answer, or a refusal at the gate")
    ask.add_argument("query")
    ask.add_argument("--tenant", default=SETTINGS.default_tenant)
    ask.add_argument("-k", type=int, default=5)
    ask.add_argument("--mode", default="hybrid", choices=("sparse", "dense", "hybrid"))
    ask.add_argument(
        "--as-of",
        default="",
        dest="as_of",
        help="answer against the revisions in force on this date (YYYY-MM-DD, M21)",
    )
    ask.add_argument("--raw", action="store_true", help="list retrieved passages instead")
    delete_cmd = sub.add_parser(
        "delete", help="remove one document and every revision of it (M39)"
    )
    # both are required: a deletion is the one write where landing in the default tenant
    # by omission is a mistake nobody notices until a reader asks the wrong corpus
    delete_cmd.add_argument("--tenant", required=True)
    delete_cmd.add_argument("--doc", dest="doc_id", required=True, help="the document id")
    stats = sub.add_parser("stats", help="document and chunk counts")
    stats.add_argument("--tenant", default=SETTINGS.default_tenant)
    serve_cmd = sub.add_parser("serve", help="run the /v1/ask JSON API (stdio/jobs, no containers)")
    serve_cmd.add_argument("--host", default=None)
    serve_cmd.add_argument("--port", type=int, default=None)
    serve_cmd.add_argument(
        "--workers",
        type=int,
        default=1,
        help="worker processes sharing one port (M24); metrics are per worker",
    )
    backup_cmd = sub.add_parser("backup", help="one consistent copy of the database, and rotate")
    backup_cmd.add_argument("--out", type=Path, default=Path("data/backups"))
    backup_cmd.add_argument("--keep", type=int, default=7, help="copies to keep, newest first")
    restore_cmd = sub.add_parser(
        "restore", help="put a backup back in place (--db is the destination), and verify it"
    )
    restore_cmd.add_argument("--from", dest="source", type=Path, required=True)
    restore_cmd.add_argument(
        "--force", action="store_true", help="replace a database that is already there"
    )
    return parser


def _backup(args: argparse.Namespace) -> int:
    """One consistent copy, then keep the newest `--keep` copies (M36, L9).

    The copy goes through SQLite's backup API, so it is consistent while a serving process
    reads and another ingests (a `cp` is not). What it does not do is restore, and no
    schedule takes the copy: both are manual, and `docs/17-limitations.md` says so.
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


def _restore(args: argparse.Namespace) -> int:
    """Put a copy back, or say exactly why not (M36, L9).

    The destination is the global `--db`, so a restore is `atlas --db data/atlas.db restore
    --from data/backups/atlas-<stamp>.db`. Replacing an existing database needs `--force`, and
    the counts printed are read back out of the restored file rather than assumed.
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


def _delete(args: argparse.Namespace) -> int:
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


def _ingest(args: argparse.Namespace) -> int:
    sources = _markdown_files(args.path)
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
            doc_id, effective = _revision_of(path)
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


def _markdown_files(path: Path) -> list[Path]:
    files = sorted(path.iterdir()) if path.is_dir() else [path]
    return [item for item in files if item.is_file() and item.suffix in (".md", ".markdown")]


def _revision_of(path: Path) -> tuple[str | None, str | None]:
    """(doc_id, effective) from `name@YYYY-MM-DD.md`; (None, None) for an ordinary file."""
    stem, _, stamp = path.stem.partition("@")
    return (stem, stamp) if stamp else (None, None)


def _ask(args: argparse.Namespace) -> int:
    store = Store(args.db)
    try:
        if args.raw:
            _ask_raw(args, store)
            return 0
        answer = answer_query(
            HybridIndex(store),
            args.query,
            tenant_id=args.tenant,
            mode=args.mode,
            as_of=args.as_of,
        )
    finally:
        store.close()
    if answer.refused:
        print("REFUSED - no grounded answer; citations withheld "
              f"(confidence={answer.confidence:.2f}, theta={SETTINGS.theta:.2f}, "
              f"reason={answer.refusal_reason or 'unspecified'})")
        if answer.effective_from:
            print(f"this rule is not in force on {answer.as_of}; "
                  f"the revision that answers it took effect {answer.effective_from}")
        return 0
    print(answer.text)
    for citation in answer.citations:
        print(f"\n[citation] {citation.title} - {citation.section} ({citation.doc_id})")
    print(f"confidence={answer.confidence:.2f} mode={answer.mode} "
          f"timings={answer.timings_ms}")
    return 0


def _ask_raw(args: argparse.Namespace, store: Store) -> None:
    """Passage listing mode: retrieval debugging, unchanged from M2/M3 behaviour."""
    index = HybridIndex(store)
    passages = index.search(args.query, tenant_id=args.tenant, k=args.k, mode=args.mode)
    if not passages:
        print("no passages")
        return
    print(f"mode={args.mode} k={args.k} tenant={args.tenant!r}\n")
    for passage in passages:
        print(f"[{passage.rank}] score={passage.score:+.4f} "
              f"{passage.title} -- {passage.section}")
        snippet = " ".join(passage.text.split())[:120]
        print(f"      {snippet}{'...' if len(passage.text) > 120 else ''}")


def _stats(args: argparse.Namespace) -> int:
    store = Store(args.db)
    try:
        counts = store.stats(tenant_id=args.tenant)
    finally:
        store.close()
    print(f"tenant={args.tenant!r} documents={counts['documents']} chunks={counts['chunks']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
