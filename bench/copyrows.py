"""What sharing the vector rows saves, and what it costs on the request path (L23, M40).

`results/memory.md` prices the copy `np.vstack` takes: 39.5 MB held for one grow at 10k
chunks, and the vector matrix being copied is 39.3 MB of that - the copy *is* the matrix.
M40 lets a grow keep the rows as blocks shared with the view it came from (`SharedRows`).
So this measures both arms on the same corpus: the memory a grow holds, the grow's own
time, and the query p95 on the grown view.

The request path is the question L23 leaves open: a shared view is scored block by block,
so does that show at the 95th percentile? `results/copy-rows.md` could not resolve it. The
two arms there were measured in long sequential blocks, five 200-query repeats each, so
the within-arm p95 range was 69.72 ms - bigger than the 1.43 ms it was meant to resolve,
because a sequential block carries the host's drift rather than the arms' difference.

This report interleaves instead. Both grown views are alive at once, every query is timed
on both arms back to back, and which arm goes first alternates per query, so the drift
lands on both arms and cancels in the per-query pairs. Each repeat pools 1000 queries per
arm - about 50 in the top 5% rather than ten - and the floor is the half-width of the 95%
interval on the *mean* paired difference over every round and repeat. A difference smaller
than that floor is still not called; `render` says what it is and is not. The range of the
per-round means is printed beside it as a drift check, not as the floor: a range over a
few points is one point's scatter and grows with the number of repeats, which is why the
first run's 1.45 ms range was not the bound to keep.

Run: python -m bench.copyrows [--out STEM]
"""

from __future__ import annotations

import argparse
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
ROUNDS = 2  # one round per arm order, so the order itself is not the finding
GROW_DOCS = 5
GROWS = 10  # the shared arm then scores eleven blocks instead of one matrix
REPEATS = 5  # paired differences the interval is read from
# a query costs ~30 ms at this size (`results/scale-m39.md`), so the first report's
# 200-query window saw ten observations in the tail; 1000 sees about fifty
QUERIES_PER_REPEAT = 1000
WARM_PAIRS = 100  # untimed, so a timed repeat does not pay first touch
ARMS = ("vstack", "shared")
# two-tailed Student t at 95%, by degrees of freedom: ROUNDS * REPEATS
T_975 = {
    1: 12.706,
    2: 4.303,
    3: 3.182,
    4: 2.776,
    5: 2.571,
    6: 2.447,
    7: 2.365,
    8: 2.306,
    9: 2.262,
    10: 2.228,
}


def mean(values: list[float]) -> float:
    return sum(values) / len(values)


def interval(values: list[float]) -> float:
    """Half-width of the 95% interval on the mean: the difference to beat."""
    if len(values) < 2:
        return float("inf")
    centre = mean(values)
    variance = sum((value - centre) ** 2 for value in values) / (len(values) - 1)
    return T_975[len(values)] * (variance**0.5) / (len(values) ** 0.5)


def grown(arm: dict, folder: Path) -> None:
    """One grow of one arm, then the three RSS readings the copy's cost is read from."""
    grow(arm["store"], folder, arm["documents"], GROW_DOCS)
    arm["documents"] += GROW_DOCS
    gc.collect()
    before = rss_bytes()
    built = arm["index"]._views[TENANT]
    started = time.perf_counter()
    arm["modes"].append(arm["index"].refresh(TENANT, shared=arm["shared"]))
    arm["grow_ms"].append((time.perf_counter() - started) * 1000.0)
    both = rss_bytes()  # the old view is still referenced here: two structures alive
    del built
    gc.collect()
    after = rss_bytes()
    readings = (before, both, after)
    arm["held"].append(0.0 if None in readings else mb(both - after))


def shape(index: HybridIndex) -> tuple[int, float | None]:
    """(blocks, vector matrix MB) of the grown view: one matrix, or the blocks it kept."""
    matrix = index._views[TENANT]._matrix
    blocks = len(matrix.blocks) if isinstance(matrix, SharedRows) else 1
    return blocks, mb(matrix.nbytes)


def warm(indexes: dict[str, HybridIndex]) -> None:
    """An untimed pass over the same mix, so a timed repeat does not pay first touch."""
    for number in range(WARM_PAIRS):
        query = QUERIES[number % len(QUERIES)]
        for name in ARMS:
            indexes[name].search(query, tenant_id=TENANT, k=5)


def interleaved(indexes: dict[str, HybridIndex]) -> dict[str, list[float]]:
    """`REPEATS` pooled p95s per arm, each query timed on both arms back to back.

    Both grown views are alive. Within a repeat a query is timed on one arm and then the
    other, and which arm goes first alternates per query, so the host's drift lands on
    both arms and cancels in the pairs. A sequential block would let that drift land on
    whichever arm ran second, which is what the first report's 69.72 ms floor measured.
    """
    p95s: dict[str, list[float]] = {name: [] for name in ARMS}
    for repeat in range(REPEATS):
        timings: dict[str, list[float]] = {name: [] for name in ARMS}
        for number in range(QUERIES_PER_REPEAT):
            query = QUERIES[(repeat * QUERIES_PER_REPEAT + number) % len(QUERIES)]
            for name in ARMS if (number + repeat) % 2 == 0 else ARMS[::-1]:
                started = time.perf_counter()
                indexes[name].search(query, tenant_id=TENANT, k=5)
                timings[name].append((time.perf_counter() - started) * 1000.0)
        for name in ARMS:
            p95s[name].append(percentile(timings[name], 95.0))
    return p95s


def measure_round(base: Path, folder: Path, round_number: int) -> dict:
    """One round: both arms grown alternately on their own copy, then interleaved."""
    arms = {}
    for name in ARMS:
        db = folder / f"copy-rows-{name}-r{round_number}.db"
        shutil.copy(base, db)
        store = Store(db)
        arms[name] = {
            "store": store,
            "index": HybridIndex(store),
            "shared": name == "shared",
            "documents": 0,
            "modes": [],
            "grow_ms": [],
            "held": [],
        }
    counts = arms["vstack"]["store"].stats(tenant_id=TENANT)
    for arm in arms.values():
        arm["documents"] = counts["documents"]
        arm["index"].search(QUERIES[0], tenant_id=TENANT, k=5)  # build the view
    try:
        for step in range(GROWS):
            for name in ARMS if step % 2 == 0 else ARMS[::-1]:
                grown(arms[name], folder)
        indexes = {name: arms[name]["index"] for name in ARMS}
        warm(indexes)
        p95s = interleaved(indexes)
        shapes = {name: shape(indexes[name]) for name in ARMS}
    finally:
        for arm in arms.values():
            arm["store"].close()
    item = {
        "round": round_number,
        "chunks": counts["chunks"],
        "documents": counts["documents"],
        "rows": [],
        "differences_ms": [
            p95s["shared"][number] - p95s["vstack"][number] for number in range(REPEATS)
        ],
    }
    for name in ARMS:
        arm = arms[name]
        blocks, matrix_mb = shapes[name]
        item["rows"].append(
            {
                "arm": name,
                "blocks": blocks,
                "matrix_mb": matrix_mb,
                "grow_mode": arm["modes"][-1] if arm["modes"] else "",
                "grow_ms_median": percentile(arm["grow_ms"], 50.0),
                "grow_ms_max": max(arm["grow_ms"]),
                "held_mb_median": percentile(arm["held"], 50.0),
                "held_mb_max": max(arm["held"]),
                "p95_ms": percentile(p95s[name], 50.0),
                "p95_repeats": list(p95s[name]),
            }
        )
    item["paired_median_ms"] = percentile(item["differences_ms"], 50.0)
    item["paired_mean_ms"] = mean(item["differences_ms"])
    item["paired_range_ms"] = max(item["differences_ms"]) - min(item["differences_ms"])
    return item


def _arm(item: dict, name: str) -> dict:
    return next(row for row in item["rows"] if row["arm"] == name)


def _median(rows: list[dict], key: str) -> float:
    return percentile([row[key] for row in rows], 50.0)


def render(payload: dict, stem: str) -> list[str]:
    rounds = payload["rounds"]
    copied = [_arm(item, "vstack") for item in rounds]
    shared = [_arm(item, "shared") for item in rounds]
    copied_p95 = _median(copied, "p95_ms")
    shared_p95 = _median(shared, "p95_ms")
    delta, floor = payload["delta_ms"], payload["floor_ms"]
    saved = _median(copied, "held_mb_median") - _median(shared, "held_mb_median")
    blocks = _median(shared, "blocks")
    sampled = len(rounds) * payload["repeats"]
    command = "python -m bench.copyrows"
    if stem != "copy-rows":
        command += f" --out {stem}"
    lines = [
        f"# Sharing the vector rows instead of copying them, at {payload['level_chunks']} "
        "chunks (M40, L23)",
        "",
        f"Command: `{command}` · commit `{payload['provenance']['commit']}` · "
        f"platform: {payload['provenance']['platform']}",
        "",
        f"Measured at {payload['level_chunks']} chunks ({payload['documents']} documents), "
        "the base before the grows.",
        "",
        f"{len(rounds)} rounds of {payload['grows']} grows of {payload['grow_docs']} generated "
        "documents per arm, both arms grown alternately so both meet the same host conditions, "
        "each on its own copy of the same database and its own view. Every grow is read three "
        "times on one process: before it, while the old view is still referenced (both "
        "structures alive), and after the old view is dropped and collected. After the grows "
        "both views are alive at once and every query is timed on both arms back to back, "
        "alternating which arm goes first: "
        f"{payload['repeats']} repeats of {payload['queries_per_repeat']} queries per arm.",
        "",
        "| round | arm | blocks | vector matrix MB | grow ms median | grow ms max "
        "| held MB median | held MB max | query p95 ms, median of repeats |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {item['round']} | {row['arm']} | {row['blocks']} | {row['matrix_mb']} "
        f"| {row['grow_ms_median']:.1f} | {row['grow_ms_max']:.1f} "
        f"| {row['held_mb_median']:.1f} | {row['held_mb_max']:.1f} | {row['p95_ms']:.2f} |"
        for item in rounds
        for row in item["rows"]
    ]
    lines += [
        "",
        f"The {payload['repeats']} pooled p95s behind each median, and the paired "
        "difference they give:",
        "",
        f"| round | arm | p95 ms, repeats 1-{payload['repeats']} |",
        "|---|---|---|",
    ]
    lines += [
        f"| {item['round']} | {row['arm']} | "
        f"{' · '.join(f'{value:.2f}' for value in row['p95_repeats'])} |"
        for item in rounds
        for row in item["rows"]
    ]
    lines += [
        "",
        f"| round | paired differences ms, repeats 1-{payload['repeats']} | mean | range |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {item['round']} | "
        f"{' · '.join(f'{value:+.2f}' for value in item['differences_ms'])} "
        f"| {item['paired_mean_ms']:+.2f} | {item['paired_range_ms']:.2f} |"
        for item in rounds
    ]
    lines += ["", "## Interpretation", ""]
    first = rounds[0]
    cop_held = _arm(first, "vstack")["held_mb_median"]
    shr_held = _arm(first, "shared")["held_mb_median"]
    matrix_mb = _arm(first, "vstack")["matrix_mb"]
    grow_copy = _median(copied, "grow_ms_median")
    grow_shared = _median(shared, "grow_ms_median")
    lines += [
        f"- **The copy is gone.** A copied grow holds **{cop_held:.1f} MB** at "
        f"{payload['level_chunks']} chunks, against a {matrix_mb:.1f} MB vector matrix; a "
        f"shared grow holds **{shr_held:.1f} MB**, which is the new block for "
        f"{payload['grow_docs']} documents and the containers an append touches. Over "
        f"{payload['grows']} grows that is {saved:.1f} MB saved per grow, and it is the number "
        "`results/memory.md` priced: the copy was the matrix.",
        f"- **The blocks are the price.** A shared view is scored one dot per block, so after "
        f"{payload['grows']} appends it carries {blocks:.0f} blocks against one matrix, and its "
        f"grow time is {grow_shared:.1f} ms against {grow_copy:.1f} ms for the copy.",
    ]
    if abs(delta) <= floor:
        lines.append(
            f"- **The request path does not resolve it.** Query p95 reads {copied_p95:.2f} ms "
            f"after a copied grow and {shared_p95:.2f} ms after a shared one: a difference of "
            f"**{delta:+.2f} ms** against a **{floor:.2f} ms** floor, the half-width of the "
            f"95% interval on the mean of {sampled} paired differences. The blocks' cost is no "
            "larger than this run can resolve, and a smaller one is not excluded: the floor is "
            "a limit on what can be read, not a measurement of zero. So the copy is not "
            f"replaced on this evidence - the {saved:.1f} MB per grow is a reading, while the "
            "request-path difference is only bounded. `refresh(shared=True)` exists and is off "
            "by default."
        )
    elif delta > 0:
        lines.append(
            f"- **The request path resolves it, and the blocks cost.** Query p95 reads "
            f"{copied_p95:.2f} ms after a copied grow and {shared_p95:.2f} ms after a shared "
            f"one: a difference of **{delta:+.2f} ms**, outside the **{floor:.2f} ms** floor, "
            "the half-width of the 95% interval on the mean paired difference. A shared view "
            f"adds {blocks:.0f} dots per query and the tail pays for them, so the copy is not "
            f"replaced: the {saved:.1f} MB per grow would be paid for with a measured request "
            "cost. `refresh(shared=True)` exists and is off by default."
        )
    else:
        lines.append(
            f"- **The request path resolves it, and the blocks are not paid there.** Query p95 "
            f"reads {copied_p95:.2f} ms after a copied grow and {shared_p95:.2f} ms after a "
            f"shared one: the shared view is **{-delta:.2f} ms faster**, outside the "
            f"**{floor:.2f} ms** floor, the half-width of the 95% interval on the mean paired "
            f"difference. That is this run's reading: {blocks:.0f} dots per query are not "
            "visible in the tail at this corpus size. The copy is still not replaced here, "
            "because the flip is a separate decision - every committed latency report belongs "
            "to the code that takes the copy, and no load report has run against a shared "
            "grow. `refresh(shared=True)` exists and is off by default."
        )
    lines += [
        "- **Read the shape, not the megabytes.** These are this "
        f"{payload['level_chunks']}-chunk synthetic corpus on this machine. What transfers is "
        "the ratio: the matrix copy disappears and the per-grow cost becomes the new rows plus "
        "one more block on the request path.",
        "- **Why there are two reports.** `results/copy-rows.md` measured the same two arms on "
        "the same corpus and priced the same memory; what it could not do was resolve the "
        "tail. Its 69.72 ms within-arm floor was the price of five sequential 200-query "
        "blocks, not of the arms' difference - this report's floor is "
        f"{floor:.2f} ms because the arms are interleaved, each p95 pools "
        f"{payload['queries_per_repeat']} queries, and the bound is the 95% interval on the "
        f"mean of the {sampled} paired differences rather than a range over single points "
        f"(the range of the per-round means, {payload['range_ms']:.2f} ms, is printed as a "
        "drift check and is not the floor). The first report stands as the measurement it "
        "was; this one is the comparison it was meant to make.",
        "- **Why the default is still the copy.** Every committed latency report "
        "(`results/bench.md`, `results/soak*.md`, `results/perf-m22.md`) belongs to the code "
        "that takes the copy. Switching the default would move numbers those reports do not "
        "describe, so the shared grow is opt-in and this report prices it.",
        "- The corpus is generated text over a 300-word vocabulary, so the matrix size and the "
        "number of blocks are representative of chunk count rather than of meaning. No quality "
        "claim is made here.",
        "",
    ]
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="what sharing the vector rows costs in memory and on the request path"
    )
    parser.add_argument(
        "--out",
        default="copy-rows",
        help="report stem under results/ (default copy-rows); pass a new one to keep a "
        "committed report in place",
    )
    args = parser.parse_args(argv)
    folder = Path(tempfile.mkdtemp())
    print(f"building {LEVEL} chunks ...", flush=True)
    base = build(folder)
    rounds = []
    for round_number in range(1, ROUNDS + 1):
        rounds.append(measure_round(base, folder, round_number))
        item = rounds[-1]
        differences = " ".join(f"{value:+.2f}" for value in item["differences_ms"])
        print(
            f"  round {round_number}: paired {differences} ms "
            f"(mean {item['paired_mean_ms']:+.2f} ms, range {item['paired_range_ms']:.2f} ms)",
            flush=True,
        )
    everything = [value for item in rounds for value in item["differences_ms"]]
    payload = {
        "provenance": provenance(),
        "level_chunks": rounds[0]["chunks"],
        "documents": rounds[0]["documents"],
        "grow_docs": GROW_DOCS,
        "grows": GROWS,
        "repeats": REPEATS,
        "queries_per_repeat": QUERIES_PER_REPEAT,
        "floor_ms": interval(everything),
        "delta_ms": mean(everything),
        "range_ms": max(item["paired_mean_ms"] for item in rounds)
        - min(item["paired_mean_ms"] for item in rounds),
        "rounds": rounds,
    }
    payload["notes"] = render(payload, args.out)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{args.out}.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8"
    )
    (RESULTS / f"{args.out}.md").write_text(
        "\n".join(payload["notes"]) + "\n", encoding="utf-8"
    )
    print(f"written: results/{args.out}.md, results/{args.out}.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
