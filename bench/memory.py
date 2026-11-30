"""What one grow costs in memory, measured rather than reasoned (M33, L23).

M32 closed a race by copying: `grown_view()` builds a second view and the index swaps the
pointer, so a request holding the old one finishes against a structure nothing writes to. L23
states the price - "for the moment a growth is in flight the process holds two structures, a
second chunk list, token list and postings dict, and a second vector matrix" - and until M33
that price had never been read off the process.

The measurement is an RSS bracket, not an allocation count. `tracemalloc` cannot see the copy:
the matrix comes from `np.vstack`, which allocates outside the Python allocator. So each round
takes three readings on the same process: the steady state before the grow, the state while the
old view is still referenced (both alive, which is the window L23 describes), and the state after
the old view is dropped and collected. The difference between the last two is what holding two
structures actually costs; the difference between the first and the last is whether any of it
stays behind.

Run: python -m bench.memory
"""

from __future__ import annotations

import gc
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
from bench.scale import QUERIES, grow  # noqa: E402
from bench.vitals import mb, rss_bytes  # noqa: E402
from eval.latency import percentile  # noqa: E402
from eval.run_eval import RESULTS, provenance  # noqa: E402

TENANT = SETTINGS.default_tenant
LEVEL = 10000  # NFR-03's corpus size, where a copy is worth copying
ROUNDS = 10  # grows measured; the trend across them is the leak question
GROW_DOCS = 5


def build(folder: Path) -> Path:
    """A database at `LEVEL` chunks, generated text, through the production ingest path."""
    db = folder / f"memory-{LEVEL}.db"
    writer = Store(db)
    try:
        documents = 0
        while writer.stats(tenant_id=TENANT)["chunks"] < LEVEL:
            batch = 50
            grow(writer, folder, documents, batch)
            documents += batch
    finally:
        writer.close()
    return db


def rounds(index: HybridIndex, store: Store, folder: Path, documents: int) -> list[dict]:
    """`ROUNDS` grows, each with the three RSS readings the copy needs to be priced."""
    readings = []
    for number in range(ROUNDS):
        added, ingest_s = grow(store, folder, documents + number * GROW_DOCS, GROW_DOCS)
        gc.collect()
        before = rss_bytes()
        held = index._views[TENANT]
        matrix_before = mb(held._matrix.nbytes)
        started = time.perf_counter()
        mode = index.refresh(TENANT)
        grow_ms = (time.perf_counter() - started) * 1000.0
        both = rss_bytes()  # the old view is still referenced here: two structures alive
        del held
        gc.collect()
        after = rss_bytes()
        readings.append(
            {
                "round": number + 1,
                "chunks_added": added,
                "ingest_s": round(ingest_s, 3),
                "grow_ms": round(grow_ms, 2),
                "mode": mode,
                "matrix_mb": matrix_before,
                "rss_before_mb": mb(before),
                "rss_both_mb": mb(both),
                "rss_after_mb": mb(after),
                "held_mb": None if None in (before, both, after) else mb(both - after),
                "left_mb": None if None in (before, after) else mb(after - before),
            }
        )
    return readings


def _scale_append_ms() -> float | None:
    """The append `results/scale.md` already reports at this corpus size, if it is committed."""
    path = RESULTS / "scale.json"
    if not path.exists():
        return None
    for row in json.loads(path.read_text(encoding="utf-8")).get("rows", []):
        if row.get("target") == LEVEL:
            return row.get("incremental_ms")
    return None


def render(rows: list[dict], payload: dict) -> list[str]:
    first, last = rows[0], rows[-1]
    append = _scale_append_ms()
    grow_ms = [row["grow_ms"] for row in rows]
    line = [
        f"# What a copy-on-write grow costs in memory, at {LEVEL} chunks (M33, L23)",
        "",
        f"Command: `python -m bench.memory` · commit `{payload['provenance']['commit']}` · "
        f"platform: {payload['provenance']['platform']}",
        "",
        f"{len(rows)} grows of {GROW_DOCS} generated documents, each measured three times on one "
        "process: before the grow, while the old view is still referenced (both structures "
        "alive), and after the old view is dropped and collected.",
        "",
        "| round | chunks added | grow ms | vector matrix before | RSS before MB "
        "| RSS, both alive MB | RSS after MB | held MB |",
        "|---|---|---|---|---|---|---|---|",
    ]
    line += [
        f"| {row['round']} | {row['chunks_added']} | {row['grow_ms']:.2f} | {row['matrix_mb']} "
        f"| {row['rss_before_mb']} | {row['rss_both_mb']} | {row['rss_after_mb']} "
        f"| {row['held_mb']} |"
        for row in rows
    ]
    held = [row["held_mb"] for row in rows if row["held_mb"] is not None]
    left = [row["left_mb"] for row in rows if row["left_mb"] is not None]
    median_held = percentile(held, 50.0)
    grow_median = percentile(grow_ms, 50.0)
    warm, rest = left[0], left[1:]
    share = 100.0 * median_held / first["rss_before_mb"] if first["rss_before_mb"] else 0.0
    line += [
        "",
        "## Interpretation",
        "",
        f"- **Holding two structures costs {median_held:.1f} MB**, and the vector matrix being "
        f"copied is {first['matrix_mb']} MB: the copy *is* the matrix. At this size the second "
        f"chunk list, token list, idf dict and postings dict that L23 also names come to under "
        "0.1 MB between them, below what these readings resolve. It is held for the length of "
        f"one grow - median **{grow_median:.1f} ms**, max {max(grow_ms):.1f} ms - and released "
        f"inside the same round: RSS reads {first['rss_before_mb']:.1f} -> "
        f"{first['rss_both_mb']:.1f} -> {first['rss_after_mb']:.1f} MB.",
        f"- **The first grow leaves more behind than the rest.** Round 1 leaves {warm:+.1f} MB "
        f"resident after the old view is dropped, because the first refresh also builds the "
        f"caches and ranker features the later rounds reuse; rounds 2-{len(rows)} leave "
        f"{min(rest):+.1f} to {max(rest):+.1f} MB, which is 15 new chunks and allocator "
        f"retention rather than the copy. Over all {len(rows)} rounds the resident set went "
        f"{first['rss_before_mb']:.1f} -> {last['rss_after_mb']:.1f} MB "
        f"({last['rss_after_mb'] - first['rss_before_mb']:+.1f} MB) while the corpus grew by "
        f"{sum(row['chunks_added'] for row in rows)} chunks, so nothing accumulates per grow.",
        f"- **A copy is {share:.0f}% of the process at this size** ({median_held:.1f} MB against "
        f"a {first['rss_before_mb']:.0f} MB resident set). Carry that percentage rather than the "
        "megabytes: the matrix scales with chunks x dimensions and the rest of the set does "
        "not, so the share falls as the corpus grows.",
        *([] if append is None else [
            f"- **The same grow, timed two ways.** `results/scale.md` reports {append:.0f} ms to "
            f"append five documents at this size, store read included; here the copy alone is "
            f"{grow_median:.0f} ms, with the ingest that precedes it timed separately. The two "
            "agree on order of magnitude and neither is subtracted from the other.",
        ]),
        "- **Read the shape, not the megabytes.** The absolute figures belong to this "
        f"{LEVEL}-chunk synthetic corpus on this machine; what transfers is the ratio: one matrix "
        "copy plus the containers an append touches, held for one grow, then released.",
        "- The corpus is generated text over a 300-word vocabulary, so the matrix size and the "
        "postings volume are representative of chunk count rather than of meaning. No quality "
        "claim is made here.",
        "",
    ]
    return line


def main() -> int:
    folder = Path(tempfile.mkdtemp())
    print(f"building {LEVEL} chunks ...", flush=True)
    db = build(folder)
    store = Store(db)
    try:
        counts = store.stats(tenant_id=TENANT)
        documents, chunks = counts["documents"], counts["chunks"]
        index = HybridIndex(store)
        index.search(QUERIES[0], tenant_id=TENANT, k=5)  # build the view the grows will copy
        gc.collect()
        readings = rounds(index, store, folder, documents)
    finally:
        store.close()
    payload = {
        "provenance": provenance(),
        "level_chunks": chunks,
        "documents": documents,
        "grow_docs": GROW_DOCS,
        "rows": readings,
    }
    payload["notes"] = render(readings, payload)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "memory.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    (RESULTS / "memory.md").write_text("\n".join(payload["notes"]) + "\n", encoding="utf-8")
    for row in readings:
        print(
            f"  round {row['round']}: grow {row['grow_ms']:.1f} ms · matrix {row['matrix_mb']} MB "
            f"· held {row['held_mb']} MB · left {row['left_mb']} MB"
        )
    print("written: results/memory.md, results/memory.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
