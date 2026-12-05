"""Reclaiming the rows a deletion or a re-ingest leaves (L21, M45).

A deletion and a re-ingest keep their old slots, postings and vector rows in the view
until the next rebuild (M39, M43): that is what a tombstone trades for the time of the
write. `HybridIndex.compact` is that rebuild, performed for one tenant and swapped in
like a growth, and this prices it - how many rows are dead, what they hold, and how long
reclaiming them takes.

The dead rows are made the way the write path makes them: a share of the documents is
deleted in the store and the same share is re-ingested at its unchanged effective date.
One `refresh()` then tombstones all of them, as the reload thread would. A re-ingest
only has dead rows at a *synthetic* level, where every document has the same sections,
so the same chunk ids come back with different text. At 34 chunks the re-ingested
document is a real one, so its chunk count changes and the old ids are missing instead -
still tombstones, but the row counts are not the synthetic ones.

Only vector rows are weighed. The token sets, posting lists and document lengths are
held too, but they are under 0.1 MB beside the matrix (L23), so they would disappear
into this measurement's noise.

Run:  python -m bench.compact
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from atlas.config import SETTINGS  # noqa: E402
from atlas.retrieval import HybridIndex  # noqa: E402
from atlas.store import Store  # noqa: E402
from bench.scale import LEVELS, QUERIES, grow, synthetic_doc  # noqa: E402
from bench.sweep import build_database  # noqa: E402
from eval.run_eval import RESULTS, provenance  # noqa: E402

TENANT = SETTINGS.default_tenant
# one document in ten on each side: deleted, and re-ingested at its unchanged date
DEAD_SHARE = 10
REINGEST_SEED = 1_000_000


def deaden(store: Store, folder: Path, doc_ids: list[str]) -> tuple[int, int, int, int]:
    """Delete and re-ingest `doc_ids` at their unchanged date; return (deleted, reingested,
    removed chunks, written chunks)."""
    count = max(1, len(doc_ids) // DEAD_SHARE)
    deleted, reingested = doc_ids[:count], doc_ids[count : 2 * count]
    removed = 0
    for doc_id in deleted:
        removed += store.delete_document(tenant_id=TENANT, doc_id=doc_id)
    written = 0
    for number, doc_id in enumerate(reingested):
        path = folder / f"compact-{doc_id}.md"
        path.write_text(synthetic_doc(REINGEST_SEED + number), encoding="utf-8")
        written += store.upsert_document(tenant_id=TENANT, path=path, doc_id=doc_id)
    return len(deleted), len(reingested), removed, written


def _live(view) -> int:
    return len(view._live) if view._live is not None else len(view._chunks)


def measure(target: int, folder: Path) -> dict:
    """One level: build, read, tombstone a share, then compact and weigh what came back."""
    db = folder / f"compact-{target}.db"
    if target == LEVELS[0]:
        build_database(db)  # the real corpus
    else:
        writer = Store(db)
        try:
            documents = 0
            while writer.stats(tenant_id=TENANT)["chunks"] < target:
                batch = 1 if documents == 0 else 50
                grow(writer, folder, documents, batch)
                documents += batch
        finally:
            writer.close()
    store = Store(db)
    try:
        counts = store.stats(tenant_id=TENANT)
        documents, chunks = counts["documents"], counts["chunks"]
        doc_ids = sorted({chunk.doc_id for chunk in store.list_chunks(tenant_id=TENANT)})
        index = HybridIndex(store)
        index.search(QUERIES[0], tenant_id=TENANT, k=5)  # build the view
        before = index.view(TENANT)
        before_mb = before._matrix.nbytes / 1e6

        deleted, reingested, removed, written = deaden(store, folder, doc_ids)
        mode = index.refresh(TENANT)  # what the reload thread would do, once
        held = index.view(TENANT)
        dead_rows = len(held._chunks) - _live(held)
        held_mb = held._matrix.nbytes / 1e6

        started = time.perf_counter()
        compact_mode = index.compact(TENANT)
        compact_ms = (time.perf_counter() - started) * 1000.0
        compacted = index.view(TENANT)
        after_mb = compacted._matrix.nbytes / 1e6
        reclaimed_mb = held_mb - after_mb
        leftovers = len(compacted._chunks) - _live(compacted)
    finally:
        store.close()
    return {
        "target": target,
        "chunks": chunks,
        "documents": documents,
        "deleted_documents": deleted,
        "reingested_documents": reingested,
        "removed_chunks": removed,
        "written_chunks": written,
        "refresh_mode": mode,
        "dead_rows": dead_rows,
        "held_rows": len(held._chunks),
        "live_rows": _live(held),
        "dead_share": round(dead_rows / len(held._chunks), 4) if held._chunks else 0.0,
        "view_mb_before": round(before_mb, 2),
        "view_mb_held": round(held_mb, 2),
        "view_mb_after": round(after_mb, 2),
        "reclaimed_mb": round(reclaimed_mb, 2),
        "reclaim_mb_per_s": round(reclaimed_mb / max(compact_ms, 0.01) * 1000.0, 3),
        "compact_ms": round(compact_ms, 2),
        "compact_mode": compact_mode,
        "leftover_rows": leftovers,
    }


def render(rows: list[dict], commit: str) -> list[str]:
    last = rows[-1]
    per_doc = last["reclaimed_mb"] * 1e6 / max(
        last["deleted_documents"] + last["reingested_documents"], 1
    )
    lines = [
        "# Reclaiming the tombstones a write leaves (L21, M45)",
        "",
        f"Command: `python -m bench.compact` · commit `{commit}` · "
        f"platform: {provenance()['platform']}",
        "",
        "At each level one document in ten is deleted and one in ten is re-ingested at "
        "its unchanged effective date, one `refresh()` tombstones both, and "
        "`HybridIndex.compact` then rebuilds the tenant's view and swaps it in. Only the "
        "vector rows are weighed: the token sets, posting lists and document lengths are "
        "held too, but they are under 0.1 MB beside the matrix (L23).",
        "",
        "| chunks | documents | deleted | re-ingested | dead rows | held MB | compact ms "
        "| after MB | reclaimed MB | MB/s |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {row['chunks']} | {row['documents']} | {row['deleted_documents']} "
        f"| {row['reingested_documents']} | {row['dead_rows']} | {row['view_mb_held']:.2f} "
        f"| {row['compact_ms']:.1f} | {row['view_mb_after']:.2f} "
        f"| {row['reclaimed_mb']:.2f} | {row['reclaim_mb_per_s']:.2f} |"
        for row in rows
    ]
    lines += [
        "",
        "## Interpretation",
        "",
        f"- **Compaction costs what the rebuild costs.** The last level spent "
        f"**{last['compact_ms']:.0f} ms** to rebuild **{last['live_rows']}** live rows, the "
        "cold start's work, because it is the same build: this is a rebuild performed for "
        "one tenant, not a new mechanism. It reclaimed "
        f"**{last['reclaimed_mb']:.2f} MB** at **{last['reclaim_mb_per_s']:.2f} MB/s**.",
        f"- **What a write leaves.** The {last['dead_rows']} dead rows are "
        f"**{last['dead_share'] * 100.0:.0f}%** of the rows the view held, and they come "
        f"from {last['deleted_documents']} deletions and {last['reingested_documents']} "
        f"re-ingests: **{per_doc / 1000.0:.1f} KB** of vector rows per document, against "
        "the 242 ms a re-ingest and 226 ms a deletion cost at this size "
        "(`results/scale-m43.md`). Nothing reclaims them until this rebuild, so a long-lived "
        "view only grows in memory - the trade L21 records.",
        "- **The swap is the growth's.** `compact` builds a new view and assigns it, so a "
        "request that already holds the old one finishes against it; no request path calls "
        "it, and nothing schedules it. What it does not touch is the answer cache, whose key "
        "already carries the corpus fingerprint (M39).",
        f"- **The shape of the trade.** Reclaiming is paid for in rebuild time, not request "
        f"time: {last['compact_ms'] / 1000.0:.1f} s at {last['chunks']} chunks buys back "
        f"{last['reclaimed_mb']:.1f} MB, which is the memory a view grows by while writes "
        "keep landing. A schedule that compacts more often pays that rebuild more often, so "
        "the useful schedule is set by how fast the tombstones accumulate, not by the clock.",
        "",
        "- At 34 chunks the re-ingested document is a real one, so its chunk count changes "
        "and the old ids are missing instead of re-ingested: the tombstones are the same "
        "kind, the row counts are not the synthetic three. `results/compact.md` says so in its "
        "own row rather than smoothing it over.",
        "",
        "- The synthetic levels are generated text over a 300-word vocabulary: good for "
        "weighing rows, meaningless for answer quality (L10).",
        "",
    ]
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="the rebuild that reclaims a tenant's tombstones, priced"
    )
    parser.add_argument(
        "--out",
        default="compact",
        help="report stem under results/ (default compact); pass a new one to keep a "
        "committed report in place",
    )
    args = parser.parse_args(argv)
    folder = Path(tempfile.mkdtemp())
    rows = [measure(target, folder) for target in LEVELS]
    provenance_block = provenance()
    payload = {"provenance": provenance_block, "rows": rows, "dead_share": DEAD_SHARE}
    payload["notes"] = render(rows, provenance_block["commit"])
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{args.out}.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8"
    )
    (RESULTS / f"{args.out}.md").write_text(
        "\n".join(payload["notes"]) + "\n", encoding="utf-8"
    )
    for row in rows:
        print(
            f"  {row['chunks']:>6} chunks: {row['dead_rows']} dead of "
            f"{row['held_rows']} held · compact {row['compact_ms']:.1f} ms · reclaimed "
            f"{row['reclaimed_mb']:.2f} MB ({row['refresh_mode']}, "
            f"{row['compact_mode']}, {row['leftover_rows']} left)"
        )
    print(f"written: results/{args.out}.md, results/{args.out}.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
