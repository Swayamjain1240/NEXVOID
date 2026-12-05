"""What sharing the vector rows saves, and what it costs (L23, M40).

`results/memory.md` prices the copy `np.vstack` takes: 39.5 MB held for one grow at
10k chunks, and the vector matrix being copied is 39.3 MB of that - the copy *is* the
matrix. M40 lets a grow keep the rows as blocks shared with the view it came from
(`SharedRows`). So this measures both arms on the same corpus, in two rounds each and
in a rotated order: the memory a grow holds, the grow's own time, and the query p95
on the grown view.

The p95 is the conditional L23 names: a shared view is scored block by block, so the
question is whether that shows on the request path. The floor is measured here too -
the min-to-max spread of five repeats inside one arm - and a difference smaller than
that is not called. Each round also grows ten times, not once, because the blocks a
shared view carries grow with the number of appends.

Run: python -m bench.copyrows
"""

from __future__ import annotations

import gc
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from atlas.config import SETTINGS  # noqa: E402
from atlas.retrieval import HybridIndex  # noqa: E402
from atlas.retrieval.rows import SharedRows  # noqa: E402
from atlas.store import Store  # noqa: E402
from bench.memory import build  # noqa: E402
from bench.scale import QUERIES, grow  # noqa: E402
from bench.vitals import mb, rss_bytes  # noqa: E402
from eval.latency import percentile  # noqa: E402
from eval.run_eval import RESULTS, provenance  # noqa: E402

TENANT = SETTINGS.default_tenant
LEVEL = 10000  # NFR-03's corpus size, where the copy is worth copying
ROUNDS = 2  # one arm per round each way, so the order rotates
GROW_DOCS = 5
GROWS = 10  # grows per arm: the shared arm then scores eleven blocks
QUERY_REPEATS = 5
# a query costs ~30 ms at this size (`results/scale-m39.md`), so 40-query windows gave
# a p95 the first run could not resolve (a 193 ms spread); 200 makes each window ~6 s
QUERIES_PER_REPEAT = 200
ARMS = ("vstack", "shared")


def warm_p95(index: HybridIndex) -> tuple[float, float, float]:
    """Median, min and max of `QUERY_REPEATS` p95s over the warm query path."""
    repeats = []
    for repeat in range(QUERY_REPEATS):
        timings = []
        for number in range(QUERIES_PER_REPEAT):
            query = QUERIES[(repeat * QUERIES_PER_REPEAT + number) % len(QUERIES)]
            started = time.perf_counter()
            index.search(query, tenant_id=TENANT, k=5)
            timings.append((time.perf_counter() - started) * 1000.0)
        repeats.append(percentile(timings, 95.0))
    return percentile(repeats, 50.0), min(repeats), max(repeats)


def arm(
    index: HybridIndex, store: Store, folder: Path, documents: int, name: str
) -> dict:
    """`GROWS` grows of `GROW_DOCS` documents, each read before, both-alive and after."""
    shared = name == "shared"
    before_view = index.view(TENANT)
    matrix_mb = mb(before_view._matrix.nbytes)
    p95_before = warm_p95(index)
    held: list[float] = []
    grow_ms: list[float] = []
    for _ in range(GROWS):
        grow(store, folder, documents, GROW_DOCS)
        documents += GROW_DOCS
        gc.collect()
        before = rss_bytes()
        built = index._views[TENANT]
        started = time.perf_counter()
        mode = index.refresh(TENANT, shared=shared)
        grow_ms.append((time.perf_counter() - started) * 1000.0)
        both = rss_bytes()  # the old view is still referenced here: two structures alive
        del built
        gc.collect()
        after = rss_bytes()
        readings = (before, both, after)
        held.append(0.0 if None in readings else mb(both - after))
    grown = index.view(TENANT)
    blocks = len(grown._matrix.blocks) if isinstance(grown._matrix, SharedRows) else 1
    p95_after = warm_p95(index)
    return {
        "arm": name,
        "blocks": blocks,
        "matrix_mb": matrix_mb,
        "grow_mode": mode,
        "held_mb_median": percentile(held, 50.0),
        "held_mb_max": max(held),
        "grow_ms_median": percentile(grow_ms, 50.0),
        "grow_ms_max": max(grow_ms),
        "p95_before_median": round(p95_before[0], 2),
        "p95_before_spread": round(p95_before[2] - p95_before[1], 2),
        "p95_after_median": round(p95_after[0], 2),
        "p95_after_spread": round(p95_after[2] - p95_after[1], 2),
    }


def measure(base: Path, folder: Path, round_number: int) -> list[dict]:
    """One round: each arm on its own copy of the base database."""
    rows = []
    for name in (ARMS if round_number % 2 == 1 else ARMS[::-1]):
        db = folder / f"copy-rows-{name}-r{round_number}.db"
        shutil.copy(base, db)
        store = Store(db)
        try:
            counts = store.stats(tenant_id=TENANT)
            index = HybridIndex(store)
            index.search(QUERIES[0], tenant_id=TENANT, k=5)  # build the view the grows copy
            row = arm(index, store, folder, counts["documents"], name)
        finally:
            store.close()
        row.update(
            {"round": round_number, "chunks": counts["chunks"],
             "documents": counts["documents"]}
        )
        rows.append(row)
        print(
            f"  round {round_number} {name}: held {row['held_mb_median']} MB · grow "
            f"{row['grow_ms_median']} ms · p95 {row['p95_before_median']} -> "
            f"{row['p95_after_median']} ms ({row['blocks']} blocks)",
            flush=True,
        )
    return rows


def _spread(rows: list[dict], key: str) -> float:
    """The widest within-arm spread across rounds - the floor a difference must clear."""
    return max(row[key] for row in rows)


def _median(rows: list[dict], arm_name: str, key: str) -> float:
    values = [row[key] for row in rows if row["arm"] == arm_name]
    return percentile(values, 50.0)


def render(rows: list[dict], payload: dict) -> list[str]:
    floor = max(_spread(rows, "p95_after_spread"), _spread(rows, "p95_before_spread"))
    copied_held = _median(rows, "vstack", "held_mb_median")
    shared_held = _median(rows, "shared", "held_mb_median")
    before = _median(rows, "vstack", "p95_before_median")
    copied = _median(rows, "vstack", "p95_after_median")
    shared = _median(rows, "shared", "p95_after_median")
    saved = _median(rows, "vstack", "held_mb_median") - _median(
        rows, "shared", "held_mb_median"
    )
    delta = shared - copied
    lines = [
        f"# Sharing the vector rows instead of copying them, at {LEVEL} chunks (M40, L23)",
        "",
        f"Command: `python -m bench.copyrows` · commit `{payload['provenance']['commit']}` · "
        f"platform: {payload['provenance']['platform']}",
        "",
        f"{len(rows) // 2} rounds of {GROWS} grows of {GROW_DOCS} generated documents per "
        "arm, each arm on its own copy of the same database, in a rotated order. Every grow "
        "is read three times on one process: before it, while the old view is still "
        "referenced (both structures alive), and after the old view is dropped and collected.",
        "",
        "| round | arm | blocks | vector matrix MB | grow ms median | grow ms max "
        "| held MB median | held MB max | query p95 before ms | query p95 after ms "
        "| p95 spread, repeats |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {row['round']} | {row['arm']} | {row['blocks']} | {row['matrix_mb']} "
        f"| {row['grow_ms_median']:.1f} | {row['grow_ms_max']:.1f} "
        f"| {row['held_mb_median']:.1f} | {row['held_mb_max']:.1f} "
        f"| {row['p95_before_median']:.2f} | {row['p95_after_median']:.2f} "
        f"| {row['p95_after_spread']:.2f} |"
        for row in rows
    ]
    lines += [
        "",
        "## Interpretation",
        "",
        f"- **The copy is gone.** A copied grow holds **{copied_held:.1f} MB** at "
        f"{LEVEL} chunks, against a {_median(rows, 'vstack', 'matrix_mb'):.1f} MB "
        "vector matrix; a shared grow holds "
        f"**{shared_held:.1f} MB**, which is the new block "
        f"for {GROW_DOCS} documents and the containers an append touches. Over "
        f"{GROWS} grows that is {saved:.1f} MB saved per grow, and it is the number "
        "`results/memory.md` priced: the copy was the matrix.",
        f"- **The blocks are the price.** A shared view is scored in one dot per block, so "
        f"after {GROWS} appends it carries {_median(rows, 'shared', 'blocks'):.0f} blocks "
        f"against one matrix, and its grow time is "
        f"{_median(rows, 'shared', 'grow_ms_median'):.1f} ms against "
        f"{_median(rows, 'vstack', 'grow_ms_median'):.1f} ms for the copy.",
        f"- **The request path {'shows it' if abs(delta) > floor else 'does not show it'}.** "
        f"Query p95 reads {before:.2f} ms on the built view, {copied:.2f} ms after a "
        f"copied grow and {shared:.2f} ms after a shared one: a difference of "
        f"**{delta:+.2f} ms**, against a within-arm spread of up to {floor:.2f} ms measured "
        f"here in {QUERY_REPEATS} repeats of {QUERIES_PER_REPEAT} queries. "
        + (
            "The blocks cost more than this run's floor, so the copy is not replaced: the "
            "saving is real, and so is the request it would add. The default stays the "
            "copy."
            if abs(delta) > floor
            else "The blocks' cost is no larger than this run can resolve, and a smaller "
            "one is not excluded: the floor is a limit on what can be read, not a "
            "measurement of zero. So the copy is not replaced on this evidence - the "
            "39.5 MB per grow is a reading, while the request-path difference is only "
            "bounded. `refresh(shared=True)` exists and is off by default."
        ),
        "- **Read the shape, not the megabytes.** These are this "
        f"{LEVEL}-chunk synthetic corpus on this machine. What transfers is the ratio: the "
        "matrix copy disappears and the per-grow cost becomes the new rows plus one more "
        "block on the request path.",
        "- **Why the default is still the copy.** Every committed latency report "
        "(`results/bench.md`, `results/soak*.md`, `results/perf-m22.md`) belongs to the "
        "code that took the copy. Switching the default would move numbers those reports "
        "do not describe, so the shared grow is opt-in and this report prices it.",
        "- The corpus is generated text over a 300-word vocabulary, so the matrix size and "
        "the number of blocks are representative of chunk count rather than of meaning. No "
        "quality claim is made here.",
        "",
    ]
    if payload.get("level_chunks") is not None:
        lines.insert(4, f"Measured at {payload['level_chunks']} chunks "
                        f"({payload['documents']} documents).")
        lines.insert(5, "")
    return lines


def main() -> int:
    folder = Path(tempfile.mkdtemp())
    print(f"building {LEVEL} chunks ...", flush=True)
    base = build(folder)
    rows: list[dict] = []
    for round_number in range(1, ROUNDS + 1):
        rows += measure(base, folder, round_number)
    payload = {
        "provenance": provenance(),
        "level_chunks": rows[0]["chunks"],
        "documents": rows[0]["documents"],
        "grow_docs": GROW_DOCS,
        "grows": GROWS,
        "query_repeats": QUERY_REPEATS,
        "queries_per_repeat": QUERIES_PER_REPEAT,
        "rows": rows,
    }
    payload["notes"] = render(rows, payload)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "copy-rows.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    (RESULTS / "copy-rows.md").write_text(
        "\n".join(payload["notes"]) + "\n", encoding="utf-8"
    )
    print("written: results/copy-rows.md, results/copy-rows.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
