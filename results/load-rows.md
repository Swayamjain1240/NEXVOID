# The shared grow under load — two servers, arms swapped (L23, M40, M42)

Command: `python -m bench.loadrows --seconds 120 --users 10` · commit `f02cf11` · platform: Windows-11-10.0.26300-SP0

2 rounds of 120 s, 10 unpaced users, one client process per user with persistent keep-alive connections. Each round boots two servers over two copies of the same database, one per arm, and swaps which server holds which arm: `shared_refresh` is read at boot, so a server cannot hold both. A writer on its own connections appends the same generated document to both databases every 5 s, so both views grow through the same appends. Every query is timed on both servers back to back, with the order alternating per query.

| round | server A | server B | p95 A ms | p95 B ms | pairs | difference A-B ms | standard error ms | failures A/B |
|---|---|---|---|---|---|---|---|---|
| 1 | copy | shared | 22.25 | 22.08 | 58142 | +0.008 | 0.036 | 0/0 |
| 2 | shared | copy | 22.53 | 22.24 | 57709 | +0.101 | 0.037 | 0/0 |

## Crossover

| quantity | value |
|---|---|
| grow's cost, copy minus shared | **-0.046 ms** |
| two servers' own offset | +0.054 ms |
| floor, 95% on the grow's cost | 0.0506 ms |
| per-round fits, A-B in each round | +0.008 and +0.101 ms |
| documents appended per arm | 24 |
| failures, both arms, both rounds | 0 |

## Interpretation

- **The load path does not resolve it.** Query p95 reads 22.24 ms after a copied grow and 22.30 ms after a shared one; the crossover puts the grow's cost at **-0.05 ms** against a **0.05 ms** floor. It also puts the two servers' own offset at +0.05 ms, which the crossover removes and the floor cannot: the swapping is what keeps this a reading of the grow rather than of the machine's two ports. So the copy is not replaced on this evidence - the memory saving stays a reading, and the load path is only bounded.
- **What the cancellation assumes.** The two servers' offset is assumed not to move between rounds; their per-round fits differ by -0.09 ms, which is a bound on that assumption rather than a measurement of it. The floor carries the per-query standard error of each round, not this drift.
- **One machine, synthetic corpus.** The corpus is generated text over a 300-word vocabulary at 34 chunks, grown by 24 appends, so the block count is representative and the text is not. The crossover assumes the two rounds meet the same host conditions, which `results/noise-floor.md` says is the thing this machine cannot check.

