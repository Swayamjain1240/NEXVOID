# Where the soak's +11.2 MB went: the writer arm against a control (M33)

Command: `python -m bench.memory --attribution` · commit `63b3f97` · inputs `results/soak-writer-mem.json`, `results/soak-control-mem.json`

`results/soak-writer-mem.md` ends with a climb it does not attribute. The cheapest discriminator is a run that differs in exactly one thing - ingest - so the same server, users, duration and sampler were run with no writer at all, and the two per-minute series are compared rather than the two totals.

| run | served documents | start MB | minute 1 jump | slope, minutes 2-10 | total |
|---|---|---|---|---|---|
| writer (30 appends) | 18 -> 48 | 38.7 | +5.1 MB | **+0.68 MB/min** | +11.2 MB |
| control (no ingest) | 18 -> 18 | 38.2 | +4.3 MB | **+0.05 MB/min** | +4.9 MB |

Both runs jump by about four to five megabytes in their first minute and then settle; that part is process-wide and has nothing to do with ingest - it is the lazily built per-request structures every serviced process pays once. After the first minute they part: the control is nearly flat (+0.05 MB/min after warm-up; 4.9 MB in total, 4.3 of it in the first minute) while the writer climbs +0.68 MB/min.

**The difference is the ingest.** Over the 9 minutes after warm-up the writer's slope is +0.64 MB/min above the control's, which is about **5.7 MB** of the writer run's 11.2 MB, or roughly **0.19 MB per appended document** across the 30 appends that took the served corpus from 18 to 48 documents.

That is not a leak, and the report should not call it one: the process is serving a corpus nearly three times the size it started with, and the view it serves grows with the chunks it holds. What this report carries forward is that the soak's climb is *data plus warm-up*, both of which scale with the corpus and neither of which accumulates per request - which is the class the +11.2 MB was ever able to mean.

The parts add up: 5.1 MB of warm-up, 5.7 MB of ingest-correlated growth and about 0.4 MB of drift and rounding account for the 11.2 MB.

Two limits belong with it. The runs are different sessions, so the comparison is between slopes and not between absolute sets, and the two start points differ by 0.5 MB. And a ten-minute window cannot separate a slow per-append cost from a per-grow one: 30 appends is too few to fit a curve, so `results/memory.md` remains the place the copy's cost is measured and this report is about where the soak's slope comes from.

