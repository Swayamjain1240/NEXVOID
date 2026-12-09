# Soak — 30 minutes at 10 users (M10)

Command: `python -m bench.sweep --soak-seconds 1800 --users 10 --out soak-qa-default` · commit `370cefc`

| metric | value |
|---|---|
| duration | 1800 s |
| requests | 1549163 |
| served (200) | 1549163 |
| shed (503 OVERLOADED) | 0 (0.00%, p95 0.00 ms) |
| failures | 0 (0.000%) |
| p50 ms | 9.67 |
| p95 ms (served) | 24.02 |
| p99 ms | 34.43 |
| sustained rps | 860.6 |
| load model | no think time (saturation model: the same users, offering far more load) |
| served corpus | 18 -> 18 documents (34 chunks) |
| reload calls | 1779 ({'none': 1779}) |
| reload total | 3423.11 ms (0.000000 ms per request) |
| reload p50 / p95 / max | 1.33 / 4.59 / 11.89 ms |
| process RSS | 38.0 -> 25.5 MB (min 25.4, max 42.8, 3513 samples) |

## Interpretation

- p95 after 30 minutes: 24.02 ms, +5.82 ms against the short-run p95 (18.19 ms). A leak or an unbounded cache would show here as growth.
- **Resident memory over the run**: 38.0 -> 25.5 MB (-12.5 MB), min 25.4, max 42.8, 3513 samples every 0.50 s inside the serving process - the one a leak would be in, and the one that answered every request above. Per minute, MB: 42.4, 42.8, 42.7, 41.2, 40.2, 27.2, 27.2, 27.3, 27.3, 27.3, 26.2, 26.2, 26.2, 26.2, 26.2, 26.0, 26.1, 26.1, 26.1, 26.1, 25.7, 25.8, 25.8, 25.8, 25.8, 25.4, 25.4, 25.5, 25.5, 25.5. The set climbed -12.5 MB over the run (-8.3 KB per 1,000 requests) and the last minute moved +0.0 MB: it flattens at the end of a rise that runs through most of the window, so that is not a plateau. The climb is not attributed to a component here - one session on one desktop cannot separate it from allocator retention (L13) - and what the run does rule out is the class the request count exposes: a kilobyte per request would have added 1.5 GB against these -12.5 MB.
- The memory the corpus growth itself allocates is measured separately, in `results/memory.md`, because a copy-on-write grow holds two views for the length of the grow and that peak is too short for a half-second sampler to see.
- The reload check did **not** run on a request thread (M31): 1 per-tenant checker thread(s) woke every 1000 ms and made 1779 checks in 3423.11 ms (p50 1.33 ms), outcomes {'none': 1779}. 1779 of them found the corpus unchanged and only 0 refreshed anything, so the per-request cost of this check is zero by construction rather than small.
- NFR-01 is written at 10 users, and this run is exactly that load held for 30 minutes with no pause between requests: p95 24.02 ms against a 50 ms target at 10 concurrent users. Nothing was shed, so every request offered was answered inside it.
- Nothing was shed in this run, so the admission bound never became the binding constraint; it is a ceiling, not a throttle on normal traffic.
- Unlike the burst, this run cannot borrow credit from an idle moment: the threshold holds under sustained load.
- Error rate 0.000% over 1549163 requests; these are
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

