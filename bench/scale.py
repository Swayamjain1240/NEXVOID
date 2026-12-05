"""Cold start, query cost and ingest cost as the corpus grows (M26/M39, NFR-03).

Two numbers per level that must never be added together: what the first query costs (the view
build, paid once) and what a warm query costs (retrieval, paid every time). Then the numbers
this phase exists for: what a write costs when the view is patched instead of rebuilt - an
append, a closed revision window, a deletion (M39) and a re-ingest at an unchanged effective
date (M43).

The real corpus is 18 documents / 34 chunks, so the 1k and 10k levels are **synthetic**:
deterministic generated policy text over a 300-word vocabulary, because NFR-03 is a claim
about ~10k chunks and the project does not have them. No number here is a quality claim - the
synthetic text is there to be tokenised, not to be answered.

Run: python -m bench.scale
"""

from __future__ import annotations

import argparse
import json
import random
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
from bench.sweep import build_database  # noqa: E402
from eval.latency import percentile  # noqa: E402
from eval.run_eval import RESULTS, provenance  # noqa: E402

TENANT = SETTINGS.default_tenant
LEVELS = (34, 1000, 10000)
CORPUS = Path(__file__).resolve().parents[1] / "corpus" / "campus"
# M39: a revision is dated, because only a later effective date closes the open version
REVISION_DATE = "2026-01-01"
GROW_DOCS = 5  # the ingest the incremental path is measured on
SECTIONS = 6
WORDS_PER_SECTION = 55
SYLLABLES = ("ka", "lo", "mi", "nu", "pe", "ri", "so", "ta", "vu", "ze")
VOCAB = [a + b + c for a in SYLLABLES for b in SYLLABLES for c in ("n", "r", "s")]
WEIGHTS = [1.0 / (position + 1) for position in range(len(VOCAB))]
QUERIES = [
    " ".join(random.Random(seed).choices(VOCAB[:40], k=3)) for seed in range(20)
]


def synthetic_doc(number: int) -> str:
    """One generated policy document: `SECTIONS` paragraphs of `WORDS_PER_SECTION` words."""
    rng = random.Random(number)
    parts = [f"# Synthetic Policy {number}", ""]
    for section in range(SECTIONS):
        words = rng.choices(VOCAB, weights=WEIGHTS, k=WORDS_PER_SECTION)
        parts += [f"## Section {section}", "", " ".join(words) + ".", ""]
    return "\n".join(parts)


def grow(store: Store, folder: Path, start: int, count: int) -> tuple[int, float]:
    """Ingest `count` generated documents through the production path; return chunks and seconds."""
    started = time.perf_counter()
    chunks = 0
    for number in range(start, start + count):
        path = folder / f"synthetic-{number:05d}.md"
        path.write_text(synthetic_doc(number), encoding="utf-8")
        chunks += store.upsert_document(tenant_id=TENANT, path=path)
    return chunks, time.perf_counter() - started


def timed_search(index: HybridIndex, query: str) -> float:
    started = time.perf_counter()
    index.search(query, tenant_id=TENANT, k=5)
    return (time.perf_counter() - started) * 1000.0


def document_path(target: int, folder: Path, doc_id: str) -> Path:
    """Where a document came from: the frozen corpus at 34 chunks, the folder above it."""
    return (CORPUS if target == LEVELS[0] else folder) / f"{doc_id}.md"


def timed_refresh(index: HybridIndex) -> tuple[str, float]:
    started = time.perf_counter()
    mode = index.refresh(TENANT)
    return mode, (time.perf_counter() - started) * 1000.0


def measure(target: int, folder: Path) -> dict:
    """One corpus size: ingest, cold start, warm queries, rebuild, and one incremental ingest."""
    db = folder / f"scale-{target}.db"
    if target == LEVELS[0]:
        started = time.perf_counter()
        build_database(db)  # the real corpus, through the same ingest path
        ingest_s = time.perf_counter() - started
    else:
        started = time.perf_counter()
        documents = 0
        writer = Store(db)
        try:
            while writer.stats(tenant_id=TENANT)["chunks"] < target:
                batch = 1 if documents == 0 else 50
                grow(writer, folder, documents, batch)
                documents += batch
        finally:
            writer.close()
        ingest_s = time.perf_counter() - started
    store = Store(db)
    try:
        counts = store.stats(tenant_id=TENANT)
        documents, chunks = counts["documents"], counts["chunks"]

        index = HybridIndex(store)
        cold_ms = timed_search(index, QUERIES[0])
        warm = [timed_search(index, query) for query in QUERIES]

        started = time.perf_counter()
        index.invalidate(TENANT)
        rebuild_ms = (time.perf_counter() - started) * 1000.0 + timed_search(index, QUERIES[0])

        added, ingest_grow_s = grow(store, folder, documents, GROW_DOCS)
        mode, incremental_ms = timed_refresh(index)
        after = store.stats(tenant_id=TENANT)["chunks"]

        # M39: the two changes that used to rebuild, priced against the rebuild above. A
        # revision is a dated re-ingest of an existing document, so it closes the open one.
        doc_ids = sorted({chunk.doc_id for chunk in store.list_chunks(tenant_id=TENANT)})
        # a revision has to change the text: re-ingesting the same file is a no-op on the
        # content hash, and would time a `refresh()` that correctly answers "none"
        source = document_path(target, folder, doc_ids[0]).read_text(encoding="utf-8")
        revised_path = folder / f"{doc_ids[0]}@rev.md"
        revised_path.write_text(
            source
            + "\n## Revision note\n\nThis revision took effect on 1 January 2026 and "
            "restates the policy above in full.\n",
            encoding="utf-8",
        )
        started = time.perf_counter()
        revise_chunks = store.upsert_document(
            tenant_id=TENANT,
            path=revised_path,
            effective=REVISION_DATE,
            doc_id=doc_ids[0],
        )
        revise_ingest_s = time.perf_counter() - started
        revise_mode, revise_ms = timed_refresh(index)
        after_revise = store.stats(tenant_id=TENANT)["chunks"]

        # the prune is priced on a view built from the store as it is now. The append and the
        # revision above leave the old rows on the idf they were built with (L21), so
        # comparing a pruned view carrying that history against a fresh build would measure
        # that approximation rather than the tombstone.
        prune_source = HybridIndex(store)
        prune_source.search(query := QUERIES[0], tenant_id=TENANT, k=5)  # build the view
        deleted_doc = doc_ids[-1]
        started = time.perf_counter()
        deleted_chunks = store.delete_document(tenant_id=TENANT, doc_id=deleted_doc)
        delete_ingest_s = time.perf_counter() - started
        delete_mode, delete_ms = timed_refresh(prune_source)
        after_delete = store.stats(tenant_id=TENANT)["chunks"]
        # a tombstoned slot is never scored, so this asks the question the test asks on the
        # mini corpus: does the pruned view order the way a build without the document does?
        pruned = {
            passage.chunk_id: passage.score
            for passage in prune_source.search(query, tenant_id=TENANT, k=5)
        }
        fresh = {
            passage.chunk_id: passage.score
            for passage in HybridIndex(store).search(query, tenant_id=TENANT, k=5)
        }
        # the grown view's order is append order and a rebuild's is (seq, chunk_id), so a
        # tie can come back in a different order; the scores are the thing being compared
        shared = set(pruned) & set(fresh)
        score_gap = max(
            (abs(pruned[chunk_id] - fresh[chunk_id]) for chunk_id in shared), default=0.0
        )

        # M43: the last write that used to rebuild - a re-ingest at an unchanged effective
        # date. The revision above closed on REVISION_DATE, so this re-ingests the same date
        # with different text: every chunk id stays and its text changes. It runs after the
        # prune comparison, so neither reading is taken on a view the other one changed.
        again_source = document_path(target, folder, doc_ids[0]).read_text(encoding="utf-8")
        again_path = folder / f"{doc_ids[0]}@same-date.md"
        again_path.write_text(
            again_source
            + "\n## Second revision\n\nThis text is re-ingested at the same effective "
            "date, so the chunk ids stay and the text changes.\n",
            encoding="utf-8",
        )
        started = time.perf_counter()
        reingest_chunks = store.upsert_document(
            tenant_id=TENANT,
            path=again_path,
            effective=REVISION_DATE,
            doc_id=doc_ids[0],
        )
        reingest_ingest_s = time.perf_counter() - started
        reingest_mode, reingest_ms = timed_refresh(prune_source)
        after_reingest = store.stats(tenant_id=TENANT)["chunks"]
        reingested = {
            passage.chunk_id: passage.score
            for passage in prune_source.search(query, tenant_id=TENANT, k=5)
        }
        fresh_after_reingest = {
            passage.chunk_id: passage.score
            for passage in HybridIndex(store).search(query, tenant_id=TENANT, k=5)
        }
        reingest_shared = set(reingested) & set(fresh_after_reingest)
        reingest_gap = max(
            (
                abs(reingested[chunk_id] - fresh_after_reingest[chunk_id])
                for chunk_id in reingest_shared
            ),
            default=0.0,
        )
    finally:
        store.close()
    return {
        "target": target,
        "chunks": chunks,
        "documents": documents,
        "ingest_s": round(ingest_s, 2),
        "cold_ms": round(cold_ms, 2),
        "warm_p50": round(percentile(warm, 50.0), 2),
        "warm_p95": round(percentile(warm, 95.0), 2),
        "rebuild_ms": round(rebuild_ms, 2),
        "grow_chunks": added,
        "grow_ingest_s": round(ingest_grow_s, 3),
        "incremental_ms": round(incremental_ms, 2),
        "refresh_mode": mode,
        "chunks_after": after,
        "revise_doc": doc_ids[0],
        "revise_chunks": revise_chunks,
        "revise_ingest_s": round(revise_ingest_s, 3),
        "revise_ms": round(revise_ms, 2),
        "revise_mode": revise_mode,
        "chunks_after_revise": after_revise,
        "deleted_doc": deleted_doc,
        "deleted_chunks": deleted_chunks,
        "delete_ingest_s": round(delete_ingest_s, 3),
        "delete_ms": round(delete_ms, 2),
        "delete_mode": delete_mode,
        "chunks_after_delete": after_delete,
        "delete_matches_fresh": list(pruned) == list(fresh),
        "delete_same_set": set(pruned) == set(fresh),
        "delete_max_score_gap": round(score_gap, 12),
        "reingest_doc": doc_ids[0],
        "reingest_chunks": reingest_chunks,
        "reingest_ingest_s": round(reingest_ingest_s, 3),
        "reingest_ms": round(reingest_ms, 2),
        "reingest_mode": reingest_mode,
        "chunks_after_reingest": after_reingest,
        "reingest_matches_fresh": list(reingested) == list(fresh_after_reingest),
        "reingest_same_set": set(reingested) == set(fresh_after_reingest),
        "reingest_max_score_gap": round(reingest_gap, 12),
    }


def render(rows: list[dict], payload: dict, stem: str = "scale") -> list[str]:
    first, last = rows[0], rows[-1]
    command = "python -m bench.scale" + ("" if stem == "scale" else f" --out {stem}")
    matched = [row for row in rows if row["delete_matches_fresh"]]
    missed = [row for row in rows if not row["delete_matches_fresh"]]
    missed_row = missed[0] if missed else None
    grown = sorted({row["grow_chunks"] for row in rows})
    grown_range = str(grown[0]) if len(grown) == 1 else f"{grown[0]}-{grown[-1]}"
    lines = [
        "# Cold start, query cost and write cost at 34 / 1k / 10k chunks (M26/M39/M43, NFR-03)",
        "",
        f"Command: `{command}` · commit `{payload['provenance']['commit']}` · "
        f"platform: {payload['provenance']['platform']}",
        "",
        "| chunks | documents | ingest s | cold start ms | warm p50 ms | warm p95 ms "
        "| rebuild ms | append ms | revise ms | delete ms | reingest ms |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {row['chunks']} | {row['documents']} | {row['ingest_s']:.2f} | {row['cold_ms']:.2f} "
        f"| {row['warm_p50']:.2f} | {row['warm_p95']:.2f} | {row['rebuild_ms']:.2f} "
        f"| {row['incremental_ms']:.2f} | {row['revise_ms']:.2f} | {row['delete_ms']:.2f} "
        f"| {row['reingest_ms']:.2f} |"
        for row in rows
    ]
    lines += [
        "",
        "## What the columns mean",
        "",
        "- **ingest s** — writing the corpus through `Store.upsert_document`, one commit per "
        "document, with WAL on. This is the CLI's job, not the request path.",
        "- **cold start ms** — the first `search()` after opening the store: BM25, the vector "
        "matrix, the token caches and the ranker features, built together.",
        "- **warm p50 / p95 ms** — 20 queries after that build. This is what a request pays.",
        "- **rebuild ms** — `invalidate()` then the next query, i.e. what an ingest used to cost "
        "when the only way to see a new document was to drop the view.",
        "- **append ms** — appending "
        f"{GROW_DOCS} documents ({grown_range} chunks) to a built view via `refresh()`, "
        "which extends instead of rebuilding.",
        "- **revise ms** — a dated re-ingest of one existing document, so the open revision "
        "is closed (`valid_to` moves, the text and the id stay) and a new revision is "
        "appended beside it; `refresh()` returns `revise` and patches both.",
        "- **delete ms** — `Store.delete_document` for one document, then `refresh()`, "
        "which returns `prune`: the chunks keep their slots, postings and vector rows, and "
        "only the live set and BM25's idf move.",
        "- **reingest ms** — the same effective date re-ingested with changed text, then "
        "`refresh()`, which returns `reingest`: the old rows are tombstoned and the new "
        "text is appended beside them, so no posting list and no vector row is rewritten.",
        "",
        "## Interpretation",
        "",
        f"- Query cost grows with the corpus, as an exact scan must: p50 "
        f"{first['warm_p50']:.2f} → {last['warm_p50']:.2f} ms from {first['chunks']} to "
        f"{last['chunks']} chunks. The 34-chunk figure sits at the edge of timer resolution, "
        "so read the growth between the two larger levels, where it is close to linear. That "
        "is the arithmetic an ANN index would have to beat, and at these numbers it does not "
        "earn its complexity — `docs/18` M26 keeps ANN out until a curve like this one says "
        "otherwise.",
        f"- Cold start is the expensive one: {last['cold_ms']:.0f} ms at {last['chunks']} "
        "chunks, paid once per process per tenant. It is linear in chunks because every chunk "
        "is tokenised twice (BM25 and the vector projector) and embedded once.",
        f"- An ingest into a warm view costs **{last['incremental_ms']:.0f} ms** at "
        f"{last['chunks']} chunks against **{last['rebuild_ms']:.0f} ms** for the rebuild it "
        f"replaces ({last['rebuild_ms'] / max(last['incremental_ms'], 0.01):.1f}x). The append "
        "is O(new chunks) plus BM25's idf sweep over the vocabulary; the rebuild is O(corpus).",
        "- The append reuses every vector already computed, which is also its limit: hashed "
        "TF-IDF bakes corpus idf into each row, so appending a document leaves the old rows on "
        "the idf they were built with. `tests/test_incremental.py` asserts that this does not "
        "reorder a result on the mini corpus, and L21 records that it is an approximation "
        "rather than an exactness proof.",
        f"- A **revised document** costs **{last['revise_ms']:.0f} ms** at {last['chunks']} "
        f"chunks against the same **{last['rebuild_ms']:.0f} ms** rebuild "
        f"({last['rebuild_ms'] / max(last['revise_ms'], 0.01):.1f}x). The old chunks keep their "
        "text and their id - only `valid_to` moves - so nothing is re-tokenised or "
        f"re-embedded, and the revision's {last['revise_chunks']} new chunks are an append "
        f"({last['revise_ingest_s'] * 1000.0:.0f} ms to write).",
        f"- A **deletion** costs **{last['delete_ms']:.0f} ms** at {last['chunks']} chunks "
        f"({last['rebuild_ms'] / max(last['delete_ms'], 0.01):.1f}x under the rebuild). The "
        f"{last['deleted_chunks']} chunks of `{last['deleted_doc']}` keep their slots, postings "
        "and vector rows, the index's live set stops ranking them, and BM25's idf is recomputed "
        "over the vocabulary. Reclaiming those rows is compaction, i.e. the rebuild beside it, "
        "and is not attempted here.",
        f"- A **re-ingest at an unchanged effective date** costs "
        f"**{last['reingest_ms']:.0f} ms** at {last['chunks']} chunks "
        f"({last['rebuild_ms'] / max(last['reingest_ms'], 0.01):.1f}x under the rebuild). The "
        f"{last['reingest_chunks']} chunks of `{last['reingest_doc']}` keep their ids and "
        "change their text, so the old rows are tombstoned and the new text is appended "
        "beside them: neither a posting list nor a vector row is rewritten, and BM25 forgets "
        "the old document frequencies and adds the new ones in one sweep. The replaced rows "
        "keep their memory until compaction, like a deletion's.",
        f"- A tombstoned slot is filtered before it is scored, and a prune's BM25 half is "
        "exact: the live document count and every document frequency drop with the deleted "
        "chunks. The dense rows keep the idf they were embedded with (L21), so the top 5 a "
        f"pruned view returns matches a fresh build's at {_levels(matched)} chunks"
        + (
            f", and not at {_levels(missed)}: there the delete takes "
            f"{missed_row['deleted_chunks'] / missed_row['chunks_after_revise'] * 100.0:.0f}% "
            f"of the corpus, so a score moves by {missed_row['delete_max_score_gap']:.1e} "
            "and the order changes - the baked-in idf, not the tombstone"
            if missed
            else ""
        )
        + f" (`delete_matches_fresh`, `delete_max_score_gap` in `results/{stem}.json`). "
        "`tests/test_incremental.py` makes the same comparison on the mini corpus.",
        "- The synthetic levels are generated text over a 300-word vocabulary: good for "
        "tokenising and scoring cost, meaningless for answer quality. Quality claims stay on "
        "the frozen sets.",
        "",
        "- No write falls back to the rebuild beside it any more: an append, a closed "
        "revision window, a deletion and a re-ingest at an unchanged effective date all "
        "patch. What still costs the rebuild is `invalidate()` itself, which is how this "
        "column is measured rather than a path a write takes. A deletion and a re-ingest both "
        "leave their replaced rows in memory until the next rebuild, which is the trade a "
        "tombstone makes for the time above.",
        "",
        "- Every ratio above is against the rebuild measured beside it in this run. The M26 "
        "report measured **11,311 ms** for the same rebuild at 10k chunks "
        "(`results/scale.md`), and this session's rebuild landed at "
        f"**{last['rebuild_ms']:.0f} ms** - the session movement L19 prices, not a code "
        "change, which is why this report has its own stem and does not replace that one.",
        "",
    ]
    return lines


def _levels(rows: list[dict]) -> str:
    """The chunk counts of these rows, as '1053 and 10053' or '34'."""
    if not rows:
        return "no level"
    counts = [str(row["chunks"]) for row in rows]
    return counts[0] if len(counts) == 1 else " and ".join([", ".join(counts[:-1]), counts[-1]])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="cold start, query and write cost at 34 / 1k / 10k chunks"
    )
    parser.add_argument(
        "--out",
        default="scale",
        help="report stem under results/ (default scale); pass a new one to keep a "
        "committed report in place",
    )
    args = parser.parse_args(argv)
    folder = Path(tempfile.mkdtemp())
    rows = [measure(target, folder) for target in LEVELS]
    payload = {"provenance": provenance(), "rows": rows, "grow_docs": GROW_DOCS}
    payload["notes"] = render(rows, payload, args.out)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{args.out}.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8"
    )
    (RESULTS / f"{args.out}.md").write_text(
        "\n".join(payload["notes"]) + "\n", encoding="utf-8"
    )
    for row in rows:
        print(
            f"  {row['chunks']:>6} chunks: cold {row['cold_ms']:.1f} ms · warm p50 "
            f"{row['warm_p50']:.2f} ms · rebuild {row['rebuild_ms']:.0f} ms · append "
            f"{row['incremental_ms']:.1f} ms ({row['refresh_mode']}) · revise "
            f"{row['revise_ms']:.1f} ms ({row['revise_mode']}) · delete "
            f"{row['delete_ms']:.1f} ms ({row['delete_mode']}) · reingest "
            f"{row['reingest_ms']:.1f} ms ({row['reingest_mode']})"
        )
    print(f"written: results/{args.out}.md, results/{args.out}.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
