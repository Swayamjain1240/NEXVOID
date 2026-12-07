"""Operator interface (ATL-SwDD-001 s.2): ingest corpus, ask, report stats.

The only entry point allowed to print - stdout here is the product, not a debug
channel (ATL-SwDD-001 s.8 forbids prints elsewhere). Split so each file keeps one
responsibility inside the 200-line ceiling: this module parses the command line and
dispatches it, `cli_writes.py` owns the writes, and `cli_ask.py` the reads.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .cli_ask import ask, stats
from .cli_writes import backup, delete, ingest, restore_command
from .config import SETTINGS
from .server import serve
from .workers import serve_workers


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "ingest":
        return ingest(args)
    if args.command == "ask":
        return ask(args)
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
        return backup(args)
    if args.command == "restore":
        return restore_command(args)
    if args.command == "delete":
        return delete(args)
    return stats(args)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="atlas", description=__doc__)
    parser.add_argument("--db", default=SETTINGS.default_db_path, help="SQLite database path")
    sub = parser.add_subparsers(dest="command", required=True)
    ingest_cmd = sub.add_parser("ingest", help="ingest markdown files")
    ingest_cmd.add_argument("path", type=Path, help="a markdown file or a directory of them")
    ingest_cmd.add_argument("--tenant", default=SETTINGS.default_tenant)
    ingest_cmd.add_argument(
        "--effective",
        default=None,
        help="date this revision takes effect (YYYY-MM-DD); a file named doc@YYYY-MM-DD.md "
        "overrides it for that file (M21)",
    )
    ask_cmd = sub.add_parser("ask", help="one cited answer, or a refusal at the gate")
    ask_cmd.add_argument("query")
    ask_cmd.add_argument("--tenant", default=SETTINGS.default_tenant)
    ask_cmd.add_argument("-k", type=int, default=5)
    ask_cmd.add_argument("--mode", default="hybrid", choices=("sparse", "dense", "hybrid"))
    ask_cmd.add_argument(
        "--as-of",
        default="",
        dest="as_of",
        help="answer against the revisions in force on this date (YYYY-MM-DD, M21)",
    )
    ask_cmd.add_argument("--raw", action="store_true", help="list retrieved passages instead")
    delete_cmd = sub.add_parser(
        "delete", help="remove one document and every revision of it (M39)"
    )
    # both are required: a deletion is the one write where landing in the default tenant
    # by omission is a mistake nobody notices until a reader asks the wrong corpus
    delete_cmd.add_argument("--tenant", required=True)
    delete_cmd.add_argument("--doc", dest="doc_id", required=True, help="the document id")
    stats_cmd = sub.add_parser("stats", help="document and chunk counts")
    stats_cmd.add_argument("--tenant", default=SETTINGS.default_tenant)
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


if __name__ == "__main__":
    sys.exit(main())
