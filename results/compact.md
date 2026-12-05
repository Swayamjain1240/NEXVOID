# Reclaiming the tombstones a write leaves (L21, M45)

Command: `python -m bench.compact` · commit `851a49c` · platform: Windows-11-10.0.26300-SP0

At each level one document in ten is deleted and one in ten is re-ingested at its unchanged effective date, one `refresh()` tombstones both, and `HybridIndex.compact` then rebuilds the tenant's view and swaps it in. Only the vector rows are weighed: the token sets, posting lists and document lengths are held too, but they are under 0.1 MB beside the matrix (L23).

| chunks | documents | deleted | re-ingested | dead rows | held MB | compact ms | after MB | reclaimed MB | MB/s |
|---|---|---|---|---|---|---|---|---|---|
| 34 | 18 | 1 | 1 | 4 | 0.15 | 50.9 | 0.14 | 0.02 | 0.32 |
| 1053 | 351 | 35 | 35 | 210 | 4.74 | 1064.2 | 3.88 | 0.86 | 0.81 |
| 10053 | 3351 | 335 | 335 | 2010 | 45.29 | 11099.1 | 37.06 | 8.23 | 0.74 |

## Interpretation

- **Compaction costs what the rebuild costs.** The last level spent **11099 ms** to rebuild **9048** live rows, the cold start's work, because it is the same build: this is a rebuild performed for one tenant, not a new mechanism. It reclaimed **8.23 MB** at **0.74 MB/s**.
- **What a write leaves.** The 2010 dead rows are **18%** of the rows the view held, and they come from 335 deletions and 335 re-ingests: **12.3 KB** of vector rows per document, against the 242 ms a re-ingest and 226 ms a deletion cost at this size (`results/scale-m43.md`). Nothing reclaims them until this rebuild, so a long-lived view only grows in memory - the trade L21 records.
- **The swap is the growth's.** `compact` builds a new view and assigns it, so a request that already holds the old one finishes against it; no request path calls it, and nothing schedules it. What it does not touch is the answer cache, whose key already carries the corpus fingerprint (M39).
- **The shape of the trade.** Reclaiming is paid for in rebuild time, not request time: 11.1 s at 10053 chunks buys back 8.2 MB, which is the memory a view grows by while writes keep landing. A schedule that compacts more often pays that rebuild more often, so the useful schedule is set by how fast the tombstones accumulate, not by the clock.

- At 34 chunks the re-ingested document is a real one, so its chunk count changes and the old ids are missing instead of re-ingested: the tombstones are the same kind, the row counts are not the synthetic three. `results/compact.md` says so in its own row rather than smoothing it over.

- The synthetic levels are generated text over a 300-word vocabulary: good for weighing rows, meaningless for answer quality (L10).

