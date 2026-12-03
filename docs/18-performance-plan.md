# 18 — Performance plan (M22–M27)

**Document ID:** ATL-PERF-002 · **Applies to:** post-`v1.5.0` · **Status:** M22 complete at
`v1.6.0`, M23 complete at `v1.7.0`, M24 complete at `v1.8.0`, M25 complete at `v1.9.0`,
M26 complete at `v1.10.0`, M27 complete at `v1.11.0`

The project is complete and every claim is measured. This plan is about making the same system
faster and more predictable **without weakening the evidence discipline**: each phase ends in a
report under `results/`, on the same machine, against the same frozen sets, and the determinism
probe must still show 0 differences at the end of every phase.

Two numbers frame the work, both measured on the shipped code:

- a warm query costs **0.834 ms** on one core (≈1,200 qps), and the tenant view builds in **44 ms**;
- **71%** of that query CPU is `coverage()` re-tokenising a passage whose token set the index
  already holds, and memoising it is worth **1.95×** (0.834 → 0.427 ms) with no behaviour change.

So this is not a rewrite. It is a sequence of removals, one admission-control change, and one
quality experiment — ordered so that each phase's claim is provable before the next begins.

## Ground rules for every phase

1. **Measure first, then change.** No phase starts without its "before" number in `results/`.
2. **Same ruler.** The `bench/sweep.py` workload and the frozen golden sets are fixed; a phase that
   needs a different workload adds a curve, it does not replace one.
3. **No behaviour drift.** `make eval`, `make holdout`, `make temporal`, `make determinism` and the
   eval gate must produce the same numbers as `v1.5.0`, except where the phase is *about* a
   behaviour change (only M27).
4. **One phase, one report.** `results/perf-<phase>.md` with provenance, before/after, and the
   command that regenerates it.
5. **Ceilings hold.** Files ≤ 200 lines; runtime dependencies stay at one unless a phase justifies a
   second in writing (nothing here does).

---

## M22 — Instrument, then take the free 2×

**Why first:** the trace report has one `retrieve_ms` for five stages, so an optimisation can be
"shipped" without knowing what it moved. And the largest win needs no design decision at all.

**Changes**

- Split `retrieve_ms` into `bm25_ms`, `dense_ms`, `fuse_ms`, `rank_ms`, `embed_ms` in the answer
  payload (additive keys; the contract probe is updated to require them).
- `bench/perf.py`: N fixed queries × M iterations, warm, reporting per-query mean/p95 and qps, plus
  the cold-view build time. No network, no server — the pure pipeline.
- Memoise chunk tokenisation for `coverage()` on the tenant view (the view already holds the sets),
  embed the query once per request, and stop folding each token twice in `tokenize()`.
- Precompute the idf-weighted term totals per chunk so `coverage` becomes a sum over query terms
  rather than a re-tokenised scan.

**Expected:** 1.95× measured for the memo alone; 2.2–2.6× with the rest. **Exit criteria:** the
report shows ≥2× on mean and p95, every frozen-set number identical to `v1.5.0`, determinism 0.

**Measured at `v1.6.0` — done.** `results/perf-m22.md`: naive 0.755 ms → fast 0.342 ms mean
(**2.21×**, p95 1.469 → 0.797 ms), `fold_plural` calls per query 564 → 138, with **identical**
answers on all eight benchmark questions (the script exits non-zero if they ever differ).
Recall@10 0.9167, refusal 1.0000, temporal 9/9 with 0 leaks, determinism 0 differences — all
unchanged. Two new responses keys (`timings.retrieval`, and the contract probe that requires it)
and one new abstraction (`Confidence`) came out of it; the ceiling test still passes at 35 files.

**Risk:** a cache keyed on text can grow unbounded. Bound it to the view's chunk count (no global
memo), so it dies with the tenant — not an LRU with a policy to tune.

## M23 — Admission control: turn a failed NFR into a met one

**Why:** NFR-01 fails at saturation (p95 58.40 ms vs 50 ms) because sustained load builds a queue.
Response time is queue wait plus service time; as utilisation approaches 1, wait dominates. No
micro-optimisation fixes that — a bound does.

**Changes**

- A bounded work queue with a fixed worker count and a request deadline; when the queue is full or
  the deadline is missed, answer `503 OVERLOADED` (a new documented error code) immediately.
- Expose `queue_depth`, `rejected`, `inflight` and `shed` in `/v1/metrics`.
- Re-run the 30-minute soak at 10 unpaced users, and add a deliberate overload run where the
  system is *expected* to shed (delivered at `v1.8.0` with the bound lowered to 4 slots — see the
  measured section below for why 50 users at the shipped bound was not enough).

**Expected:** p95 ≤ 50 ms at 10 users, with a non-zero reject rate reported rather than hidden.
**Exit criteria:** `results/soak.md` regenerated; the report states the operating point, the reject
rate, and the throughput delivered.

**What actually happened at `v1.7.0`:** the bound is in (`admission.py`, `503 OVERLOADED`, capacity
in `/v1/metrics`), but the soak stopped failing for a reason the plan did not predict. M22 cut the
service time by 2.21×, which moved the 10-user operating point from p95 58.40 ms to **22.88 ms**
*before* the bound ever bound: with ~2 ms requests, ten clients keep about one request in flight,
far below `max_inflight=32`. The admission bound is a ceiling on the failure mode, not the source
of the improvement, and the reports say which is which.

The 50-user level this plan named does not reach the bound either. `results/bench.md` offers 5,000
requests there and sheds **0**: 50 clients at ~2 ms of service still occupy only a handful of the
32 slots. Shedding appears only when the bound is set below the offered load, which is what
`results/overload.md` (`v1.8.0`) does — 4 slots, 8 waiters, 40 ms of padding per answer, 50 client
processes — shedding **83.95%** (1,679 of 2,000) with served p95 79.05 ms and `/v1/healthz` still
answering 200 (15.9 ms) while every answer was refused. That demonstrates the mechanism at a
*configured* bound; it does not exercise the shipped 32, which is L3's wording and the reason the
plan's "50 users will shed" assumption is corrected here rather than left standing.

**What would make us abandon it:** if shedding more than ~2% of requests is needed to hold the
target, the honest answer is that the target belongs at a lower concurrency, and NFR-01 gets
re-scoped instead of gamed.

## M24 — Use the cores

**Why:** the process is GIL-bound at ~1,200 qps single-threaded; threads cannot help because the
work is bytecode. The constraint (no containers) does not forbid processes.

**Changes**

- `atlas.cli serve --workers N`: N child processes, each binding the same loopback port with
  `SO_REUSEPORT`, parent supervises and restarts a dead child; stdlib only.
- Per-process metrics, and a documented note that `/v1/metrics` is per worker (L13 already says the
  process is the unit; this makes it explicit rather than surprising).

**Expected:** near-linear throughput to core count at fixed latency. **Exit criteria:** a curve at
1/2/4 workers, and a statement of where it stops scaling.

**Measured at `v1.8.0` — done, with one plan correction.** `SO_REUSEPORT` does not exist on Windows,
so the shipped form is the older one: the parent creates the listening socket and each child
inherits it (`multiprocessing` duplicates the handle with `WSADuplicateSocket`). `results/workers.md`:
p95 24.96 → 11.08 → **5.10 ms** at 1/2/4 workers (**4.9×**), throughput 378 → 437 → 587 rps (1.55×).
The throughput number is capped by the *client*: at a fixed 10 users offering one request at a time,
total rps cannot exceed 10 / service time, so what the extra processes buy at this load is latency,
not work. Near-linear throughput remains unmeasured and needs a client that can offer more than the
server can take — a second machine, which L13 says this project does not have. **Risk:** the breaker and the metrics
window become per process — state that in the report, do not average across processes and call it
one system.

## M25 — Caching, with this project's two traps handled first

**Why:** identical and near-identical questions repeat; caching is the cheapest latency win
available and the most dangerous one here.

**Changes**

- **Exact cache**, keyed `(tenant, query, mode, as_of, corpus_hash)`. The `as_of` in the key is
  mandatory (M21): without it a 2024 question gets a 2026 answer. Invalidate on ingest by
  `corpus_hash`.
- **Semantic cache** (optional, second half of the phase): cosine ≥ threshold over recent query
  embeddings. The tenant is part of the lookup key *before* similarity, never after — a
  cross-tenant hit would be a data leak, not a speedup.
- Cache hit/miss counters in `/v1/metrics`, and a tenancy probe asserting a cached answer is never
  served to another tenant.

**Expected:** hit rate on a realistic repeat mix, and p95 for cached queries ≈ serialisation cost.
**Exit criteria:** `results/cache.md` with hit rate, latency by cache state, and the leak probe.
**Abandon condition:** if the measured hit rate on the frozen sets is near zero, say so and keep the
exact cache only — an unused cache is complexity with no evidence behind it.

**Measured at `v1.9.0` — done, exact cache only.** `results/cache.md`: 216 of 240 requests on a
Zipf-weighted repeat mix are hits (**90.0%**); a hit costs **1.64 ms** p50 against **2.39 ms**
with the cache off (**1.5×**); a cold miss costs 2.57 ms, inside run-to-run noise of the control,
so the cache is not a tax on traffic it cannot help. The probes are the point rather than the
speedup: two tenants asking the identical question string were answered **75 percent** and **40
percent** from their own documents, each repeat hitting its own entry; the same question at three
dates returned **three distinct revisions**, each hit returning its own date's text; and a
re-ingested document turned a warm hit into a miss carrying the new figure.

Two corrections to this section. The cache is **per process**: N workers hold N caches and N hit
rates, and `/v1/metrics` reports the one that answered. And the load reports now run with
`ATLAS_CACHE_SIZE=0`, because a 100-request-per-user curve over 24 frozen questions would
otherwise measure the cache instead of the server — so `results/bench.md` and `results/soak.md`
still describe the cost of answering every request. The **semantic half was not attempted**: the
exact cache already removes the repeated work, and a similarity cache would add a threshold to
tune plus a second way to leak. Paraphrased repeats in a real workload would be the evidence it
needs, and there is none here.

## M26 — Grow without rebuilding

**Why:** `invalidate()` drops the whole tenant view and the next query rebuilds BM25, the vector
matrix and the ranker features. At 34 chunks that is 44 ms; at 10k chunks it is seconds, on the
request path.

**Changes**

- Incremental view updates on ingest (append postings, extend the matrix, refresh features for the
  changed document only) instead of a full rebuild.
- SQLite in WAL mode so ingest can run while serving.
- A synthetic 10k-chunk corpus generator, and the cold-start/query curve that shows where exact
  search stops being sensible. Only then does ANN earn a phase — and the arithmetic in that report
  is what decides it, not fashion.

**Exit criteria:** cold start and query latency at 34 / 1k / 10k chunks, with the rebuild cost shown
separately from the query cost. **Explicit non-goal:** no ANN, no quantisation, no vector database
unless the 10k-chunk curve says the exact scan is the bottleneck.

**Measured at `v1.10.0` — done, append-only.** `results/scale.md` at 34 / 1,053 / 10,053 chunks:
cold start 36.5 → 1,439 → **10,907 ms**, warm query p50 0.06 → 2.82 → **27.49 ms**, and an ingest
into a warm view **453 ms at 10k chunks against an 11,228 ms rebuild (24.8×)**. The append is O(new
chunks) plus BM25's idf sweep over the vocabulary; the rebuild it replaces is O(corpus). WAL is on,
so the ingest runs while the process serves, and `ATLAS_RELOAD_MS` (default 1000) is how often a
serving process notices — one cheap signature query per interval per tenant, not per request.

Two limits, both in the report and L21. The append reuses every vector already computed, which is
also its limit: hashed TF-IDF bakes corpus idf into each row, so the old rows keep the idf they
were built with. `tests/test_incremental.py` shows the ranking unchanged on the mini corpus, and
that is one equivalence check, not a proof. And a revised document, a closed revision window or a
deletion still rebuilds, because none of those can be patched into a posting list — the report
measures the case M26 actually changes. **On ANN:** query p50 runs 0.06 → 2.82 → 27.49 ms across
296× the chunks — the 34-chunk reading is at timer resolution, and between the two larger levels
the growth is close to linear, as an exact scan must be. At 27 ms at 10k chunks it is not the
bottleneck this project's NFRs name, so the non-goal stands and no vector index was added.

## M27 — The quality experiment: query expansion for FR-17

**Why:** it is the only remaining correctness gap, and it is a vocabulary problem, not a latency
one. The evidence says expansion helps *and* that it can hurt: +26.7% on BM25 in one study, −7.7% to
−10.3% nDCG@10 when queries are already lexically aligned with the corpus in another.

**Changes**

- Corpus-derived expansion (co-occurrence / PMI over the tenant's chunks), no model, no key:
  expand a query term only with terms that co-occur with it in the corpus above a fitted threshold.
- Fit the threshold on v1, decide on v3, judge on v4 — the same discipline as M14 and M17, with the
  result allowed to be "no".

**Expected:** a measurable move in refusal accuracy on the appended sets, or a documented "not
adopted" with the numbers. **Exit criteria:** `results/expansion.md`, and FR-17 either improves with
no answerable question lost, or the experiment is recorded as rejected.

**Measured at `v1.11.0` — rejected.** `results/expansion.md`: a PMI table over the tenant's own
chunks keeps 583 terms, and the fitted threshold is 2.5 — the smallest that costs v1 neither an
answer nor a refusal, i.e. the most expansion the tuned set tolerates (0.73 terms added per query).
Decided on v3, it moves v1's answer rate 0.9583 → 1.0000 and **loses a v3 refusal** (0.6667 →
0.5000): v3-016's confidence rises 0.3048 → 0.4031 on the strength of "150, advance, break", a
stray numeral and two unrelated words. At 0.5 the effect is far worse — v1 refusal 0.8333 → 0.3333
for 14.77 added terms — which is the failure the literature predicts when queries are already
lexically aligned with the corpus. v2 and v4 are unchanged, `make determinism` is PASS with 0
differences, and the shipped default stays `expansion_threshold = 0.0`: FR-17 remains open, and the
experiment is recorded as rejected rather than tuned into an adoption.

## M28 — A refusal rate that does not move one question at a time, and a soak with a writer

**Why:** two numbers were being quoted as if they had been measured finely. Refusal accuracy came
from six unanswerable questions per set, so one question was worth 0.1667 and "v3 0.50 -> 0.67"
could not tell a fix from a coin flip. And every load report served a corpus that never changed,
which is the one thing a read-mostly service is *not*: M26 shipped WAL and a reload interval that
no committed report had exercised while requests were being answered.

**Changes**

- `eval/golden_set_v5.jsonl`: 30 unanswerable questions and no answerable ones - 20 topics the
  corpus has no word for and 10 near-misses whose words are attested but whose rule is not, each
  with the corpus counts behind it in a `note`.
- `eval/holdout.py` reports a 95% interval per rate and a second arm for the vocabulary floor, and
  prints v5 question by question so a reader can see which rows move.
- `bench/sweep.py --writer-seconds`: a second connection appends a generated document every
  interval during a soak, written to `results/soak-writer.*` so it cannot replace the canonical
  soak.

**Measured at `v1.11.0` — done.** `results/holdout.md`: refusal accuracy at the shipped theta is
**0.3667 [0.219, 0.545]** on v5, against the 0.5000 [0.188, 0.812] the six-question v3 and v4
read. The point estimate is lower but the intervals overlap, so v5 narrows the estimate rather
than demonstrating a decline; **0.5000 [0.332, 0.668]** with the novelty floor is a 15-of-30 move
rather than one question. One question is now 0.0333, and v6 is the mirror set: 30 answerable questions, **all 30
answered** at the shipped theta, so false refusals are 0/30 [0, 0.114] - the gate's error is
entirely on the unseen-topic side, now at 3.3 points instead of a sixth.

`results/soak-writer.md` (re-taken in M30, after the reload check changed): 10 minutes at 10
users with a write every 20 s - **536,115 requests, 0 shed, 0 failures, p95 23.70 ms** against
18.19 ms for the short curve - while 30 documents were appended (corpus 18 -> 48 documents, 124
chunks) at an ingest p95 of 31.07 ms with 0 errors. The reload is counted rather than inferred:
**600 calls, 1,793 ms in total, p50 1.46 ms, p95 8.58 ms, 29 of them doing any work -
0.0033 ms per request**. M28's first reading called +3.06 ms "the reload and the corpus growth";
the reload is two orders of magnitude below that, so it is not the growth. Three arms were built
to divide what is left, and in M30 **their ordering did not reproduce**: the control read above
the writer, so the split is withdrawn rather than restated (see M30). The counters also exposed a
cost that was invisible before: an *unchanged* check was paid every second whether or not anyone
ingested, which M30 replaced (L23).

**What it does not settle:** v5 and v6 measure the gate more precisely, they do not make it pass -
FR-17 stays open at L1, and v6 answers everything, which is a fact about this corpus's answerable
questions rather than a general claim. The three load arms are one session, and the run-to-run
noise on p95 is about 1 ms, which is why the reload is quoted from its counters rather than from a
difference between arms. The writer appends new documents only; a revision, a closed window or a
delete still rebuilds (L21), and the appended documents exist to be ingested, not answered.

---

## M30 — The reload check in O(1), and a split that did not reproduce

**Why:** L23 named a real cost - the M29 counters showed 600 reload calls costing 3,031 ms over
ten minutes at 10 users, and 2,916 ms of that in a run with **no ingest at all**, so an unchanged
corpus was being re-read and re-hashed every second. The pre-grown report also could not show
what it was serving: its table printed the 30 documents the arm had ingested and not the 48 the
run then served.

**Changes**

- `src/atlas/schema.py`: a `corpus_version` table kept by three triggers on `documents`
  (INSERT/UPDATE/DELETE), so any writer moves it - the ingest CLI, a second connection, anything -
  and no caller has to remember to.
- `Store.corpus_version(tenant)` replaces `corpus_signature()`; `HybridIndex.refresh()` reads the
  version row, compares it with the copy it holds, and only queries documents when it moved.
- `bench/sweep.py` records `documents_before`, `documents_after` and `chunks_after` for every arm
  and prints one global `served corpus` row, so the pre-grown table ends at
  `48 -> 48 documents (124 chunks)` instead of the 30 it ingested. The three-arm table is also
  rendered from what the arms measured: it says whether the ordering the split needs held, instead
  of computing a decomposition that assumes it.

**Measured.** In isolation the check is **26.9 µs → 6.3 µs** at 18 documents (3,000 iterations),
and the version row does not grow with the corpus the way a re-hash does. In service the same 600
calls cost **3,031 → 1,793 ms** total and **3.45 → 1.46 ms** p50, or 0.0059 → 0.0033 ms per
request: -41% on a path that was never visible in a p95. The residual is not the check - 6 µs
measured alone - but a request thread waiting for the connection under ten users of load, which is
why L23 asks for the check to leave the request thread rather than to get cheaper again.

**A claim withdrawn.** The three arms were re-run on the new code, 600 s each: writer **23.70 ms**,
control **28.18 ms**, pre-grown **24.67 ms**. The control now reads *above* the writer, where M29
read 21.62 against 23.96, and it ran at **761 rps** against the writer's **894** - 15% lower
throughput for a run that does the same work plus writes nobody reads. Against M29 the control
moved +6.55 ms while writer and pre-grown moved -0.26 and -0.57, so the outlier is the arm, not
the code. With ±4.5 ms between arms and 2-3 ms being attributed, one 10-minute session per arm
cannot divide writing from view size: `results/soak.md` now says exactly that and quotes only what
the counters measure independently of the arms (the reload), plus a bracket for the rest. M28/M29's
"+3.43 ms writing, view size the remainder" is **not** replaced with a new division - it is
withdrawn as unmeasured, and the arms remain committed as brackets (L13, L19).

**What it does not settle:** the split. A machine that gives the same arm 6.5 ms of slide between
sessions needs interleaved repetitions of each arm to separate 2-3 ms, which this plan does not
authorise on a shared desktop. What it does settle: the reload check is now one row read, it is
no longer the largest term it was accused of being, and every arm's report states the corpus it
actually served.

---

## M31 — The check leaves the request thread, and nine arms settle the split

**Why:** M30 left two sentences of L23 open. The reload was 6 µs of work but 1.46 ms of serving,
because a request thread still had to wait its turn for the store connection to do it. And M30's
split was withdrawn on one ten-minute session per arm, where a 6.5 ms session shift had to be told
apart from a 2-3 ms effect: deciding whether the split exists at all needed each arm repeated and
rotated, not one more session.

**Changes**

- `src/atlas/refresher.py`: `Reloaders` — one daemon thread per tenant that has been asked about,
  waking every `ATLAS_RELOAD_MS` to call `index.refresh()` and counting what it finds. A request
  now touches a dict. `ServerState.reload()` is that touch, `reload_stats()` delegates, and the new
  `ServerState.close()` stops the threads before the store they read closes — `serve()`'s `finally`
  and the soak's both call it.
- `HybridIndex` takes an `RLock` around `invalidate`, `refresh` and the double-checked view build,
  because a checker thread and request threads now build and extend the same view.
- `bench/sweep.py --out <stem>` writes a labelled arm instead of overwriting `results/soak.md`, and
  `--interleave-summary` reads the nine runs and applies a rule fixed **before** the numbers: the
  split counts as measurable only if the medians order control < writer < pre-grown **and** the
  three `[min, max]` ranges do not overlap.

**Measured — the check.** `/v1/metrics` now reports `on_request_thread: false`, **0.0 ms per
request**, and ~590 checks per ten-minute run made on the thread against 592-600 on the request
thread in M30. The cost is zero by construction rather than small, which is what L23 asked for;
`tests/test_incremental.py` pins it (20 `reload()` calls leave the counter at 0, one thread).

**Measured — the arms.** Nine runs, 600 s each at 10 unpaced users, three rounds in a rotated order
(r1 writer / control / pre-grown, r2 control / pre-grown / writer, r3 pre-grown / writer / control),
90 minutes of soak in total. `results/soak-interleaved.md`:

| arm | what changes under the run | p95 median | range | rps median |
|---|---|---:|---|---:|
| short curve | nothing | 18.19 | one run | — (a burst) |
| control | writes into a tenant nobody reads | 22.93 | 21.48-29.45 | 903.6 |
| writer | the same writes into the served tenant, 18 -> 48 documents | 24.80 | 24.21-25.12 | 835.4 |
| pre-grown | 48 documents held still, nothing else running | 33.12 | 26.17-34.76 | 635.4 |

The short curve is the 100-request burst from `results/bench.md`, quoted for its p95 only: its
throughput belongs to a burst and is not comparable with a ten-minute soak. The medians order
exactly as the model predicts — **+4.74 ms** for writing beside the service,
**+1.87 ms** more when the same writes land in the served view, **+8.32 ms** again for the larger
view on its own — and the rule still returns **the split is dropped**: the control's own range spans
7.97 ms across its three rounds (21.48, 29.45, 22.93), so a range that wide covers the 1.87 ms the
writer adds and the two cannot be separated. Repeating the arms did not make the writing term
measurable, it measured the reason it is not: one arm moved 8 ms between rounds while the effect it
brackets is 2. The writer's own range is 0.91 ms, which is the same experiment being cheap when the
run is not sitting on a slow patch of the host.

Two things the nine runs do establish, read off the same table. The **view-size term is separated**:
the writer's entire range (24.21-25.12) lies below the pre-grown arm's entire range (26.17-34.76), a
gap of 1.05 ms between the closest pair, so the larger view costs something independently of the
three-term split the rule declined. And the **throughput ordering follows the latency ordering**
in every round (control 903.6 rps median, writer 835.4, pre-grown 635.4), which is what a per-request
cost and not a host patch looks like. Neither observation is used to resurrect the split: the
claimed decomposition stays withdrawn, and `results/soak.md` keeps quoting the bracket plus the
counted reload.

**What it does not settle:** whether writing into a *served* tenant costs anything measurable in
p95. Nine runs of ten minutes say it is under 2 ms and inside this desktop's own movement (L13,
L19); a quieter host, or an effect measured on throughput rather than a tail, would be the way to
ask again.

---

## M32 — Copy-on-write growth, so a checker never writes under a reader

**Why:** M31 moved the ingest check onto a background thread, which is also where the extend it
triggers started sharing a view with request threads. `extend_view` mutated that view in place:
`list.extend` on the chunk and token lists, `np.vstack` rebinding the matrix, and
`BM25Index.append` doing `idf.clear()` followed by `update()` on the very dict a scoring loop
indexes. Between those two calls every term is briefly absent from `idf`, so a request could raise
`KeyError` on a corpus it had just been answering from — and `_doc_len` grew while a scoring loop
was using it as an index. The lock covered builders and refreshers agreeing with each other, never
a search.

**Changes**

- `grow.grown_view()` replaces `extend_view()`: it returns a **new** view — a shallow copy whose
  corpus-bearing attributes are replaced with copies that include the new chunks — and
  `HybridIndex._refresh_locked` assigns it into `_views[tenant_id]` rather than editing the old
  one. A request that already holds the old view finishes against a structure nothing writes to.
- `BM25Index.grown()` replaces `append()`: it copies `_doc_len`, copies the postings dict, copies
  only the posting lists the new chunks extend, and computes a **new** `idf` dict, which the new
  view's embedder and rankers receive. `previous` keeps its own dict, so a search in flight keeps
  a consistent postings/idf pair. Posting lists of untouched terms are shared, not copied.
- Tests: the appended-not-rebuilt test now asserts a swap; a new test asserts the held view's
  chunks, tokens and `idf` are exactly what they were after a growth, and that it still answers.

**Measured — the copy.** 30 consecutive grows from 34 to 64 chunks: **median 2.36 ms, max 6.90 ms,
82.5 ms in total**. That is the whole refresh-on-extend, store reads included, and it is the only
work M32 adds per ingest.

**Measured — under load.** `results/soak-writer-cow.md`: 10 minutes at 10 unpaced users with a
write every 20 s — **433,836 requests, 0 shed, 0 failures**, p50 11.38 ms, **p95 29.04 ms**, p99
42.04 ms, 723 rps; the corpus went 18 -> 48 documents (124 chunks) at an ingest p95 of 41.89 ms with
0 errors; and the counters show the extent on the checker thread — 591 checks, **29 of them doing
the work** (562 found nothing), 1 thread, `on_request_thread: false`, 0.0 ms per request, no errors.

**The tail moved, and it is not the copy.** 29.04 ms is +4.2 ms over the writer's three interleaved
rounds twenty minutes earlier (24.21, 25.12, 24.80) on pre-M32 code. But this run is uniformly
slower — 723 rps against 832-862, ingest p95 41.89 against 31.9 — and the copy is 82 ms spread over
433,836 requests, 0.0002 ms per request, which cannot move a percentile. The nine arms already
recorded this desktop moving an arm that far on identical code (the control went 21.48 -> 29.45
between rounds). So what this soak confirms is the mechanism: an ingest served for ten minutes with
no failure, no shed, and every extent on its own thread. It did not claim the tail had moved, because
one session cannot — so it was run a second time.

**Second session — the tail was the host.** `results/soak-writer-cow-r2.md` repeats the identical
command on the identical code: **514,402 requests, 0 shed, 0 failures**, p50 9.78 ms, **p95
23.76 ms**, p99 33.52 ms, **857.4 rps**; ingest p95 31.14 ms with 0 errors; 592 reload checks, **29
of them doing the work**, 1 thread, no errors. 23.76 ms sits *below* all three pre-M32 interleaved rounds
(24.21, 25.12, 24.80) and 5.3 ms under the first M32 run, so the +4.2 ms was the host: the same code
read 29.04 and 23.76 ms in two sessions, and the nine-arm session had already recorded this desktop
moving one arm from 21.48 to 29.45 ms on identical code. Nothing in the copy was changed between the
two runs — the diff is empty — which is what makes the pair an attribution rather than a hope.

**Re-measured — the 10k append, on the copy.** `results/scale.md` was re-run at `b54ea5d` twice:
rebuild **11,311 ms** and **16,800 ms**, append **575 ms** and **1,469 ms**. The first run of the two
had every column 1.3-1.5x slower (cold start 13.4 s, warm p50 38.10 ms), so the like-for-like pair
is the second, whose rebuild column landed where `v1.10.0` had it (11,311 against 11,228 ms). Read
inside one run — the two numbers measured in the same process on the same host — the append is
**19.7x cheaper than the rebuild** (575 against 11,311 ms), and 11.4x in the slower run (1,469
against 16,800 ms). Against the in-place append at the same rebuild cost (453 ms / 11,228 ms,
24.8x) the copy costs about **+27%** on the append: `np.vstack` reallocates the matrix rather than
extending it, and the postings dict and the lists the new chunks touch are copied. That is the price
of the race M32 closed, and it leaves the append an order of magnitude below the rebuild it avoids.
The other columns moved with the session (cold start 12.9 s against 10.9 s, warm p50 35.14 against
27.49 ms), so no change in query cost is claimed: query cost is the same code, a slower host.

**Measured — the nine arms, on the shipped index.** The nine rotated arms were measured on pre-M32
code, so the split verdict described an index that no longer ships. `results/soak-interleaved-cow.md`
repeats the same rotation on `e660aa6` — 600 s per arm, r1 writer / control / pre-grown, r2 control /
pre-grown / writer, r3 pre-grown / writer / control — under new stems, so
`results/soak-interleaved.md` is left standing for comparison:

| arm | what changes under the run | p95 median | range | rps median | pre-M32 median |
|---|---|---:|---|---:|---:|
| control | writes into a tenant nobody reads | 22.47 | 21.67-26.72 | 909.3 | 22.93 |
| writer | the same writes into the served tenant, 18 -> 48 documents | 24.14 | 23.73-30.08 | 844.6 | 24.80 |
| pre-grown | 48 documents held still, nothing else running | 30.33 | 24.61-33.20 | 680.0 | 33.12 |

**The split is dropped again, and one claim narrows with it.** The medians order as the model expects
— **+1.67 ms** for writing beside the service, **+6.19 ms** more for the larger view under load — but
the ranges overlap: the control's second round (26.72) covers the writer's median, and the writer's
second round (30.08) covers the pre-grown median. The verdict therefore holds on the code that ships,
not only on the code it replaced. What did not survive the move is the pre-M32 report's one
separated pair: there the writer's whole range lay 1.05 ms below the pre-grown arm's, and here
pre-grown's third round came in at **24.61 ms**, under the writer's median, so no pair separates by
range and the view-size term is a median ordering (30.33 against 24.14) rather than a separation.
That gap is recorded as that session's arrangement, not a property of the index. The throughput
ordering did reproduce — control 909.3 > writer 844.6 > pre-grown 680.0 rps median, and inside
every round (909.3/854.2/680.0, 770.6/692.5/630.0, 936.4/844.6/823.7) — which is the shape a
per-request cost makes and a slow host patch does not. No median sits above its pre-M32 counterpart
(22.93 → 22.47, 24.80 → 24.14, 33.12 → 30.33), so the copy did not raise the bracket it entered.

**What it does not settle:** the memory cost is real — for the moment a growth is in flight the
process holds two structures, a second chunk/token list and a second matrix (L23). And the append at
10k chunks is now known to 575-1,469 ms across two sessions, a spread wider than the copy's own
+27%, so the ratio to the rebuild measured in the same run is the number to trust and the
milliseconds are not. The split stays unsettled for the same reason on the shipped index: nine more
runs put the writing term between +1.67 and +6.19 ms of median with every range overlapping, so
writing beside the service is still under 2 ms and still inside this desktop's own movement (L13,
L19).

---

## M33 — Memory, measured: the copy's price, and a soak that reads RSS

**Why:** every soak report said "a leak or an unbounded cache would show here as growth" having
measured only latency, and L23 called the copy-on-write growth's memory "the cost that is left"
with no number behind it. A memory claim with no reading is the one kind of number this project
does not carry.

**Changes**

- `bench/vitals.py`: `rss_bytes()` reads the working set through PSAPI's `GetProcessMemoryInfo` on
  Windows and `/proc/self/statm` elsewhere, both through `ctypes`, so the dependency budget stays
  at numpy; `MemSampler` samples it every 0.5 s and reports start, end, min, max, growth and a
  per-minute series.
- `bench/sweep.py`: `soak()` samples RSS through the load, records `row["memory"]`, prints a
  `process RSS` row in the report, and `_memory_note()` reads the series as flat, flattening or
  still growing instead of asserting one.
- `bench/memory.py`: 10k chunks, ten grows of five generated documents, three readings per round —
  before the grow, while the old view is still referenced, and after dropping it and collecting.
  Writes `results/memory.md`.

**Measured — what the copy costs.** At 10k chunks the second structure is **39.5 MB** and the
vector matrix being copied is **39.3 MB**: the copy *is* the matrix, and the second chunk list,
token list, idf dict and postings dict come to under 0.1 MB between them, below what these
readings resolve. It is held for one grow — **median 510 ms, max 769 ms** over ten rounds — and
released inside the round: RSS 494.2 -> 553.3 -> 514.0 MB. The first grow leaves **+19.8 MB**
behind because it also builds the caches and ranker features the later rounds reuse; rounds 2-10
leave +0.3 to +1.7 MB, which is 15 new chunks and allocator retention. Across ten rounds and 150
chunks the set moved 494.2 -> 520.8 MB, so nothing accumulates per grow. At this size the copy is
**8% of a 494 MB process**, and that is the figure that transfers least: the matrix scales with
chunks x dimensions while the rest of the set does not, so the share falls as the corpus grows.

**Measured — under load.** `results/soak-writer-mem.md` is the writer soak with the sampler on: 10
minutes at 10 users, **507,024 requests, 0 shed, 0 failures**, p50 9.76 ms, **p95 24.46 ms**, p99
34.76, 845.0 rps; 30 appends into the served tenant at an ingest p95 of 23.17 ms with 0 errors; the
check on its own thread, 592 calls for 1,870.11 ms, 0.0 ms per request. The serving process's
resident set went **38.7 -> 49.9 MB** over 597.5 s in 1,170 samples — per minute 43.8, 44.8, 45.2,
45.8, 46.3, 47.2, 47.9, 48.9, 49.6, 49.8, i.e. **+11.2 MB, or +22.6 KB per 1,000 requests**.

**What the reading is, and is not.** It is the server's process: the load generator's clients are
child processes (the reason M24 exists), so their bookkeeping is not in this number. But `run_load`
pulls half a million client floats into this process as they finish, and the first attempt read
38.3 -> 75.1 MB because the window was still open when they arrived — the final bucket was the
harness, not a leak. The window now closes two seconds before the deadline and `span_s` records
where it closed. The +11.2 MB left is the server's own, and it is still not attributed to a
component: one monotonically rising series on one desktop, with allocator retention not excluded
(L13). What it rules out is the class a request count exposes — a kilobyte per request would have
added 0.5 GB — and what a 0.5 s sampler cannot see is a peak, which is why the grow was bracketed
by readings taken around it instead.

**Attributed.** A second run with the writer removed - same server, 10 users, same ten minutes, the
cache still off - separates the causes. Both runs jump 4-5 MB in their first minute, which is the
lazily built per-request state every serviced process pays once, and then they part: the control is
flat (**+0.05 MB/min**) while the writer climbs **+0.68 MB/min**, so ingest accounts for about
**5.7 MB** of the writer's 11.2 MB - roughly **0.19 MB per appended document**, the served corpus
growing from 18 to 48 documents rather than anything accumulating per request. The arithmetic
closes: 5.1 MB of warm-up, 5.7 MB of ingest-correlated growth and 0.4 MB of drift
(`results/soak-control-mem.md`, `results/memory-attribution.md`). The leak a soak is meant to catch
was never a candidate here: `bench.sweep.boot()` sets `cache_size=0` in every load report, and
`AnswerCache` is the only query-keyed structure in `src/` (the per-route latency window is a fixed
1,000-entry deque), so a high-cardinality arm would exercise exactly the path already measured.

---

## M34 — The noise floor: what a p95 difference has to clear

**Why:** two claims in `results/` have already been taken back — the writer/pre-grown split that
`results/soak-interleaved-cow.md` dropped, and the second-session shed rate that did not match its
canonical run — and every remaining comparison is one run of each arm. "The ranges overlap" was a
rule of thumb, not a measurement of what this machine can resolve.

**Changes**

- `bench/noise.py`: the same arm (control, 10 users, saturation model, cache off) run N times, each
  from a fresh database and a fresh server process, keeping the per-request latencies. A bootstrap
  over the requests gives each run's sampling interval; a bootstrap over the runs gives the
  reproducibility interval; `t(0.975, 2k-2) * sd * sqrt(2/k)` gives the smallest difference k runs
  per arm can call, at 95% significance and at 80% power. `--out` gives a longer run its own stem,
  `--resume` checkpoints each finished repeat so a dropped session does not buy it twice, and
  `--from-json` re-renders a report from its own JSON: no report in `results/` is hand-edited.
- `bench/sweep.run_load` gained `return_values` for that purpose only: the half-million floats never
  reach a committed row, and every report that quotes a p95 still takes the aggregate.

**Measured.** Five 5-minute repeats read p95 **22.07, 22.41, 22.44, 22.52, 22.84 ms** — median
22.44, **sd 0.28 ms**, 1.44 M answered requests in total, 0 failures and 0 shed. Each run's own
bootstrap interval averages 0.28 ms and the spread across runs is **2.8x** that, so the sampling
interval understates reproducibility by the amount that matters. The floor at that length is
**0.63 ms at k=3** and **0.40 ms at k=5**.

**Against the committed comparisons.** The nine 10-minute arms carry a pooled within-arm sd of
3.61 ms at that length, which makes a 3-run comparison good to **8.19 ms** and no finer. Every pair
in `results/soak-interleaved-cow.md` falls under it (1.67, 6.19 and 7.86 ms), so dropping the
writer/view-size split was arithmetically correct rather than merely cautious. What survives is what
has an order of magnitude to spare: 2.21x on the index (whose own invocation range, 2.0-2.9x, is
already the honest way to quote it) and 575 vs 11,311 ms on the append at 10k chunks. The cache's
1.64 vs 2.39 ms p50 and the reload's counter totals are not on this floor at all — different
harnesses — and the memory equality is a magnitude claim, not a difference test.

**At 600 s, measured.** The same arm, five 10-minute repeats: p95 **38.81, 28.98, 20.97, 20.65,
21.91 ms** — median 21.91, **sd 7.80**, range 18.17 (`results/noise-floor-600.md`). The set sat idle
27.4 h before its first repeat and the first two carry that: the last three, run back to back,
spanned **1.27 ms** (sd 0.66) and would call **1.49 ms** at three repeats. So the 600 s floor is
**17.68 ms at three runs and 11.38 at five** for a set that crosses a session break, and **1.49 ms**
for one that does not let the host idle first. The nine committed arms' 3.61 ms pooled sd sits
between the two — 5.5x the settled tail — so that spread is not run-to-run noise at ten minutes: it
is the session moving during a long interleaved protocol, which is the mechanism the rotation was
added for.

**Run back to back, the same arm is quiet.** Five 10-minute repeats in one continuous session
(`results/noise-floor-600-continuous.md`): p95 **20.96, 22.34, 22.32, 22.33, 21.89 ms** — median
22.32, **sd 0.59**, range **1.38** — so the 600 s floor with no idle first is **1.34 ms at three
runs and 0.86 at five**. The 27.4 h break, not the duration, was what made the mixed set read 7.80.
That quiet floor is still not the nine rotated arms' floor: **1.34 ms is 6.1x tighter than their own
3.61 ms spread**, and each arm's rounds there sat minutes apart in a session that also ran the other
two, so **8.19 ms stays the floor for their pairs** — the reports now print the back-to-back floor
beside the withdrawn split and say that it cannot price it. It stays in prose, not in a labelled
column: a column next to "separates?" would read as the floor those verdicts were made on, and they
were priced on 8.19 ms, so the 1.34 ms number is printed as another protocol's and the table keeps
the three columns it was decided on. A reader who needs to quote it has the sentence that labels it.

**What it changes for planning.** A 2-3 ms term needs the arms run back to back at 10 minutes: five
continuous repeats reach **0.86 ms** at k=5 and **1.34 ms** at k=3, but rotated through a session
the floor is **8.19 ms**, so a 2-3 ms term is callable only in the back-to-back protocol and never
in the rotated one. So a question a 5-minute run can answer should be asked there
(floor 0.40 ms at five repeats), and a 10-minute arm difference is budgeted against **1.34 ms at
three rounds and 0.86 at five** when the arms run back to back, and against **8.19 ms** when they are
rotated through a session that also runs the other arms. The five 300 s repeats drifted
**+0.19 ms per run** while throughput fell 4.0%, and the 600 s set fell 16.9 ms from its first repeat
to its last, so an unrepeated A-then-B comparison is biased toward the later arm in either
direction — which is what the rotation in the interleaved protocol cancels.

---

## Ordering rationale

| phase | what it buys | why it cannot move later |
|---|---|---|
| M22 | 2× on every request, and the instrumentation to see the next one | everything after it is measured with its spans |
| M23 | the failed NFR-01 becomes a passed one | needs a stable service time to set the bound |
| M24 | throughput across cores | multiplying a slow handler multiplies the wrong thing |
| M25 | removes work entirely | a cache hides a latency bug you have not fixed yet |
| M26 | scale without a rebuild cliff | only matters once the corpus grows |
| M27 | closes the last correctness gap | independent of all of the above, so it can go last without blocking |
| M28 | instruments: a refusal rate with an interval, and a soak that ingests | it adds no work to the request path, but every later claim about either is measured with it |
| M31 | the ingest check off the request path, and a verdict on the split | it changes who pays for the check, so it has to land before the nine arms measure the code that ships |
| M32 | a growth that cannot be seen half-applied | M31 put the growth on a thread; the copy has to land before an ingest under load can be trusted |
| M33 | a leak has a reading, and the copy has a price | L23's last open item was a memory claim nobody had measured; the sampler has to exist before any later claim about memory can be made |
| M34 | a difference has to clear a measured floor | two claims were withdrawn on reproducibility, and every comparison left was single-run; the floor has to be measured before the next comparison is believed |

## What this plan deliberately does not include

- **ANN / HNSW / quantisation / a vector database** — at 139 KB of vectors the exact scan costs a
  fraction of a millisecond; the plan earns these only from M26's curve.
- **Contextual or late chunking** — measured elsewhere at +3.6% relative, and a 2026 multi-objective
  study finds complex chunking rarely wins significantly over simple structure-aware chunking.
- **A new framework, `orjson`, `uvloop`, FastAPI** — each breaks the dependency budget for a
  single-digit percentage.
- **A generative stage** — that is stage 2, a different project, and it would make every latency
  number in `results/` incomparable.

## Definition of done for the plan

1. Every phase's report exists and is regenerated by a committed command.
2. `make determinism` shows 0 differences at each tag, and the frozen-set numbers are unchanged
   except in M27 where a change is the point.
3. `docs/17-limitations.md` is updated in the same commit as any number that moves — including when
   a phase *fails* to deliver.
4. No phase changes behaviour and performance at once.
