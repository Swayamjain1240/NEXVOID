# The noise floor (M34): the same soak, repeated, and the difference it can call

Command: `python -m bench.noise --repeats 5 --seconds 600 --users 10 --out noise-floor-600-continuous` · commit `a0fbacf`

The same arm, run repeatedly: control, 10 users, no think time (the saturation model), a fresh database and a fresh server process per run, and the same 24 frozen questions across the clients. Nothing varies between the runs except the host and its scheduler, so whatever spread appears is the spread a comparison between two *different* arms has to clear before it is a finding.

## The repeats

| run | requests | p50 ms | p95 ms | p99 ms | rps | 95% bootstrap CI for that run's p95 |
|---|---|---|---|---|---|---|
| 1 | 567627 | 9.88 | 20.96 | 29.36 | 946.2 | [20.80, 21.07] |
| 2 | 578416 | 9.05 | 22.34 | 30.36 | 963.9 | [22.25, 22.52] |
| 3 | 575328 | 9.12 | 22.32 | 30.43 | 958.8 | [22.26, 22.54] |
| 4 | 579267 | 9.02 | 22.33 | 30.37 | 965.4 | [22.16, 22.44] |
| 5 | 580274 | 9.07 | 21.89 | 29.57 | 967.0 | [21.67, 21.94] |
| **median** | | | **22.32** | | 963.9 | |

Across the 5 runs the p95 reads **22.32 ms** (median), **sd 0.59 ms**, range **20.96-22.34 ms** (1.38 ms wide), and a bootstrap over the 5 run values puts the median at **[20.96, 22.34] ms**. Every run answered every request it sent: 0 failures and 0 shed across the set. With k=5 a percentile band over the run values can only return observed values, so that interval reads as the min-max range: it is crude, and it is labelled crude rather than dressed up.

## Drift across the set

The repeats were not interchangeable draws. p95 rose from **20.96 ms** to **21.89 ms** across the 5 runs (**+0.23 ms per run**, not monotone) while throughput rose from **946.2 to 967.0 rps** (**+2.2%**). The runs do not move in one direction, so the spread is not a trend a rotation could cancel: it is the host's own state changing between runs, and no ordering of two arms would have been safe. The sd above therefore averages a trend rather than describing independent noise, and it is a floor, not a guarantee.

## Two intervals, and only one of them is worth quoting

The per-run bootstrap intervals above average **0.28 ms** wide. That is the sampling error of a p95 estimated from hundreds of thousands of requests, and it is the wrong interval for every question this project asks: it assumes the requests are independent draws from one distribution, while in a 600-second run the host drifts, a background process wakes up, and a hundred thousand requests in a row share the same slow patch. The repeats' spread (1.38 ms) is 5.0x that width, so quoting the bootstrap would understate the noise by that factor.

What a comparison needs is the reproducibility spread, and the floor below is built from it.

## The floor

With sd 0.59 ms at 600 s per run, a two-arm comparison at k runs per arm reaches 95% significance when the difference exceeds `t(0.975, 2k-2) * sd * sqrt(2/k)`:

| k runs per arm | called significant | 80% power |
|---|---|---|
| 3 | **1.34 ms** | 1.80 ms |
| 5 | **0.86 ms** | 1.20 ms |
| 7 | **0.69 ms** | 0.97 ms |
| 10 | **0.55 ms** | 0.78 ms |
| 14 | **0.47 ms** | 0.66 ms |

At this session's own k=5 the floor is **0.86 ms** for a difference called significant, and **1.20 ms** for one the protocol would find 4 times in 5. A delta below that is not evidence; it is the host. This set's own numbers are the price of a 10-minute comparison, and they are 2x the 300 s floor of 0.40 ms: the longer the run, the more time the host has to move while it is being measured.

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
- **A different duration.** The floor is stated for 600 s per run. A shorter run has fewer requests to average drift over; a longer one has more time for the slow drift to act. The 300 s protocol is measured in `results/noise-floor.md`, and it is the finer floor of the two: a quiet five-minute run has less time to move.
- **Any comparison whose two arms differ in more than the code** - a different corpus, a different load model or a different machine needs its own repeat set.

