# Cold start, query cost and write cost at 34 / 1k / 10k chunks (M26/M39, NFR-03)

Command: `python -m bench.scale --out scale-m39` · commit `29e88ae` · platform: Windows-11-10.0.26300-SP0

| chunks | documents | ingest s | cold start ms | warm p50 ms | warm p95 ms | rebuild ms | append ms | revise ms | delete ms |
|---|---|---|---|---|---|---|---|---|---|
| 34 | 18 | 0.09 | 56.59 | 0.16 | 0.24 | 49.76 | 23.50 | 13.27 | 3.12 |
| 1053 | 351 | 3.84 | 1332.05 | 3.05 | 3.53 | 1184.61 | 52.85 | 19.62 | 14.04 |
| 10053 | 3351 | 36.97 | 12683.35 | 30.49 | 60.90 | 12452.19 | 724.87 | 343.71 | 214.56 |

## What the columns mean

- **ingest s** — writing the corpus through `Store.upsert_document`, one commit per document, with WAL on. This is the CLI's job, not the request path.
- **cold start ms** — the first `search()` after opening the store: BM25, the vector matrix, the token caches and the ranker features, built together.
- **warm p50 / p95 ms** — 20 queries after that build. This is what a request pays.
- **rebuild ms** — `invalidate()` then the next query, i.e. what an ingest used to cost when the only way to see a new document was to drop the view.
- **append ms** — appending 5 documents (15 chunks) to a built view via `refresh()`, which extends instead of rebuilding.
- **revise ms** — a dated re-ingest of one existing document, so the open revision is closed (`valid_to` moves, the text and the id stay) and a new revision is appended beside it; `refresh()` returns `revise` and patches both.
- **delete ms** — `Store.delete_document` for one document, then `refresh()`, which returns `prune`: the chunks keep their slots, postings and vector rows, and only the live set and BM25's idf move.

## Interpretation

- Query cost grows with the corpus, as an exact scan must: p50 0.16 → 30.49 ms from 34 to 10053 chunks. The 34-chunk figure sits at the edge of timer resolution, so read the growth between the two larger levels, where it is close to linear. That is the arithmetic an ANN index would have to beat, and at these numbers it does not earn its complexity — `docs/18` M26 keeps ANN out until a curve like this one says otherwise.
- Cold start is the expensive one: 12683 ms at 10053 chunks, paid once per process per tenant. It is linear in chunks because every chunk is tokenised twice (BM25 and the vector projector) and embedded once.
- An ingest into a warm view costs **725 ms** at 10053 chunks against **12452 ms** for the rebuild it replaces (17.2x). The append is O(new chunks) plus BM25's idf sweep over the vocabulary; the rebuild is O(corpus).
- The append reuses every vector already computed, which is also its limit: hashed TF-IDF bakes corpus idf into each row, so appending a document leaves the old rows on the idf they were built with. `tests/test_incremental.py` asserts that this does not reorder a result on the mini corpus, and L21 records that it is an approximation rather than an exactness proof.
- A **revised document** costs **344 ms** at 10053 chunks against the same **12452 ms** rebuild (36.2x). The old chunks keep their text and their id - only `valid_to` moves - so nothing is re-tokenised or re-embedded, and the revision's 3 new chunks are an append (18 ms to write).
- A **deletion** costs **215 ms** at 10053 chunks (58.0x under the rebuild). The 3 chunks of `synthetic-03355` keep their slots, postings and vector rows, the index's live set stops ranking them, and BM25's idf is recomputed over the vocabulary. Reclaiming those rows is compaction, i.e. the rebuild beside it, and is not attempted here.
- A tombstoned slot is filtered before it is scored, and a prune's BM25 half is exact: the live document count and every document frequency drop with the deleted chunks. The dense rows keep the idf they were embedded with (L21), so the top 5 a pruned view returns matches a fresh build's at 1053 and 10053 chunks, and not at 34: there the delete takes 6% of the corpus, so a score moves by 2.1e-04 and the order changes - the baked-in idf, not the tombstone (`delete_matches_fresh`, `delete_max_score_gap` in `results/scale-m39.json`). `tests/test_incremental.py` makes the same comparison on the mini corpus.
- The synthetic levels are generated text over a 300-word vocabulary: good for tokenising and scoring cost, meaningless for answer quality. Quality claims stay on the frozen sets.

- What still rebuilds is a re-ingest at an unchanged effective date: the chunk id stays and its text changes, so the posting lists and the vector rows would both have to be rewritten. A deletion also keeps its memory until the next rebuild, which is what a tombstone trades for the time above.

- Every ratio above is against the rebuild measured beside it in this run. The M26 report measured **11,311 ms** for the same rebuild at 10k chunks (`results/scale.md`), and this session's rebuild landed at **12452 ms** - the session movement L19 prices, not a code change, which is why this report has its own stem and does not replace that one.

