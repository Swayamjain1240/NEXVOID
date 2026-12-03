# The noise floor (M34): the same soak, repeated, and the difference it can call

Command: `python -m bench.noise --repeats 5 --seconds 600 --users 10 --out noise-floor-600` · commit `535fa4b`

The same arm, run repeatedly: control, 10 users, no think time (the saturation model), a fresh database and a fresh server process per run, and the same 24 frozen questions across the clients. Nothing varies between the runs except the host and its scheduler, so whatever spread appears is the spread a comparison between two *different* arms has to clear before it is a finding.

## The repeats

| run | requests | p50 ms | p95 ms | p99 ms | rps | 95% bootstrap CI for that run's p95 |
|---|---|---|---|---|---|---|
| 1 | 343048 | 14.95 | 38.81 | 56.80 | 571.7 | [38.45, 39.04] |
| 2 | 440791 | 11.70 | 28.98 | 42.73 | 734.6 | [28.72, 29.09] |
| 3 | 596655 | 8.82 | 20.97 | 28.20 | 994.4 | [20.82, 21.08] |
| 4 | 600367 | 8.83 | 20.65 | 27.75 | 1000.5 | [20.53, 20.77] |
| 5 | 576729 | 9.17 | 21.91 | 29.44 | 961.3 | [21.75, 21.96] |
| **median** | | | **21.91** | | 961.3 | |

Across the 5 runs the p95 reads **21.91 ms** (median), **sd 7.80 ms**, range **20.65-38.81 ms** (18.17 ms wide), and a bootstrap over the 5 run values puts the median at **[20.65, 38.81] ms**. Every run answered every request it sent: 0 failures and 0 shed across the set. With k=5 a percentile band over the run values can only return observed values, so that interval reads as the min-max range: it is crude, and it is labelled crude rather than dressed up.

The set was not continuous: the longest idle between two runs was **27.4 h** (a resumed set), so that pair also spans whatever the host did while nothing was loading it. A break can only widen the spread, so the floor below is if anything conservative, and it is the same session-to-session movement L19 warns about.

## Drift across the set

The repeats were not interchangeable draws. p95 fell from **38.81 ms** to **21.91 ms** across the 5 runs (**-4.22 ms per run**, not monotone) while throughput rose from **571.7 to 961.3 rps** (**+68.1%**). The runs do not move in one direction, so the spread is not a trend a rotation could cancel: it is the host's own state changing between runs, and no ordering of two arms would have been safe. The sd above therefore averages a trend rather than describing independent noise, and it is a floor, not a guarantee.

The last three repeats, run back to back once the host had settled, spanned **1.27 ms** (20.65-21.91 ms, sd **0.66 ms**). That is the tail of the set, not the set: the spread above is what letting the host idle before the first repeat adds to it. Three settled repeats at 600 s can call **1.49 ms**, so a p95 difference of a few milliseconds between two arms measured that way is not run-to-run noise - it is the session, and the set above is the honest price of ignoring that.

## Two intervals, and only one of them is worth quoting

The per-run bootstrap intervals above average **0.33 ms** wide. That is the sampling error of a p95 estimated from hundreds of thousands of requests, and it is the wrong interval for every question this project asks: it assumes the requests are independent draws from one distribution, while in a 600-second run the host drifts, a background process wakes up, and a hundred thousand requests in a row share the same slow patch. The repeats' spread (18.17 ms) is 54.4x that width, so quoting the bootstrap would understate the noise by that factor.

What a comparison needs is the reproducibility spread, and the floor below is built from it.

## The floor

With sd 7.80 ms at 600 s per run, a two-arm comparison at k runs per arm reaches 95% significance when the difference exceeds `t(0.975, 2k-2) * sd * sqrt(2/k)`:

| k runs per arm | called significant | 80% power |
|---|---|---|
| 3 | **17.68 ms** | 23.67 ms |
| 5 | **11.38 ms** | 15.76 ms |
| 7 | **9.08 ms** | 12.72 ms |
| 10 | **7.28 ms** | 10.28 ms |
| 14 | **6.15 ms** | 8.69 ms |

At this session's own k=5 the floor is **11.38 ms** for a difference called significant, and **15.76 ms** for one the protocol would find 4 times in 5. A delta below that is not evidence; it is the host. This set's own numbers are the price of a 10-minute comparison, and they are 28x the 300 s floor of 0.40 ms: the longer the run, the more time the host has to move while it is being measured.

The same arithmetic applied to the nine committed 10-minute runs (three rounds per arm) is in the table below, because that is the protocol the existing reports used.

## Which of the committed comparisons actually separate

The nine 10-minute arms (`results/soak-interleaved-cow.md`) have a pooled within-arm sd of **3.61 ms** over their three rounds each at 600 s, so a 3-run comparison on this machine can call a difference of **8.19 ms** and no smaller.

| comparison | delta | floor, as committed | floor, 3 repeats at 600 s | separates on the measured floor? |
|---|---|---|---|---|
| writer - control (10 min, 3 rounds each) | +1.67 ms | 8.19 ms | 17.68 ms | no |
| pregrown - control (10 min, 3 rounds each) | +7.86 ms | 8.19 ms | 17.68 ms | no |
| pregrown - writer (10 min, 3 rounds each) | +6.19 ms | 8.19 ms | 17.68 ms | no |

**The withdrawal holds on the floor it was made on.** The smallest pair, writer - control, is +1.67 ms against an 8.19 ms floor; the largest, pregrown - control, is +7.86 ms, still under it. The report that dropped the split did not lose a real effect - it declined to call a difference its protocol could not resolve, and the arithmetic now says so out loud.
The measured floor is **17.68 ms**, and no pair clears it either, so the withdrawal holds on both.

**The two spreads are different quantities.** The 600 s set prices a 3-run comparison at **17.68 ms** (sd 7.80 ms); the committed nine arms price it at **8.19 ms** (pooled sd 3.61 ms), 2.2x wider.
Nearly all of that gap is the 27.4 h the host sat idle before the set's first repeat: its last three, run back to back, spread 1.27 ms (sd 0.66) and would call 1.49 ms. So the committed 3.61 ms sits between the two - 5.5x the settled tail and well under this set's own 7.80 ms - which is the answer this floor was built to give: a spread of a few milliseconds across three rounds is not run-to-run noise, it is the session moving, and rotating three rounds does not remove all of it. A 10-minute comparison should be planned on the wider number, and a pair that clears one floor and not the other is a question, not a finding.

Reading the other committed comparisons against the same standard:

| comparison | difference | source | verdict |
|---|---|---|---|
| naive vs shipped index, mean | 2.21x (2.0-2.9x across invocations) | `results/perf-m22.md` | **separates** - the ratio is an order of magnitude above the floor, and its own range is already the honest way to quote it |
| incremental append vs rebuild, 10k chunks | 575 ms vs 11,311 ms (19.7x) | `results/scale.md` | **separates** - the append moved 575-1,469 ms between sessions, and even the worst of it is 8x under the rebuild |
| cache hit vs cache off, p50 | 1.64 vs 2.39 ms | `results/cache.md` | **not on this floor** - a 240-request sequential harness, not a 10-user soak; the report already declines the p95 for the same reason |
| reload check before vs after M30 | 3,031 vs 1,793 ms over 600 checks | L23 | **not on this floor** - exact counters from one run, not a latency distribution; the per-request p50s (3.45 vs 1.46 ms) are a share of that total, and the comparison rests on the counts |
| holding a copy vs the matrix alone, 10k chunks | 39.5 vs 39.3 MB | `results/memory.md` | **a magnitude claim, not a difference test** - the two agree to 0.2 MB, which is what "the copy is the matrix" asserts, and the report says the remainder is below what those readings resolve |

## What this floor does not cover

- **Day-to-day drift.** This set already crosses one: 27.4 h idle between two of its repeats, so its sd contains a session break and is the wider floor. The second-session report (`results/bench-second-session.md`) moved a 10-user p95 from 18.19 to 17.35 ms and shed 4.4% at 50 users where the canonical run shed nothing. A floor that does not cross a break is a lower bound on the noise, not the noise itself.
- **Other machines and operating systems.** L13 and L19 already say the absolute numbers do not transfer; the floor does not either.
- **A different duration.** The floor is stated for 600 s per run. A shorter run has fewer requests to average drift over; a longer one has more time for the slow drift to act. The 300 s protocol is measured in `results/noise-floor.md`, and it is the finer floor of the two: a quiet five-minute run has less time to move.
- **Any comparison whose two arms differ in more than the code** - a different corpus, a different load model or a different machine needs its own repeat set.

