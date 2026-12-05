# Sharing the vector rows instead of copying them, at 10050 chunks (M40, L23)

Command: `python -m bench.copyrows --out copy-rows-paired` · commit `22c8121` · platform: Windows-11-10.0.26300-SP0

Measured at 10050 chunks (3350 documents), the base before the grows.

2 rounds of 10 grows of 5 generated documents per arm, both arms grown alternately so both meet the same host conditions, each on its own copy of the same database and its own view. Every grow is read three times on one process: before it, while the old view is still referenced (both structures alive), and after the old view is dropped and collected. After the grows both views are alive at once and every query is timed on both arms back to back, alternating which arm goes first: 5 repeats of 1000 queries per arm.

| round | arm | blocks | vector matrix MB | grow ms median | grow ms max | held MB median | held MB max | query p95 ms, median of repeats |
|---|---|---|---|---|---|---|---|---|
| 1 | vstack | 1 | 39.8 | 325.4 | 379.0 | 39.5 | 39.8 | 42.96 |
| 1 | shared | 11 | 39.8 | 316.9 | 367.2 | 0.0 | 0.0 | 43.74 |
| 2 | vstack | 1 | 39.8 | 363.6 | 531.5 | 39.5 | 42.3 | 41.76 |
| 2 | shared | 11 | 39.8 | 347.4 | 636.2 | 0.0 | 0.0 | 40.83 |

The 5 pooled p95s behind each median, and the paired difference they give:

| round | arm | p95 ms, repeats 1-5 |
|---|---|---|
| 1 | vstack | 38.75 · 44.73 · 42.96 · 41.62 · 54.11 |
| 1 | shared | 38.65 · 44.42 · 43.74 · 41.33 · 53.24 |
| 2 | vstack | 42.19 · 41.64 · 39.16 · 41.76 · 60.24 |
| 2 | shared | 40.77 · 40.83 · 39.31 · 40.95 · 56.59 |

| round | paired differences ms, repeats 1-5 | mean | range |
|---|---|---|---|
| 1 | -0.10 · -0.32 · +0.78 · -0.29 · -0.86 | -0.16 | 1.64 |
| 2 | -1.42 · -0.80 · +0.15 · -0.81 · -3.65 | -1.31 | 3.80 |

## Interpretation

- **The copy is gone.** A copied grow holds **39.5 MB** at 10050 chunks, against a 39.8 MB vector matrix; a shared grow holds **0.0 MB**, which is the new block for 5 documents and the containers an append touches. Over 10 grows that is 39.5 MB saved per grow, and it is the number `results/memory.md` priced: the copy was the matrix.
- **The blocks are the price.** A shared view is scored one dot per block, so after 10 appends it carries 11 blocks against one matrix, and its grow time is 332.2 ms against 344.5 ms for the copy.
- **The request path does not resolve it.** Query p95 reads 42.36 ms after a copied grow and 42.28 ms after a shared one: a difference of **-0.73 ms** against a **0.84 ms** floor, the half-width of the 95% interval on the mean of 10 paired differences. The blocks' cost is no larger than this run can resolve, and a smaller one is not excluded: the floor is a limit on what can be read, not a measurement of zero. So the copy is not replaced on this evidence - the 39.5 MB per grow is a reading, while the request-path difference is only bounded. `refresh(shared=True)` exists and is off by default.
- **Read the shape, not the megabytes.** These are this 10050-chunk synthetic corpus on this machine. What transfers is the ratio: the matrix copy disappears and the per-grow cost becomes the new rows plus one more block on the request path.
- **Why there are two reports.** `results/copy-rows.md` measured the same two arms on the same corpus and priced the same memory; what it could not do was resolve the tail. Its 69.72 ms within-arm floor was the price of five sequential 200-query blocks, not of the arms' difference - this report's floor is 0.84 ms because the arms are interleaved, each p95 pools 1000 queries, and the bound is the 95% interval on the mean of the 10 paired differences rather than a range over single points (the range of the per-round means, 1.15 ms, is printed as a drift check and is not the floor). The first report stands as the measurement it was; this one is the comparison it was meant to make.
- **Why the default is still the copy.** Every committed latency report (`results/bench.md`, `results/soak*.md`, `results/perf-m22.md`) belongs to the code that takes the copy. Switching the default would move numbers those reports do not describe, so the shared grow is opt-in and this report prices it.
- The corpus is generated text over a 300-word vocabulary, so the matrix size and the number of blocks are representative of chunk count rather than of meaning. No quality claim is made here.

