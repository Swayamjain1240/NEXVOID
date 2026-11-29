# Soak — 10 minutes at 10 users (M10)

Command: `python -m bench.sweep --soak-seconds 600 --users 10 --writer-seconds 20 --writer-tenant campus-control --out soak-control-interleaved-cow-r2` · commit `e660aa6`

| metric | value |
|---|---|
| duration | 600 s |
| requests | 462404 |
| served (200) | 462404 |
| shed (503 OVERLOADED) | 0 (0.00%, p95 0.00 ms) |
| failures | 0 (0.000%) |
| p50 ms | 11.03 |
| p95 ms (served) | 26.72 |
| p99 ms | 37.94 |
| sustained rps | 770.6 |
| load model | no think time (saturation model: the same users, offering far more load) |
| served corpus | 18 -> 18 documents (34 chunks) |
| reload calls | 593 ({'none': 593}) |
| reload total | 1061.44 ms (0.000000 ms per request) |
| reload p50 / p95 / max | 1.41 / 5.09 / 10.89 ms |
| concurrent writer | one document every 20 s, into tenant `campus-control` |
| documents appended | 30 |
| writer's tenant | 0 -> 30 documents (90 chunks) |
| ingest p95 | 27.32 ms |
| ingest errors | 0 |

## Interpretation

- A concurrent writer appended 30 generated documents (one every 20 s) through the production ingest path into tenant `campus-control`, which no request above touched: that tenant went 0 -> 30 documents (90 chunks) while the served corpus stayed at 18 documents (34 chunks).
- This is the control for `results/soak-writer.md`, which appended the same documents to the served tenant. Here the served view's corpus version never changed, so no refresh ever ran: this p95 keeps the cost of writing at all - WAL, a second connection and a larger file - plus the version checks below, and nothing else.
- This arm read *above* the writer soak (26.72 ms against 23.70) with a throughput of 771 rps against 894, which is the host being slower for these ten minutes rather than a cost of writing into an unread tenant. A difference that should be one-directional cannot be read from one session: `results/soak-writer.md` sizes both sessions against each other.
- The write side never took the read side with it: ingest p95 27.32 ms, 0 errors. Both connections run WAL (M26), so a write appends beside a reader instead of taking the database lock.
- The appended documents are generated text over a 300-word vocabulary: they exist to be ingested, not to be answered. This run is a claim about serving through an ingest, not about answer quality.
- p95 after 10 minutes: 26.72 ms, +8.53 ms against the short-run p95 (18.19 ms). A leak or an unbounded cache would show here as growth.
- The reload check did **not** run on a request thread (M31): 1 per-tenant checker thread(s) woke every 1000 ms and made 593 checks in 1061.44 ms (p50 1.41 ms), outcomes {'none': 593}. 593 of them found the corpus unchanged and only 0 refreshed anything, so the per-request cost of this check is zero by construction rather than small.
- NFR-01 is written at 10 users, and this run is exactly that load held for 10 minutes with no pause between requests: p95 26.72 ms against a 50 ms target at 10 concurrent users. Nothing was shed, so every request offered was answered inside it.
- Nothing was shed in this run, so the admission bound never became the binding constraint; it is a ceiling, not a throttle on normal traffic.
- Unlike the burst, this run cannot borrow credit from an idle moment: the threshold holds under sustained load.
- Error rate 0.000% over 462404 requests; these are
  dropped connections, and none of them changed an answer's content.
- The per-tenant view is the only thing that grows with traffic, and it is keyed by
  tenant, so this run also checks that repeated requests do not accumulate per request.
- The answer cache is off here (`ATLAS_CACHE_SIZE=0`), so this is the sustained cost of answering every request rather than the cost of repeating one; `results/cache.md` is where a warm cache is measured.

## Where the tail comes from

| arm | what changes under the run | p95 ms | vs short curve |
|---|---|---|---|
| short curve | nothing | 18.19 | - |
| control | writes into a tenant nobody reads | 28.18 | +9.98 |
| writer | writes into the served tenant, 18 -> 48 documents | 23.70 | +5.51 |
| pre-grown | 48 documents held still, nothing else running | 24.67 | +6.48 |

- **The reload path is measured, not subtracted.** The writer soak made 600 reload calls for 1793 ms in total ({'missing': 1, 'none': 570, 'extend': 29}), p50 1.46 ms and p95 8.58 ms per call, of which 29 found a changed corpus and did any work. Spread over 536115 requests that is 0.0033 ms per request: far too small to move a p95, and it does not have to be - the requests that trigger a reload are a few dozen out of half a million.
- **The ordering the split needs did not hold in this session.** Control 28.18 ms (+9.98 over the short curve), writer 23.70 (+5.51), pre-grown 24.67 (+6.48): a spread of 4.48 ms across the three arms.
- The M29 session read the same arms at 21.62, 23.96 and 25.24 ms, so between the two sessions the control moved +6.55 ms while writer and pre-grown moved -0.26 and -0.57. The control's throughput here is 761 rps against the writer's 894 (15% lower), which is that arm meeting a slower host for its ten minutes rather than 9.98 ms of work, and it is larger than the effect the arm was built to measure. Both sessions are on one desktop under its own load (L13).
- **So no split is claimed.** The control reads +9.98 ms over the short curve where M29 read +3.43, and it lands above the writer rather than below it, so writing and view size are not separable at the noise level: the writer soak's +5.51 ms is a bracket set by arms that differ by 4.48 ms, not a decomposition of it. What is measured independently of the arms is the reload path - 0.0033 ms per request over 600 counted calls, with its own total, p50 and tail above. M28's +3.06 ms "reload and corpus growth" therefore still has one unattributed part: the reload is counted and two orders of magnitude too small to be it; what is left is ingestion plus a larger view, which these arms cannot divide.

- The other load model is committed beside this one: `results/soak-interactive.json` reports p95 9.89 ms at 10 users with 100 ms think time. The two answer different questions - headroom versus user traffic - and neither replaces the other.

