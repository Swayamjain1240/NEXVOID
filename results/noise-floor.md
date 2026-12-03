# The noise floor (M34): the same soak, repeated, and the difference it can call

Command: `python -m bench.noise --repeats 5 --seconds 300 --users 10` · commit `535fa4b`

The same arm, run repeatedly: control, 10 users, no think time (the saturation model), a fresh database and a fresh server process per run, and the same 24 frozen questions across the clients. Nothing varies between the runs except the host and its scheduler, so whatever spread appears is the spread a comparison between two *different* arms has to clear before it is a finding.

## The repeats

| run | requests | p50 ms | p95 ms | p99 ms | rps | 95% bootstrap CI for that run's p95 |
|---|---|---|---|---|---|---|
| 1 | 293559 | 8.87 | 22.07 | 30.05 | 978.4 | [21.93, 22.25] |
| 2 | 289169 | 9.02 | 22.41 | 30.34 | 963.7 | [22.38, 22.65] |
| 3 | 288350 | 9.06 | 22.44 | 30.50 | 961.0 | [22.35, 22.63] |
| 4 | 285453 | 9.18 | 22.52 | 30.50 | 951.4 | [22.44, 22.72] |
| 5 | 281662 | 9.27 | 22.84 | 31.22 | 938.8 | [22.75, 22.99] |
| **median** | | | **22.44** | | 961.0 | |

Across the 5 runs the p95 reads **22.44 ms** (median), **sd 0.28 ms**, range **22.07-22.84 ms** (0.78 ms wide), and a bootstrap over the 5 run values puts the median at **[22.07, 22.84] ms**. Every run answered every request it sent: 0 failures and 0 shed across the set. With k=5 a percentile band over the run values can only return observed values, so that interval reads as the min-max range: it is crude, and it is labelled crude rather than dressed up.

## Drift across the set

The repeats were not interchangeable draws. p95 rose from **22.07 ms** to **22.84 ms** across the 5 runs (**+0.19 ms per run**, monotone) while throughput fell from **978.4 to 938.8 rps** (**-4.0%**). That is the host warming or throttling under its own steady load, and it is why an unrepeated A-then-B comparison is biased - the second arm is always the later one - and why the interleaved report rotates the order of its arms (`results/soak-interleaved-cow.md`): rotation turns a one-directional drift into noise the round spread already covers. The sd above therefore averages a trend rather than describing independent noise, and it is a floor, not a guarantee.

## Two intervals, and only one of them is worth quoting

The per-run bootstrap intervals above average **0.28 ms** wide. That is the sampling error of a p95 estimated from hundreds of thousands of requests, and it is the wrong interval for every question this project asks: it assumes the requests are independent draws from one distribution, while in a 300-second run the host drifts, a background process wakes up, and a hundred thousand requests in a row share the same slow patch. The repeats' spread (0.78 ms) is 2.8x that width, so quoting the bootstrap would understate the noise by that factor.

What a comparison needs is the reproducibility spread, and the floor below is built from it.

## The floor

With sd 0.28 ms at 300 s per run, a two-arm comparison at k runs per arm reaches 95% significance when the difference exceeds `t(0.975, 2k-2) * sd * sqrt(2/k)`:

| k runs per arm | called significant | 80% power |
|---|---|---|
| 3 | **0.63 ms** | 0.84 ms |
| 5 | **0.40 ms** | 0.56 ms |
| 7 | **0.32 ms** | 0.45 ms |
| 10 | **0.26 ms** | 0.36 ms |
| 14 | **0.22 ms** | 0.31 ms |

At this session's own k=5 the floor is **0.40 ms** for a difference called significant, and **0.56 ms** for one the protocol would find 4 times in 5. A delta below that is not evidence; it is the host. The 300 s floor does not transfer to a 10-minute comparison: at that length the committed nine arms spread differently (next section), so the longer protocol has to be priced on its own numbers.

The same arithmetic applied to the nine committed 10-minute runs (three rounds per arm) is in the table below, because that is the protocol the existing reports used.

## Which of the committed comparisons actually separate

The nine 10-minute arms (`results/soak-interleaved-cow.md`) have a pooled within-arm sd of **3.61 ms** over their three rounds each at 600 s, so a 3-run comparison on this machine can call a difference of **8.19 ms** and no smaller.

| comparison | delta | floor (3 runs) | separates? |
|---|---|---|---|
| writer - control (10 min, 3 rounds each) | +1.67 ms | 8.19 ms | no |
| pregrown - control (10 min, 3 rounds each) | +7.86 ms | 8.19 ms | no |
| pregrown - writer (10 min, 3 rounds each) | +6.19 ms | 8.19 ms | no |

**The withdrawal holds on the floor it was made on.** The smallest pair, writer - control, is +1.67 ms against an 8.19 ms floor; the largest, pregrown - control, is +7.86 ms, still under it. The report that dropped the split did not lose a real effect - it declined to call a difference its protocol could not resolve, and the arithmetic now says so out loud.
The measured floor is **1.34 ms**, and it does not price these pairs: it was measured on back-to-back repeats, while the arms were rotated through a session that ran the other two, so the split stays dropped on their own floor.

**The two spreads are different quantities.** The 600 s set prices a 3-run comparison at **1.34 ms** (sd 0.59 ms); the committed nine arms price it at **8.19 ms** (pooled sd 3.61 ms), 6.1x wider. That is not the same protocol: the 600 s set ran the same arm back to back inside the hour, while each of the nine was rotated through a session that also ran the other two, so its rounds sat minutes apart. A floor measured on back-to-back repeats cannot price a rotated comparison - it would call a difference of 1.34 ms that the arms' own 3.61 ms spread cannot support - so **8.19 ms** stays the floor for these pairs, and 1.34 ms is the floor for a set run back to back.

Reading the other committed comparisons against the same standard:

| comparison | difference | source | verdict |
|---|---|---|---|
| naive vs shipped index, mean | 2.21x (2.0-2.9x across invocations) | `results/perf-m22.md` | **separates** - the ratio is an order of magnitude above the floor, and its own range is already the honest way to quote it |
| incremental append vs rebuild, 10k chunks | 575 ms vs 11,311 ms (19.7x) | `results/scale.md` | **separates** - the append moved 575-1,469 ms between sessions, and even the worst of it is 8x under the rebuild |
| cache hit vs cache off, p50 | 1.64 vs 2.39 ms | `results/cache.md` | **not on this floor** - a 240-request sequential harness, not a 10-user soak; the report already declines the p95 for the same reason |
| reload check before vs after M30 | 3,031 vs 1,793 ms over 600 checks | L23 | **not on this floor** - exact counters from one run, not a latency distribution; the per-request p50s (3.45 vs 1.46 ms) are a share of that total, and the comparison rests on the counts |
| holding a copy vs the matrix alone, 10k chunks | 39.5 vs 39.3 MB | `results/memory.md` | **a magnitude claim, not a difference test** - the two agree to 0.2 MB, which is what "the copy is the matrix" asserts, and the report says the remainder is below what those readings resolve |

## What this floor does not cover

- **Day-to-day drift.** These repeats share one session, one boot, one power state. The second-session report (`results/bench-second-session.md`) moved a 10-user p95 from 18.19 to 17.35 ms and shed 4.4% at 50 users where the canonical run shed nothing. Treat this as a lower bound on the noise.
- **Other machines and operating systems.** L13 and L19 already say the absolute numbers do not transfer; the floor does not either.
- **A different duration.** The floor is stated for 300 s per run. A shorter run has fewer requests to average drift over; a longer one has more time for the slow drift to act. The 600 s protocol is measured in `results/noise-floor-600-continuous.md`, at **1.34 ms** for three runs against this set's **0.63 ms**: it is the wider floor of the two, because the longer run gives the host more time to move while it is measured.
- **Any comparison whose two arms differ in more than the code** - a different corpus, a different load model or a different machine needs its own repeat set.

