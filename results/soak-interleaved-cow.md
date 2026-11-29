# The three arms, repeated and rotated on the shipped index (interleaved-cow)

Command: `python -m bench.sweep --interleave-summary interleaved-cow` · commit `e660aa6`

One 10-minute session per arm could not separate a 2-3 ms split from a 6.5 ms session shift (M30). Each round here runs all three arms back to back in a rotated order, so a slow patch of the host lands on a different arm each time, and a median over the rounds absorbs the rest.

## control

| round | p95 ms | sustained rps | served documents | reload checks |
|---|---|---|---|---|
| 1 | 22.47 | 909.3 | 18 | 593 |
| 2 | 26.72 | 770.6 | 18 | 593 |
| 3 | 21.67 | 936.4 | 18 | 593 |
| **median** | **22.47** | 909.3 | 18 | |

Range 21.67-26.72 ms over 3 rounds.

## writer

| round | p95 ms | sustained rps | served documents | reload checks |
|---|---|---|---|---|
| 1 | 23.73 | 854.2 | 48 | 592 |
| 2 | 30.08 | 692.5 | 48 | 591 |
| 3 | 24.14 | 844.6 | 48 | 592 |
| **median** | **24.14** | 844.6 | 48 | |

Range 23.73-30.08 ms over 3 rounds.

## pregrown

| round | p95 ms | sustained rps | served documents | reload checks |
|---|---|---|---|---|
| 1 | 30.33 | 680.0 | 48 | 592 |
| 2 | 33.20 | 630.0 | 48 | 592 |
| 3 | 24.61 | 823.7 | 48 | 592 |
| **median** | **30.33** | 680.0 | 48 | |

Range 24.61-33.20 ms over 3 rounds.

## Verdict

**The split is dropped.** The arms read control 22.47 (21.67-26.72), writer 24.14 (23.73-30.08) and pre-grown 30.33 (24.61-33.20); the medians order as the model expects but the ranges overlap, so writing and view size stay one bracket rather than two terms. What the reports quote is the counted reload (on its own thread since M31, so zero per request) and the bracket, and L23 records the remaining question rather than a number.
