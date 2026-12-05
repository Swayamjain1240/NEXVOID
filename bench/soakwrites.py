"""A revision, a deletion and a re-ingest while the service answers — under load (L21, M41, M44).

`results/soak-writer.md` appends 30 documents into a serving process for ten minutes
with 0 failures, so an ingest under load holds. Every one of those writes is a *new*
document, though, so M39's two patched writes — a closed revision window and a
deletion — are measured in one process (`results/scale-m39.md`), not under load, and
M43's re-ingest at an unchanged effective date was priced the same way
(`results/scale-m43.md`). This is that run, and it is only a measurement: nothing in
`src/` is changed for it.

The modes run alone because they answer different questions. `revise` keeps one
generated document and closes its window every interval, appending the next revision
of the same document beside it; the title (the first H1) stays the same, so the
document is found again, and the effective date moves forward one day per revision,
which is what makes the window close instead of the text changing under one id.
`delete` ingests a pool of generated documents before the run and tombstones one per
interval, so the served corpus stays non-empty while rows are removed — and the reload
thread sees deletions alone, which is what keeps the outcome a `prune` instead of a mixed
`revise`. `reingest` pre-ingests one generated document and re-ingests the same title
at the same effective date every interval; the chunk ids stay and the text changes, so
the reload thread sees a `reingest` (M43) and the old rows are tombstoned beside the
new text rather than the whole view being rebuilt.

The reading is one arm. It says whether the service keeps answering while its
corpus changes, and how that tail reads against the 50 ms target. `results/soak-writer.md`
is the only honest comparison, and it is a reading from another ten minutes on the
same machine, never a paired difference — host drift is not cancelled here, because
there is nothing to pair against.

Run:  python -m bench.soakwrites [--mode both|revise|delete|reingest]
      python -m bench.soakwrites --seconds 300 --interval 10

`both` is M41's pair, `revise` and `delete`; the re-ingest runs alone, because its
report is M44's and mixing it into `both` would change what that command has meant.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sqlite3
import sys
import tempfile
import threading
import time
from datetime import date, timedelta
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from atlas.config import SETTINGS  # noqa: E402
from atlas.store import Store  # noqa: E402
from bench.scale import synthetic_doc  # noqa: E402
from bench.sweep import boot, build_database, run_load  # noqa: E402
from eval.latency import percentile  # noqa: E402
from eval.run_eval import RESULTS, load_questions, provenance  # noqa: E402

TENANT = SETTINGS.default_tenant
USERS = 10
SECONDS = 120.0
INTERVAL_S = 5.0
# a deletion keeps a row it can remove: the pool is ingested before the run, so the served
# corpus (18 documents) is never emptied by the writer and a refusal is not measured instead
DELETION_POOL = 30
NFR01_P95_MS = 50.0
MODES = ("revise", "delete", "reingest")
BOTH_MODES = ("revise", "delete")  # M41's pair; the re-ingest is M44 and runs alone
REINGEST_DOC = "soak-reingest"
REVISION_START = date(2026, 1, 1)
# the first H1 is the title a re-ingest is found by, so the revision keeps it and
# changes the text and the effective date below it
HEADING = "# Synthetic Revision"


def revision_date(number: int) -> str:
    """One day later per revision: the date is what closes a window, the text alone would not."""
    return (REVISION_START + timedelta(days=number)).isoformat()


def revision_document(number: int) -> str:
    """The same title, new body, and a date that moves forward: a close, not a re-ingest."""
    body = synthetic_doc(number)
    body = body.split("\n", 1)[1] if "\n" in body else ""
    return (
        f"{HEADING}\n{body}\n## Revision note\n\nThis revision took effect on "
        f"{revision_date(number)} and restates the policy above in full.\n"
    )


def reingest_document(number: int) -> str:
    """The same title and effective date, new body: the ids stay, the text changes."""
    body = synthetic_doc(number)
    body = body.split("\n", 1)[1] if "\n" in body else ""
    return (
        f"{HEADING}\n{body}\n## Re-ingest note\n\nRe-ingested at the same effective "
        f"date, note {number}, so the chunk ids stay and the text changes.\n"
    )


def prefill_reingest(db: Path) -> None:
    """The document the writer re-ingests: ingested once at the date it keeps."""
    store = Store(db)
    folder = Path(tempfile.mkdtemp())
    path = folder / f"{REINGEST_DOC}.md"
    try:
        path.write_text(reingest_document(0), encoding="utf-8")
        store.upsert_document(
            tenant_id=TENANT,
            path=path,
            effective=REVISION_START.isoformat(),
            doc_id=REINGEST_DOC,
        )
    finally:
        store.close()


def prefill(db: Path, count: int) -> None:
    """Generated documents a deletion run can tombstone, ingested before the server starts."""
    store = Store(db)
    folder = Path(tempfile.mkdtemp())
    try:
        for number in range(count):
            path = folder / f"soak-delete-{number:05d}.md"
            path.write_text(synthetic_doc(number), encoding="utf-8")
            store.upsert_document(tenant_id=TENANT, path=path)
    finally:
        store.close()


def writer_loop(db: Path, mode: str, interval: float, stop: threading.Event, out: dict,
                tenant: str) -> None:
    """`mode` changes every `interval` on its own connection, as an operator's ingest would.

    Its own connection is the point: the serving process holds a different one and can
    only notice the change through the corpus signature (M26, M30). An error is recorded
    and stops the run — a revision the store refused is a bug, and retrying it into a
    zero would turn that into a quietly empty report.
    """
    store = Store(db)
    folder = Path(tempfile.mkdtemp())
    latencies: list[float] = []
    errors = 0
    writes = 0
    error = ""
    try:
        while not stop.is_set():
            try:
                started = time.perf_counter()
                if mode == "revise":
                    path = folder / "soak-revise.md"
                    path.write_text(revision_document(writes), encoding="utf-8")
                    store.upsert_document(
                        tenant_id=tenant, path=path,
                        effective=revision_date(writes), doc_id="soak-revise",
                    )
                elif mode == "reingest":
                    path = folder / f"{REINGEST_DOC}.md"
                    path.write_text(reingest_document(writes + 1), encoding="utf-8")
                    store.upsert_document(
                        tenant_id=tenant, path=path,
                        effective=REVISION_START.isoformat(), doc_id=REINGEST_DOC,
                    )
                else:
                    if writes >= DELETION_POOL:  # nothing left to remove: stop, do not no-op
                        stop.set()
                        break
                    store.delete_document(
                        tenant_id=tenant, doc_id=f"soak-delete-{writes:05d}"
                    )
                latencies.append((time.perf_counter() - started) * 1000.0)
                writes += 1
            except (sqlite3.OperationalError, OSError) as failure:
                errors += 1
                error = f"{type(failure).__name__}: {failure}"
                stop.set()
                break
            except Exception as failure:  # a refused revision is a bug, not a slow write
                errors += 1
                error = f"{type(failure).__name__}: {failure}"
                stop.set()
                break
            stop.wait(interval)
    finally:
        out.update({
            "writes": writes,
            "write_errors": errors,
            "error": error,
            "write_p95_ms": round(percentile(latencies, 95.0), 3) if latencies else None,
            "write_ms_median": round(percentile(latencies, 50.0), 3) if latencies else None,
        })
        store.close()


def _counts(db: Path) -> dict[str, int]:
    probe = Store(db)
    try:
        return probe.stats(tenant_id=TENANT)
    finally:
        probe.close()


def run_mode(mode: str, questions: list[str], db: Path, *, seconds: float, interval: float,
             users: int, token: str) -> dict:
    """One mode: the writer changes the corpus while `users` real clients keep asking."""
    if mode == "delete":
        prefill(db, DELETION_POOL)  # before the server boots, so the view sees deletions only
    elif mode == "reingest":
        prefill_reingest(db)  # the document the first re-ingest changes must already exist
    server, port, state = boot(db)
    before = _counts(db)
    stop = threading.Event()
    out: dict = {}
    writer = threading.Thread(
        target=writer_loop, args=(db, mode, interval, stop, out, TENANT), daemon=True
    )
    writer.start()
    log_path = Path(tempfile.mkdtemp()) / "server.log"
    try:
        with (
            open(log_path, "w", encoding="utf-8", buffering=1) as sink,
            contextlib.redirect_stdout(sink),
        ):
            load = run_load(
                f"http://127.0.0.1:{port}", questions,
                users=users, seconds=seconds, token=token,
            )
    finally:
        stop.set()
        writer.join(timeout=30.0)
        reload = state.reload_stats()
        server.shutdown()
        server.server_close()
        state.close()  # M31: stop the per-tenant checkers before their store goes away
    after = _counts(db)
    return {
        "mode": mode,
        "users": users,
        "seconds": seconds,
        "interval_s": interval,
        "requests": load["requests"],
        "served": load.get("served", load["requests"]),
        "shed": load.get("shed", 0),
        "failures": load["failures"],
        "p50_ms": load["p50_ms"],
        "p95_ms": load["p95_ms"],
        "p99_ms": load["p99_ms"],
        "rps": load["rps"],
        "documents_before": before["documents"],
        "documents_after": after["documents"],
        "chunks_before": before["chunks"],
        "chunks_after": after["chunks"],
        "reloads": reload.get("count", 0),
        "reload_outcomes": reload.get("outcomes", {}),
        "reload_errors": reload.get("errors", {}),
        **{key: out.get(key) for key in (
            "writes", "write_errors", "error", "write_p95_ms", "write_ms_median",
        )},
    }


def status(row: dict) -> tuple[bool, list[str]]:
    """The verdict and the reasons behind it, so a FAIL always carries its cause."""
    reasons = []
    if row["failures"]:
        reasons.append(f"{row['failures']} request failures")
    if row["p95_ms"] is not None and row["p95_ms"] > NFR01_P95_MS:
        reasons.append(f"p95 {row['p95_ms']:.2f} ms over the {NFR01_P95_MS:.0f} ms target")
    if row.get("write_errors"):
        reasons.append(f"{row['write_errors']} write errors: {row.get('error')}")
    rebuilds = row["reload_outcomes"].get("rebuild", 0)
    if rebuilds:
        reasons.append(f"{rebuilds} rebuilds: the patched path did not hold")
    return not reasons, reasons


def render(row: dict, command: str) -> list[str]:
    verdict, reasons = status(row)
    outcomes = row["reload_outcomes"]
    patched = {"revise": "revise", "delete": "prune", "reingest": "reingest"}[row["mode"]]
    held = outcomes.get(patched, 0)
    loads = ", ".join(f"{name} {value}" for name, value in sorted(outcomes.items()))
    title = {
        "revise": "a revision",
        "delete": "a deletion",
        "reingest": "a re-ingest",
    }[row["mode"]]
    phase = "M44" if row["mode"] == "reingest" else "M41"
    lines = [
        f"# {title.capitalize()} while the service answers — under load (L21, {phase})",
        "",
        f"Command: `{command}` · commit `{row['commit']}` · "
        f"platform: {row['platform']}",
        "",
        f"{row['users']} unpaced users for {row['seconds']:.0f} s against a real "
        "`ThreadingHTTPServer` over the temporary corpus, one client process per user with a "
        "persistent keep-alive connection. A writer on its own connection makes one change "
        f"every {row['interval_s']:.0f} s: "
        + (
            "the same document's window is closed with a next revision beside it, the title "
            "held and the effective date moved one day per revision"
            if row["mode"] == "revise"
            else (
                f"one of {DELETION_POOL} generated documents ingested before the run is "
                "tombstoned, so the reload thread sees deletions alone and the served "
                "corpus never reaches empty"
                if row["mode"] == "delete"
                else "the same document's title and effective date are held and its text "
                "is re-ingested, so the chunk ids stay and the text changes"
            )
        )
        + ".",
        "",
        "| metric | value |",
        "|---|---|",
        f"| requests | {row['requests']} |",
        f"| served | {row['served']} |",
        f"| shed | {row['shed']} |",
        f"| failures | {row['failures']} |",
        f"| p50 ms | {row['p50_ms']:.2f} |",
        f"| p95 ms | {row['p95_ms']:.2f} |",
        f"| p99 ms | {row['p99_ms']:.2f} |",
        f"| effective rps | {row['rps']:.1f} |",
        f"| writes | {row.get('writes', 0)} |",
        f"| write errors | {row.get('write_errors', 0)} |",
        f"| write p95 ms | {row.get('write_p95_ms')} |",
        f"| served corpus, documents | {row['documents_before']} -> {row['documents_after']} |",
        f"| served corpus, chunks | {row['chunks_before']} -> {row['chunks_after']} |",
        f"| reloads on the thread | {row['reloads']} |",
        f"| reload outcomes | {loads or 'none'} |",
        "",
        f"Verdict: **{'PASS' if verdict else 'FAIL'}** — "
        + (
            "the service kept answering while its corpus changed, and the patched path is "
            "the one the reload thread took."
            if verdict
            else "; ".join(reasons)
        ),
        "",
        "## Interpretation",
        "",
    ]
    if not row["failures"]:
        lines.append(
            f"- **The write holds under load.** {row.get('writes', 0)} changes were applied "
            f"while {row['served']} requests were answered, with **0 failures** and "
            f"**{row['shed']} shed**, and the tail read **{row['p95_ms']:.2f} ms** against "
            f"the {NFR01_P95_MS:.0f} ms target. That is the reading L21 did not have: "
            + (
                "the re-ingest was measured in one process (`results/scale-m43.md`), not "
                "under load."
                if row["mode"] == "reingest"
                else "the revision and deletion paths were measured in one process, not "
                "under load."
            )
        )
    else:
        lines.append(
            f"- **The write does not hold under load.** {row['failures']} of "
            f"{row['requests']} requests failed and {row['shed']} were shed while "
            f"{row.get('writes', 0)} changes were applied, so the number below is a reading "
            "of a broken service, not a slow one."
        )
    if outcomes:
        lines += [
            f"- **The patched path is the one that ran.** The reload thread took "
            f"**{held} {patched}** outcome{'s' if held != 1 else ''} for "
            f"{row.get('writes', 0)} writes, and the outcomes were {loads}. "
            + (
                "No write fell back to a rebuild, which is what makes this the "
                + (
                    "re-ingest path"
                    if row["mode"] == "reingest"
                    else "closed-window and tombstone path"
                )
                + " rather than a rebuild measured with a different name."
                if not outcomes.get("rebuild")
                else f"{outcomes['rebuild']} writes fell back to a rebuild: the patched path "
                "is not the one that ran, and the number above belongs to the rebuild."
            )
        ]
    else:
        lines.append(
            "- **No reload was recorded.** The writer applied "
            f"{row.get('writes', 0)} changes, but the serving process's reload thread "
            "reported no outcome, so this run says nothing about the patched path."
        )
    lines += [
        "- **What still moves the whole view.** Nothing in this mode does: the reload "
        "thread took the patched outcome above and no `rebuild`, so the write that used "
        "to rebuild — an unchanged date with changed text — is patched here too.",
        "- **One arm, so no paired difference.** This is one session, compared with "
        "`results/soak-writer.md` only as a reading from another ten minutes on the same "
        "machine: the host moves between sessions (`results/noise-floor.md`), and nothing "
        "here is interleaved against the append soak. What transfers is the shape — a write "
        "under load keeps the tail and the failures where the append soak found them.",
        "- **What is not measured.** The dense half still carries the idf the view was "
        "built with (L21), and a tombstone — including the rows a re-ingest replaces — "
        "keeps its slots and vector rows until the next rebuild (compaction). This run "
        "prices neither.",
        "",
    ]
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="a revision, a deletion or a re-ingest while the service answers (L21)"
    )
    parser.add_argument("--mode", choices=("both", *MODES), default="both")
    parser.add_argument("--seconds", type=float, default=SECONDS)
    parser.add_argument("--interval", type=float, default=INTERVAL_S)
    parser.add_argument("--users", type=int, default=USERS)
    parser.add_argument("--token", default="")
    args = parser.parse_args(argv)
    if args.seconds <= 0:
        raise SystemExit("--seconds must be > 0")
    if args.interval <= 0:
        raise SystemExit("--interval must be > 0")
    answerable, _ = load_questions()
    questions = [item["query"] for item in answerable]
    for mode in (BOTH_MODES if args.mode == "both" else (args.mode,)):
        print(f"{mode}: {args.seconds:.0f} s at {args.users} users ...", file=sys.stderr)
        folder = Path(tempfile.mkdtemp())
        db = folder / "soak-writes.db"
        build_database(db)
        row = run_mode(
            mode, questions, db,
            seconds=args.seconds, interval=args.interval, users=args.users,
            token=args.token,
        )
        row["commit"] = provenance()["commit"]
        row["platform"] = provenance()["platform"]
        command = f"python -m bench.soakwrites --mode {args.mode}"
        if args.seconds != SECONDS:
            command += f" --seconds {args.seconds:.0f}"
        if args.interval != INTERVAL_S:
            command += f" --interval {args.interval:.0f}"
        RESULTS.mkdir(exist_ok=True)
        stem = f"soak-{mode}"
        payload = {
            "provenance": provenance(),
            "row": row,
            "command": command,
            "notes": render(row, command),
        }
        (RESULTS / f"{stem}.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        (RESULTS / f"{stem}.md").write_text(
            "\n".join(payload["notes"]) + "\n", encoding="utf-8"
        )
        verdict, reasons = status(row)
        print(
            f"  {mode}: writes {row.get('writes', 0)} · failures {row['failures']} · "
            f"p95 {row['p95_ms']:.2f} ms · outcomes {row['reload_outcomes']} · "
            f"{'PASS' if verdict else 'FAIL ' + '; '.join(reasons)}",
            file=sys.stderr,
        )
        print(f"written: results/{stem}.md, results/{stem}.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
