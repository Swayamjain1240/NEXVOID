# Sharing the vector rows instead of copying them, at 10000 chunks (M40, L23)

Command: `python -m bench.copyrows` · commit `08d6bfb` · platform: Windows-11-10.0.26300-SP0

Measured at 10050 chunks (3350 documents).

2 rounds of 10 grows of 5 generated documents per arm, each arm on its own copy of the same database, in a rotated order. Every grow is read three times on one process: before it, while the old view is still referenced (both structures alive), and after the old view is dropped and collected.

| round | arm | blocks | vector matrix MB | grow ms median | grow ms max | held MB median | held MB max | query p95 before ms | query p95 after ms | p95 spread, repeats |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | vstack | 1 | 39.3 | 436.4 | 472.1 | 39.5 | 39.8 | 44.86 | 42.24 | 5.77 |
| 1 | shared | 11 | 39.3 | 428.1 | 519.6 | 0.0 | 0.0 | 49.23 | 46.77 | 69.72 |
| 2 | shared | 11 | 39.3 | 426.6 | 584.8 | 0.0 | 0.0 | 43.99 | 41.67 | 6.12 |
| 2 | vstack | 1 | 39.3 | 440.6 | 573.3 | 39.5 | 39.8 | 43.32 | 49.06 | 11.05 |

## Interpretation

- **The copy is gone.** A copied grow holds **39.5 MB** at 10000 chunks, against a 39.3 MB vector matrix; a shared grow holds **0.0 MB**, which is the new block for 5 documents and the containers an append touches. Over 10 grows that is 39.5 MB saved per grow, and it is the number `results/memory.md` priced: the copy was the matrix.
- **The blocks are the price.** A shared view is scored in one dot per block, so after 10 appends it carries 11 blocks against one matrix, and its grow time is 427.4 ms against 438.5 ms for the copy.
- **The request path does not show it.** Query p95 reads 44.09 ms on the built view, 45.65 ms after a copied grow and 44.22 ms after a shared one: a difference of **-1.43 ms**, against a within-arm spread of up to 69.72 ms measured here in 5 repeats of 200 queries. The blocks' cost is no larger than this run can resolve, and a smaller one is not excluded: the floor is a limit on what can be read, not a measurement of zero. So the copy is not replaced on this evidence - the 39.5 MB per grow is a reading, while the request-path difference is only bounded. `refresh(shared=True)` exists and is off by default.
- **Read the shape, not the megabytes.** These are this 10000-chunk synthetic corpus on this machine. What transfers is the ratio: the matrix copy disappears and the per-grow cost becomes the new rows plus one more block on the request path.
- **Why the default is still the copy.** Every committed latency report (`results/bench.md`, `results/soak*.md`, `results/perf-m22.md`) belongs to the code that took the copy. Switching the default would move numbers those reports do not describe, so the shared grow is opt-in and this report prices it.
- The corpus is generated text over a 300-word vocabulary, so the matrix size and the number of blocks are representative of chunk count rather than of meaning. No quality claim is made here.

