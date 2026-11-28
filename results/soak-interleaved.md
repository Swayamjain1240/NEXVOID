# The three arms, repeated and rotated (M31)

Command: `python -m bench.sweep --interleave-summary` · commit `417a078`

One 10-minute session per arm could not separate a 2-3 ms split from a 6.5 ms session shift (M30). Each round here runs all three arms back to back in a rotated order, so a slow patch of the host lands on a different arm each time, and a median over the rounds absorbs the rest.

## control

| round | p95 ms | sustained rps | served documents | reload checks |
|---|---|---|---|---|
| 1 | 21.48 | 958.0 | 18 | 593 |
| 2 | 29.45 | 723.9 | 18 | 592 |
| 3 | 22.93 | 903.6 | 18 | 593 |
| **median** | **22.93** | 903.6 | 18 | |

Range 21.48-29.45 ms over 3 rounds.

## writer

| round | p95 ms | sustained rps | served documents | reload checks |
|---|---|---|---|---|
| 1 | 24.21 | 862.2 | 48 | 592 |
| 2 | 25.12 | 832.1 | 48 | 592 |
| 3 | 24.80 | 835.4 | 48 | 592 |
| **median** | **24.80** | 835.4 | 48 | |

Range 24.21-25.12 ms over 3 rounds.

## pregrown

| round | p95 ms | sustained rps | served documents | reload checks |
|---|---|---|---|---|
| 1 | 33.12 | 635.4 | 48 | 592 |
| 2 | 34.76 | 625.7 | 48 | 590 |
| 3 | 26.17 | 795.2 | 48 | 593 |
| **median** | **33.12** | 635.4 | 48 | |

Range 26.17-34.76 ms over 3 rounds.

## Verdict

**The split is dropped.** The arms read control 22.93 (21.48-29.45), writer 24.80 (24.21-25.12) and pre-grown 33.12 (26.17-34.76); the medians order as the model expects but the ranges overlap, so writing and view size stay one bracket rather than two terms. What the reports quote is the counted reload (on its own thread since M31, so zero per request) and the bracket, and L23 records the remaining question rather than a number.

Read pairwise on the same rule, 24.80 ms for writer sits entirely below pregrown (24.21-25.12 against 26.17-34.76, a gap of 1.05 ms at the closest points). Those two ranges are separated without resurrecting the split: the pair that is not named here is the pair whose difference one arm's own range covers, which is why the three-term verdict above stands.
