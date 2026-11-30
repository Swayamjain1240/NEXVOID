# What a copy-on-write grow costs in memory, at 10000 chunks (M33, L23)

Command: `python -m bench.memory` · commit `eeddb00` · platform: Windows-11-10.0.26300-SP0

10 grows of 5 generated documents, each measured three times on one process: before the grow, while the old view is still referenced (both structures alive), and after the old view is dropped and collected.

| round | chunks added | grow ms | vector matrix before | RSS before MB | RSS, both alive MB | RSS after MB | held MB |
|---|---|---|---|---|---|---|---|
| 1 | 15 | 541.68 | 39.3 | 494.2 | 553.3 | 514.0 | 39.3 |
| 2 | 15 | 517.18 | 39.3 | 514.0 | 555.0 | 515.7 | 39.3 |
| 3 | 15 | 768.73 | 39.4 | 515.7 | 555.9 | 516.6 | 39.4 |
| 4 | 15 | 479.26 | 39.4 | 516.6 | 556.9 | 517.4 | 39.4 |
| 5 | 15 | 465.98 | 39.5 | 517.4 | 557.5 | 518.0 | 39.5 |
| 6 | 15 | 532.20 | 39.6 | 518.0 | 558.4 | 518.9 | 39.6 |
| 7 | 15 | 549.70 | 39.6 | 518.9 | 558.9 | 519.2 | 39.6 |
| 8 | 15 | 403.79 | 39.7 | 519.2 | 559.8 | 520.2 | 39.7 |
| 9 | 15 | 485.23 | 39.7 | 520.2 | 560.2 | 520.4 | 39.7 |
| 10 | 15 | 501.86 | 39.8 | 520.4 | 560.6 | 520.8 | 39.8 |

## Interpretation

- **Holding two structures costs 39.5 MB**, and the vector matrix being copied is 39.3 MB: the copy *is* the matrix. At this size the second chunk list, token list, idf dict and postings dict that L23 also names come to under 0.1 MB between them, below what these readings resolve. It is held for the length of one grow - median **509.5 ms**, max 768.7 ms - and released inside the same round: RSS reads 494.2 -> 553.3 -> 514.0 MB.
- **The first grow leaves more behind than the rest.** Round 1 leaves +19.8 MB resident after the old view is dropped, because the first refresh also builds the caches and ranker features the later rounds reuse; rounds 2-10 leave +0.3 to +1.7 MB, which is 15 new chunks and allocator retention rather than the copy. Over all 10 rounds the resident set went 494.2 -> 520.8 MB (+26.6 MB) while the corpus grew by 150 chunks, so nothing accumulates per grow.
- **A copy is 8% of the process at this size** (39.5 MB against a 494 MB resident set). Carry that percentage rather than the megabytes: the matrix scales with chunks x dimensions and the rest of the set does not, so the share falls as the corpus grows.
- **The same grow, timed two ways.** `results/scale.md` reports 575 ms to append five documents at this size, store read included; here the copy alone is 510 ms, with the ingest that precedes it timed separately. The two agree on order of magnitude and neither is subtracted from the other.
- **Read the shape, not the megabytes.** The absolute figures belong to this 10000-chunk synthetic corpus on this machine; what transfers is the ratio: one matrix copy plus the containers an append touches, held for one grow, then released.
- The corpus is generated text over a 300-word vocabulary, so the matrix size and the postings volume are representative of chunk count rather than of meaning. No quality claim is made here.

