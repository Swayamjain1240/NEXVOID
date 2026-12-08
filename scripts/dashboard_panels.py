"""Panels for the fifteen reports M21-M48 added after the dashboard's first cut.

The page was written when twelve reports carried the project's decisions. Fifteen more were
added afterwards — temporal windows, the retrieval path, the exact cache, worker processes,
scale and compaction, the copy's memory, the shared-row experiments, the HTTP contract,
determinism and per-token tenancy — and none of them had a panel, so the "whole system on one
page" a reader opens first had stopped being whole while still claiming to be.

A panel here is declared, not written. Each spec names its report, the fields a reader needs
and the rows worth tabulating; a report that is missing renders as missing and a field that is
absent renders as "not reported", so a blank cell can never read as a zero.
"""

from __future__ import annotations

import json
from pathlib import Path

SPECS: list[dict] = [
    {
        "title": "Temporal windows (M21, FR-29/30)",
        "file": "temporal.json",
        "fields": [
            ("summary.questions", "dated questions"),
            ("summary.version_accuracy.mean", "version accuracy"),
            ("summary.not_yet_accuracy.mean", "not-yet refusals"),
            ("summary.future_leak_rate", "future-leak rate"),
            ("summary.control_leaks", "leaks without the filter"),
        ],
        "note": "9 in-force and 3 not-yet questions. The control is the same run with `as_of` "
                "ignored: what an undated answer would have cited.",
    },
    {
        "title": "Retrieval path, before and after (M22)",
        "file": "perf-m22.json",
        "fields": [
            ("speedup", "speedup"),
            ("arms.naive.p95_ms", "p95 before, ms"),
            ("arms.fast.p95_ms", "p95 after, ms"),
            ("arms.naive.qps", "qps before"),
            ("arms.fast.qps", "qps after"),
            ("outputs_identical", "answers identical"),
        ],
        "note": "Two arms in one process over the same corpus, alternating across three repeats; "
                "the script fails unless both arms return the same text and citations.",
    },
    {
        "title": "Exact cache (M25)",
        "file": "cache.json",
        "fields": [
            ("mix.requests", "requests"),
            ("mix.hit_rate", "hit rate"),
            ("mix.hit_p50", "hit p50 ms"),
            ("mix.miss_p50", "miss p50 ms"),
            ("invalidation.counters.misses", "misses after a re-ingest"),
        ],
        "note": "Key is (tenant, query, mode, as_of, corpus hash). The mix is invented — there "
                "is no traffic log — and the tenancy/date probes are the part that matters.",
    },
    {
        "title": "Worker processes (M24)",
        "file": "workers.json",
        "rows": {"key": "rows", "columns": [
            ("workers", "workers"), ("p50_ms", "p50 ms"), ("p95_ms", "p95 ms"),
            ("rps", "rps"), ("pids_observed", "pids"),
        ]},
        "note": "N processes behind one listening socket — the portable form of SO_REUSEPORT, "
                "which Windows does not have.",
    },
    {
        "title": "Growing without rebuilding (M26)",
        "file": "scale.json",
        "rows": {"key": "rows", "columns": [
            ("target", "level"), ("chunks", "chunks"), ("warm_p50", "warm p50"),
            ("rebuild_ms", "rebuild ms"), ("incremental_ms", "append ms"),
        ]},
        "note": "Read the ratio, not the milliseconds: the 1k and 10k levels are generated text, "
                "a cost measurement and not a quality claim.",
    },
    {
        "title": "A revision and a deletion (M39)",
        "file": "scale-m39.json",
        "rows": {"key": "rows", "columns": [
            ("target", "level"), ("chunks", "chunks"), ("rebuild_ms", "rebuild ms"),
            ("revise_ms", "revise ms"), ("delete_ms", "delete ms"),
        ]},
        "note": "Both patched writes priced beside the rebuild measured in the same run, so the "
                "ratio and its denominator come from one session.",
    },
    {
        "title": "A re-ingest at an unchanged date (M43)",
        "file": "scale-m43.json",
        "rows": {"key": "rows", "columns": [
            ("target", "level"), ("chunks", "chunks"), ("rebuild_ms", "rebuild ms"),
            ("incremental_ms", "re-ingest ms"),
        ]},
        "note": "Tombstone and append: neither a posting list nor a vector row is rewritten, and "
                "BM25's document frequencies move in one sweep.",
    },
    {
        "title": "Compaction (M45)",
        "file": "compact.json",
        "rows": {"key": "rows", "columns": [
            ("target", "level"), ("dead_rows", "dead rows"), ("held_rows", "held rows"),
            ("compact_ms", "compact ms"), ("reclaim_mb_per_s", "MB/s"),
        ]},
        "note": "The rebuild that reclaims tombstones — the cold start's cost, for one tenant, "
                "off the request path and scheduled by nothing.",
    },
    {
        "title": "The copy's memory (M40)",
        "file": "memory.json",
        "rows": {"key": "rows", "columns": [
            ("round", "round"), ("grow_ms", "grow ms"), ("held_mb", "held MB"),
            ("rss_after_mb", "rss after MB"),
        ]},
        "note": "Holding two views while a grow is in flight, ten rounds at 10k chunks. What is "
                "left is the copy's memory, not its time.",
    },
    {
        "title": "Shares rows instead of copying them (M40)",
        "file": "copy-rows-paired.json",
        "fields": [
            ("level_chunks", "chunks"),
            ("grows", "grows"),
            ("delta_ms", "delta ms"),
            ("floor_ms", "paired floor ms"),
        ],
        "note": "Arms interleaved: the difference sits inside the floor, so the shared view is "
                "unproven on the request path and stays off by default.",
    },
    {
        "title": "Shares rows under load (M42)",
        "file": "load-rows.json",
        "fields": [
            ("users", "users"),
            ("seconds", "seconds per round"),
            ("blocks", "write blocks"),
            ("crossover.offset_ms", "crossover ms"),
            ("crossover.floor_ms", "floor ms"),
        ],
        "note": "Two servers with the arms swapped per round, because one process cannot hold "
                "both: `ATLAS_SHARED_REFRESH` is read at boot.",
    },
    {
        "title": "The HTTP contract (M18, FR-20..FR-23)",
        "file": "api_contract.json",
        "rows": {"key": "probes", "columns": [
            ("method", "method"), ("path", "path"), ("expected", "expected"),
            ("status", "status"), ("pass", "pass"),
        ]},
        "note": "Every documented route probed against a live server, including the methods it "
                "must reject.",
    },
    {
        "title": "Per-token tenancy (NFR-09)",
        "file": "tenancy.json",
        "rows": {"key": "rows", "columns": [
            ("arm", "arm"), ("token", "token"), ("tenant", "tenant"),
            ("status", "status"), ("pass", "pass"),
        ]},
        "note": "Two tokens, two tenants. The map makes another tenant's header a 403 and an "
                "unknown token a 401; leaks under the map are counted in the report.",
    },
    {
        "title": "Determinism (NFR-15)",
        "file": "determinism.json",
        "fields": [
            ("verdict", "verdict"),
            ("differences", "differences"),
            ("runs", "runs"),
        ],
        "note": "The eval command run twice and diffed field by field; anything but zero "
                "differences exits non-zero.",
    },
    {
        "title": "The observability surface (M48, NFR-14)",
        "file": "observability-m48.json",
        "fields": [
            ("snapshot.requests", "requests seen"),
            ("snapshot.cache.hit_rate", "cache hit rate"),
            ("scrape.lines", "scrape lines"),
            ("dashboard.panels", "committed panels"),
            ("stack.prometheus.atlas_series", "atlas_* series"),
        ],
        "note": "Every panel query matched against the scrape text, so a dashboard that graphs a "
                "series the process never exports fails here rather than on a screenshot.",
    },
]


def load(root: Path, name: str) -> dict:
    """A missing or unreadable report is empty, never a zero."""
    path = Path(root) / name
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def dig(report: dict, path: str):
    """`a.b.c` from nested dicts, or None where the report does not carry it."""
    node = report
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def fmt(value) -> str:
    """A rate keeps its zeros: 1.000 is an accuracy, "1" reads as a count of one.

    Precision follows magnitude so a rate (0.000-1.000), a millisecond (1.469) and a
    throughput (2924.0) all stay readable without per-field hints.
    """
    if value is None:
        return "not reported"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        places = 3 if abs(value) < 10 else 2 if abs(value) < 1000 else 1
        return f"{value:.{places}f}"
    if isinstance(value, list):
        return f"{len(value)}" if not value else f"{len(value)} entries"
    return str(value)


def fields_table(report: dict, fields: list[tuple[str, str]]) -> str:
    rows = "".join(
        f"<tr><td>{label}</td><td>{fmt(dig(report, path))}</td></tr>" for path, label in fields
    )
    head = "<thead><tr><th>measurement</th><th>value</th></tr></thead>"
    return f"<table>{head}<tbody>{rows}</tbody></table>"


def rows_table(report: dict, spec: dict) -> str:
    rows = report.get(spec["key"]) or []
    if not rows or not isinstance(rows[0], dict):
        return "<p class='missing'>no rows</p>"
    columns = spec["columns"]
    head = "".join(f"<th>{label}</th>" for _, label in columns)
    body = "".join(
        "<tr>" + "".join(f"<td>{fmt(dig(row, path))}</td>" for path, _ in columns) + "</tr>"
        for row in rows
        if isinstance(row, dict)
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def panel(spec: dict, root: Path) -> str:
    report = load(root, spec["file"])
    if not report:
        body = "<p class='missing'>not run</p>"
    elif "rows" in spec:
        body = rows_table(report, spec["rows"])
    else:
        body = fields_table(report, spec["fields"])
    note = f"<p class='note'>{spec['note']}</p>" if spec.get("note") else ""
    return (
        f"<section><h2>{spec['title']}</h2>"
        f"<p class='src'>source: <code>results/{spec['file']}</code></p>{body}{note}</section>"
    )


def sections(root: Path) -> list[str]:
    """One panel per spec, in the order they are declared."""
    return [panel(spec, root) for spec in SPECS]


def missing(root: Path) -> list[str]:
    """The specs whose source report is not in `root` — what the test fails on."""
    return [spec["file"] for spec in SPECS if not (Path(root) / spec["file"]).exists()]
